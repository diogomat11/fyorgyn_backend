"""
Serviço de sincronização de guias via Bulk Upsert.
Consome JSON retornado pelo worker e insere/atualiza em base_guias via INSERT ON CONFLICT.

Substitui o loop row-by-row do dispatcher por uma única query batch.
"""
import os
import json
from datetime import datetime, timezone, timedelta, date

from sqlalchemy.orm import Session
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy import text, func
from sqlalchemy.exc import IntegrityError
from models import BaseGuia, Log
# Cronologia TISS (CHECK 0127): o portal IPASGO grava o dia da CAPTURA como
# data_solicitacao (F0/D3 — 28/42 itens do job 31718 com sol > aut levaram o
# consumo à quarentena por chk_base_guias_cronologia). Sanitizar no limite do
# record protege TODOS os writers: INSERT/UPDATE de base_guias e de solicitacoes.
from services.solicitacao_externa_service import datas_saneadas_val


def _split_capturadas_por_outro_prestador(db: Session, job, results_list: list) -> tuple:
    """
    Multiprestador (convenios.guias_multiprestador): no portal Unimed, quando a guia
    esta capturada por OUTRO cod_prestador ela simplesmente nao e exibida para os demais
    (errosSapia so detecta inexistencia). O worker (op2_captura) sinaliza isso com
    status "Capturada por outro prestador".

    Aqui o hub:
    - NAO grava essas guias como capturadas (removidas do upsert);
    - cria JOB de consulta (op1) da carteirinha para re-sincronizar a base.

    Retorna (results_filtrados, qtd_capturadas_por_outro_prestador).
    """
    rotina = str(job.rotina or "").lower()
    if rotina not in ("op2_captura", "captura", "2", "op2"):
        return results_list, 0

    capturadas = [
        i for i in results_list
        if isinstance(i, dict) and str(i.get("status", "")).strip().lower() == "capturada por outro prestador"
    ]
    if not capturadas:
        return results_list, 0

    filtrados = [i for i in results_list if i not in capturadas]

    # Job de consulta para re-sincronizar as guias da carteirinha
    # (params do job origem carregam login/senha/cod_prestador/webhook)
    from models import Job as JobModel, Convenio
    convenio = db.query(Convenio).filter(Convenio.id_convenio == job.id_convenio).first()
    if not convenio or not convenio.guias_multiprestador:
        # Flag desligada: worker nao deveria ter marcado; mantem fluxo antigo (upsert)
        return results_list, 0

    try:
        orig_params = json.loads(job.params) if isinstance(job.params, str) else (job.params or {})
    except Exception:
        orig_params = {}

    consulta_params = {k: v for k, v in orig_params.items() if k not in ("guias", "numero_guia", "guia")}

    novo_job = JobModel(
        carteirinha_id=job.carteirinha_id,
        id_convenio=job.id_convenio,
        user_id=job.user_id,
        rotina="consulta_guias",
        status="pending",
        priority=0,
        max_attempts=3,
        depending_id=job.id,
        params=consulta_params,
    )
    db.add(novo_job)
    print(
        f"[MULTIPRESTADOR] Job {job.id} (captura): {len(capturadas)} guia(s) marcada(s) "
        f"'Capturada por outro prestador' -> job consulta criado para carteirinha {job.carteirinha_id}."
    )
    return filtrados, len(capturadas)


# ── IPASGO: PDF oficial da guia (OP12 encadeada a partir da OP11/OP1) ───────
_ROTINAS_OP12_PDF = ("12", "op12_impressao_api")


def _agendar_op12_pdf_guias(db: Session, job) -> int:
    """
    IPASGO: a OP11 (importação) e a OP1 (autorização, que roda a OP11 por dentro)
    devolvem `guias_sem_pdf` — guias com senha cujo PDF oficial ainda não está
    armazenado na hub. Para cada uma cria um job OP12 encadeado (depending_id)
    que baixa o PDF do portal e armazena; o botão "Imprimir" da hub abre esse
    PDF. Mesmo padrão do job de consulta do multiprestador acima: params
    herdados do job de origem (login/senha/prestador/webhook).

    Idempotente: não cria OP12 para guia que já tem OP12 pendente/em processo
    (o projeto não tem dedupe genérico de jobs). Retorna quantos jobs criou.
    """
    rotina = str(job.rotina or "").lower()
    res = job.result_data if isinstance(job.result_data, dict) else {}
    if rotina in ("11", "op11_import_guias_api"):
        guias_sem_pdf = res.get("guias_sem_pdf")  # chave extra do envelope
    elif rotina in ("1", "op1_autorizar_facplan"):
        carga = res.get("data")  # a OP1 repassa dentro do próprio resultado
        guias_sem_pdf = carga.get("guias_sem_pdf") if isinstance(carga, dict) else None
    else:
        return 0
    if not isinstance(guias_sem_pdf, list) or not guias_sem_pdf:
        return 0

    from models import Job as JobModel

    guias_na_fila = set()
    pendentes = db.query(JobModel).filter(
        JobModel.id_convenio == 6,
        JobModel.rotina.in_(list(_ROTINAS_OP12_PDF)),
        JobModel.status.in_(["pending", "processing"]),
    ).all()
    for p in pendentes:
        p_dict = p.params if isinstance(p.params, dict) else {}
        g = str(p_dict.get("guia") or "").strip()
        if g:
            guias_na_fila.add(g)

    orig_params = job.params
    if isinstance(orig_params, str):
        try:
            orig_params = json.loads(orig_params)
        except Exception:
            orig_params = {}
    orig_params = dict(orig_params or {})

    criados = 0
    for item in guias_sem_pdf:
        if not isinstance(item, dict):
            continue
        guia = str(item.get("guia") or "").strip()
        guia_prestador = str(item.get("guia_prestador") or "").strip()
        if not guia or not guia_prestador or guia in guias_na_fila:
            continue
        params = {k: v for k, v in orig_params.items()
                  if k not in ("data_ini", "data_fim", "situacao", "codigoBeneficiario")}
        params.update({
            "guia": guia,
            "numero_guia": guia,
            "GuiaPrestador": guia_prestador,
            "url_relatorio": str(item.get("url_relatorio") or ""),
            "origem_job_id": job.id,
        })
        db.add(JobModel(
            carteirinha_id=job.carteirinha_id,
            id_convenio=6,
            user_id=job.user_id,
            rotina="12",
            status="pending",
            priority=0,
            max_attempts=3,
            depending_id=job.id,
            params=params,
        ))
        guias_na_fila.add(guia)
        criados += 1

    if criados:
        print(
            f"[IPASGO PDF] Job {job.id} (rotina {job.rotina}): {criados} job(s) OP12 de download "
            f"de PDF criado(s) para guia(s) com senha sem PDF armazenado."
        )
    return criados


def _persist_valida_prestador(db: Session, guia_numero: str, codigo_procedimento: str, valida_json: dict) -> int:
    """
    Persiste o JSON `valida_prestador` em public.base_guias para a guia identificada
    por (guia_numero, codigo_procedimento).

    Casamento: prioriza `guia` (numero principal); fallback para `guia_prestador`.
    Filtra tambem por `codigo_terapia` quando informado, para ambiguidade entre
    guias com mesmo numero e terapias diferentes.

    Retorna o numero de linhas atualizadas. Em caso de erro, registra Log WARN
    e retorna 0 (nunca propaga excecao para nao bloquear o consumo do job).

    Estrutura esperada de valida_json (valida_prestador_replication_prompt.yaml):
        {"tipo_json": "All Sucess"|"Thered"|"Null", "guias": {...}}
    ou forma simplificada por guia:
        {"Vinculo_prestador": "Guia Válida"|"...", "codigo_procedimento": "..."}
    """
    if not guia_numero:
        return 0
    try:
        q = db.query(BaseGuia).filter(
            (BaseGuia.guia == str(guia_numero)) | (BaseGuia.guia_prestador == str(guia_numero))
        )
        if codigo_procedimento:
            q = q.filter(BaseGuia.codigo_terapia == str(codigo_procedimento))

        rows = q.all()
        updated = 0
        for row in rows:
            row.valida_prestador = valida_json
            updated += 1
        if updated:
            db.commit()
        else:
            # Nao casou nenhuma guia: registra warning para investigacao manual.
            try:
                db.add(Log(
                    level="WARN",
                    message=(f"[valida_prestador] Guia {guia_numero} (proc={codigo_procedimento}) "
                             "nao casou com nenhuma linha de base_guias para persistir validacao.")
                ))
                db.commit()
            except Exception:
                db.rollback()
        return updated
    except Exception as e:
        try:
            db.rollback()
            db.add(Log(
                level="ERROR",
                message=f"[valida_prestador] Erro ao persistir para guia {guia_numero}: {e}"
            ))
            db.commit()
        except Exception:
            pass
        return 0


def _parse_date(date_str):
    """Parse date string em múltiplos formatos."""
    if not date_str or not isinstance(date_str, str):
        return None
    clean = date_str.strip()[:10]
    try:
        if "-" in clean:
            return datetime.strptime(clean, "%Y-%m-%d").date()
        return datetime.strptime(clean, "%d/%m/%Y").date()
    except (ValueError, TypeError):
        return None


def _parse_int(val, default=0):
    """Parse int de forma segura."""
    try:
        clean = str(val).strip()
        if not clean or clean.lower() in ["none", "null", ""]:
            return default
        return int(clean)
    except (ValueError, TypeError):
        return default


def _trigger_next_workflow_node(db: Session, job):
    """Verifica se há um fluxo de workflow encadeado configurado em user_convenio_workflows.
    Dada a conclusão do nó atual, busca todos os nós filhos vinculados (em paralelo se for grafo)
    e enfileira automaticamente aqueles configurados como modo_execucao=='automatico'."""
    if not job or not job.user_id or not job.id_convenio:
        return

    from models import UserConvenioWorkflow, Job as JobModel

    wf = db.query(UserConvenioWorkflow).filter(
        UserConvenioWorkflow.user_id == job.user_id,
        UserConvenioWorkflow.id_convenio == job.id_convenio
    ).first()

    if not wf or not wf.fluxo_passos:
        return

    passos = wf.fluxo_passos
    current_rotina = str(job.rotina).lower()

    # Encontra o nó atual no grafo pelo código de rotina ou id
    current_node = None
    current_idx = -1
    for i, p in enumerate(passos):
        cod = str(p.get("codigo_rotina", p.get("acao", ""))).lower()
        if cod == current_rotina or (current_rotina in cod):
            current_node = p
            current_idx = i
            break

    if not current_node and current_idx == -1:
        return

    # Determina os próximos nós no grafo
    next_passos = []
    
    # Formato Grafo / Mapa Mental (next_nodes list)
    next_node_ids = current_node.get("next_nodes") if current_node else None
    if not next_node_ids and current_node:
        next_node_ids = current_node.get("next_node_ids")

    if next_node_ids and isinstance(next_node_ids, list):
        for n_id in next_node_ids:
            found_child = next((p for p in passos if p.get("id") == n_id or p.get("step_id") == n_id), None)
            if found_child:
                next_passos.append(found_child)

    # Fallback Sequencial (se não houver next_nodes explícito)
    if not next_passos and current_idx != -1 and current_idx + 1 < len(passos):
        next_passos.append(passos[current_idx + 1])

    params_data = json.loads(job.params) if isinstance(job.params, str) else (job.params or {})

    # Dispara cada nó filho em paralelo caso o modo de execução seja automático
    for next_p in next_passos:
        if next_p.get("modo_execucao") == "automatico":
            next_rotina = next_p.get("codigo_rotina") or next_p.get("acao")
            if not next_rotina:
                continue

            existing_next = db.query(JobModel).filter(
                JobModel.user_id == job.user_id,
                JobModel.id_convenio == job.id_convenio,
                JobModel.rotina == next_rotina,
                JobModel.status.in_(["pending", "processing"])
            ).first()

            if not existing_next:
                new_next_job = JobModel(
                    user_id=job.user_id,
                    id_convenio=job.id_convenio,
                    rotina=next_rotina,
                    status="pending",
                    params=json.dumps(params_data),
                    priority=0
                )
                db.add(new_next_job)
                print(f"[WORKFLOW GRAPH CHAIN] Nó ramificado '{next_p.get('nome_passo', next_p.get('nome'))}' ({next_rotina}) enfileirado em paralelo com sucesso!")


def _unlink_guia_if_eligible(db: Session, agendamento):
    """
    Desvincula a guia do agendamento se ele receber status 'Falta' ou 'Excluído',
    desde que o lote do agendamento NÃO esteja com status 'Enviado' ou 'Fechado'.
    Incrementa o saldo na tabela base_guias.
    """
    if not agendamento or not agendamento.numero_guia:
        return

    # Verifica se o lote está enviado ou fechado
    lote_status = str(getattr(agendamento, 'status_faturamento', '') or getattr(agendamento, 'status_lote', '') or "").lower().strip()
    if lote_status in ["enviado", "fechado"]:
        # Não desvincula se o lote já tiver sido fechado ou enviado
        return

    numero_guia = agendamento.numero_guia
    agendamento.numero_guia = None

    from models import BaseGuia
    base_guia = db.query(BaseGuia).filter(
        BaseGuia.guia == numero_guia,
        BaseGuia.user_id == agendamento.user_id
    ).order_by(BaseGuia.id).first()  # mesma linha que o débito (_descontar_saldo_guia) mexeu

    if base_guia:
        base_guia.saldo = (base_guia.saldo or 0) + 1


def _descontar_saldo_guia(db: Session, agendamento, numero_guia: str):
    """
    Contraparte do vínculo que vem de FORA do hub (sincronia do Evoluir, OP9): o
    agendamento passou a usar a guia, então a guia do tenant devolve -1 no saldo —
    espelho exato do _unlink_guia_if_eligible (+1), para o saldo não mudar só numa
    ponta. Guia que não está na base não tem saldo a descontar (o frontend a
    sinaliza como não cadastrada).
    """
    from models import BaseGuia
    base_guia = db.query(BaseGuia).filter(
        BaseGuia.guia == numero_guia,
        BaseGuia.user_id == agendamento.user_id
    ).order_by(BaseGuia.id).first()

    if base_guia:
        base_guia.saldo = (base_guia.saldo or 0) - 1


def _normalize_status(status_raw, id_convenio: int, item: dict) -> str:
    """Normaliza status da guia considerando mapeamentos por convênio e converte termos liberado -> autorizado."""
    status = str(status_raw).strip() if status_raw else "Autorizado"
    
    # Mapeamento Bradesco (Orizon) - ID 1: Liberada / Exportada são apenas para faturamento e não entram na tabela Guias
    if id_convenio == 1:
        if item.get("descricao"):
            return str(item["descricao"]).strip()
        status_map = {
            "4": "Liberada",
            "5": "Exportada",
            "199": "Pendente",
        }
        if status in status_map:
            return status_map[status]
        if status.lower() in ["liberada", "exportada"]:
            return status

    # Mapeamento AMIL - ID 9: situacao do portal em MAIÚSCULAS (com/sem acento)
    if id_convenio == 9:
        status_upper = status.upper()
        status_map = {
            "AUTORIZADO": "Autorizado",
            "CANCELADO": "Cancelado",
            "EM ANALISE": "Em análise",
            "EM ANÁLISE": "Em análise",
            "ANALISE": "Em análise",
            "ANÁLISE": "Em análise",
        }
        if status_upper in status_map:
            return status_map[status_upper]

    status_lower = status.lower()
    # Converte termos semelhantes a Liberado/Liberada para os padrões Autorizado/Autorizada/Parcialmente autorizada
    if "parcialmente" in status_lower and ("liberad" in status_lower or "autorizad" in status_lower):
        return "Parcialmente autorizada"
    elif "liberada" in status_lower or status_lower == "liberado":
        return "Autorizada" if (status.endswith("a") or "liberada" in status_lower) else "Autorizado"
    elif "autorizada" in status_lower:
        return "Autorizada"
    elif "autorizado" in status_lower:
        return "Autorizado"
    
    return status



# Status válidos para inserção de novas guias
VALID_STATUS = {
    "AUTORIZADO", "AUTORIZADA", "PARCIALMENTE AUTORIZADA",
    "EM ESTUDO", "SOLICITADO", "EM AVALIAÇÃO",
    "EM APROVAÇÃO E AGUARDANDO P", "NEGADO", "CANCELADO",
    "EXPORTADA", "EXPORTADO", "PENDENTE", "FATURADA", "LIBERADA"
}


def is_authorized_status(status_val: str, id_convenio: int) -> bool:
    """
    Verifica se o status normalizado é estritamente autorizado (Autorizado, Autorizada, Parcialmente autorizada).
    Apenas status contendo 'autorizad' são gravados na tabela base_guias.
    Status como Liberada/Exportada do Bradesco Faturamento retornam False e vão para a aba Solicitações.
    """
    if not status_val:
        return False
    status_lower = str(status_val).lower()
    return "autorizad" in status_lower


def _apply_guia_update(existing: BaseGuia, record: dict, user_id: int) -> None:
    """Aplica os campos do record do worker sobre uma linha já existente de base_guias."""
    for key_attr in ["senha", "status_guia", "data_autorizacao", "data_solicitacao",
                     "validade", "qtde_solicitada", "sessoes_autorizadas",
                     "nome_terapia", "guia_prestador", "codigo_beneficiario",
                     "cod_prestador", "timestamp_captura",
                     # AMIL (plano D2): pedidoConfirmado do detalhe da guia
                     "status_token"]:
        if record.get(key_attr) is not None:
            setattr(existing, key_attr, record[key_attr])
    if record.get("carteirinha_id") is not None:
        existing.carteirinha_id = record["carteirinha_id"]
    if user_id:
        # Apenas adota/reafirma o tenant quando há um user_id real: job sem
        # user_id resolvido não pode limpar nem roubar a linha de outro tenant.
        existing.user_id = user_id
    existing.updated_at = datetime.now(timezone.utc)


def _reselect_guia_por_chave_indice(db: Session, record: dict):
    """
    Re-busca em base_guias pela chave EXATA do índice único uq_guia_conv_ter_cart
    (guia, COALESCE(id_convenio,0), COALESCE(codigo_terapia,''), COALESCE(carteirinha_id,0)),
    sem filtro de user_id. Usado no fallback de IntegrityError: outro runner/writer
    gravou a mesma chave entre o pré-check e o flush.
    """
    norm_ter = str(record.get("codigo_terapia")).strip() if record.get("codigo_terapia") else ""
    return db.query(BaseGuia).filter(
        BaseGuia.guia == record["guia"],
        func.coalesce(BaseGuia.id_convenio, 0) == (record.get("id_convenio") or 0),
        func.coalesce(BaseGuia.codigo_terapia, '') == norm_ter,
        func.coalesce(BaseGuia.carteirinha_id, 0) == (record.get("carteirinha_id") or 0),
    ).first()


def backfill_carteirinha_em_guias(db: Session, pares: list) -> dict:
    """
    Re-vincula guias/solicitações órfãs quando o codigo_beneficiario de uma
    carteirinha é cadastrado ou corrigido.

    Guias importadas antes de a carteirinha ter o código ficam com
    carteirinha_id NULL: aparecem sem nome do paciente na aba Guias e somem
    no filtro por paciente, até que uma reimportação cubra aquela guia. Ao
    criar/editar o código na carteirinha, este backfill resolve
    retroativamente as linhas do mesmo tenant.

    pares: lista de (carteirinha_id, codigo_beneficiario, user_id).
    Nunca lança; falhas são apenas logadas (o cadastro da carteirinha não
    pode falhar por causa do backfill).
    """
    counts = {"guias": 0, "solicitacoes": 0}
    try:
        limpos = []
        for cid, cod, uid in pares or []:
            cod_str = str(cod).strip() if cod else ""
            if cod_str and cid and uid:
                limpos.append((int(cid), cod_str, int(uid)))
        if not limpos:
            return counts

        values_sql = ", ".join(
            f"(CAST(:c{i} AS int), CAST(:d{i} AS text), CAST(:u{i} AS int))"
            for i in range(len(limpos))
        )
        bind = {}
        for i, (cid, cod, uid) in enumerate(limpos):
            bind[f"c{i}"] = cid
            bind[f"d{i}"] = cod
            bind[f"u{i}"] = uid

        res = db.execute(text(f"""
            UPDATE public.base_guias AS g
               SET carteirinha_id = v.cid, updated_at = now()
              FROM (VALUES {values_sql}) AS v(cid, cod, uid)
             WHERE g.carteirinha_id IS NULL
               AND g.user_id = v.uid
               AND g.codigo_beneficiario = v.cod
        """), bind)
        counts["guias"] = res.rowcount or 0

        # solicitacoes não tem codigo_beneficiario: vincula pelas guias que
        # já apontam para a carteirinha (base_guia_id -> base_guias)
        res2 = db.execute(text(f"""
            UPDATE public.solicitacoes AS s
               SET carteirinha_id = v.cid, updated_at = now()
              FROM public.base_guias AS b, (VALUES {values_sql}) AS v(cid, cod, uid)
             WHERE s.base_guia_id = b.id
               AND b.carteirinha_id = v.cid
               AND s.carteirinha_id IS NULL
        """), bind)
        counts["solicitacoes"] = res2.rowcount or 0
        db.commit()
    except Exception as e:
        try:
            db.rollback()
        except Exception:
            pass
        print(f"[BACKFILL_CARTEIRINHA] Erro: {e}")
    return counts



def _ensure_carteirinha_amil(db: Session, item: dict, user_id: int):
    """
    AMIL (id_convenio=9): garante Carteirinha vinculada ao beneficiário do record
    com o nome do paciente (numeroAssociado/nomeAssociado — plano AMIL §3, D1).

    O fluxo genérico só casa por codigo_beneficiario já cadastrado; sem isto a
    guia nova entraria órfã (sem paciente na aba Guias e fora do filtro por
    paciente). Busca por codigo_beneficiario e depois pelo número da carteirinha;
    existindo, apenas garante nome/número; não existindo, cria a carteirinha.

    Retorna o id da carteirinha (existente ou criada) ou None.
    """
    from models import Carteirinha

    cod_benef = str(item.get("codigo_beneficiario") or "").strip()
    num_cart = str(item.get("carteirinha") or "").strip()
    nome_pac = str(item.get("paciente") or "").strip()
    if not cod_benef and not num_cart:
        return None

    cart = None
    if cod_benef:
        cart = db.query(Carteirinha).filter(
            Carteirinha.codigo_beneficiario == cod_benef,
            Carteirinha.user_id == user_id
        ).first()
    if not cart and num_cart:
        cart = db.query(Carteirinha).filter(
            Carteirinha.carteirinha == num_cart,
            Carteirinha.user_id == user_id
        ).first()

    if cart:
        # Apenas garante o nome do beneficiário (e o número, se ainda vazio)
        if nome_pac and not (cart.paciente or "").strip():
            cart.paciente = nome_pac
        if num_cart and not (cart.carteirinha or "").strip():
            cart.carteirinha = num_cart
        return cart.id

    # Criação com savepoint (mesmo padrão dos inserts de base_guias abaixo:
    # corrida no índice único não pode derrubar o job inteiro)
    nested = db.begin_nested()
    nova = Carteirinha(
        carteirinha=num_cart or None,
        codigo_beneficiario=cod_benef or None,
        paciente=nome_pac or None,
        id_convenio=9,
        user_id=user_id,
        status="ativo",
    )
    db.add(nova)
    try:
        db.flush()
        nested.commit()
        return nova.id
    except IntegrityError:
        nested.rollback()
        return None


def _sync_amil_op2_elegibilidade(db: Session, job, synced_counts: dict) -> int:
    """
    Consome o resultado da OP2 (Elegibilidade) da AMIL (id_convenio=9):
    - Atualiza public.carteirinhas com o status ('ativo' se elegivel=True,
      'inativo' se elegivel=False), paciente (nome_beneficiario), codigo_beneficiario,
      codigo_benef_status (situacao do portal: ATIVO/INATIVO/NAO_ENCONTRADO) e
      codigo_benef_validado_em.
    - Se a carteirinha foi consultada de forma avulsa (sem carteirinha_id) e
      foi encontrada no portal (encontrado=True), garante/cria o registro em
      public.carteirinhas para o user_id do job.
    """
    from models import Carteirinha

    res_data = job.result_data
    items = []
    if isinstance(res_data, list):
        items = res_data
    elif isinstance(res_data, dict):
        data_inner = res_data.get("data")
        if isinstance(data_inner, list):
            items = data_inner
        elif isinstance(data_inner, dict):
            items = [data_inner]
        else:
            items = [res_data]

    now_utc = datetime.now(timezone.utc)
    updated = 0

    for item in items:
        if not isinstance(item, dict) or "elegivel" not in item:
            continue
        num_cart = str(item.get("carteirinha") or "").strip()
        nome_benef = str(item.get("nome_beneficiario") or "").strip()
        elegivel = bool(item.get("elegivel"))
        encontrado = bool(item.get("encontrado", elegivel))
        situacao = str(item.get("situacao") or ("ATIVO" if elegivel else "INATIVO")).strip()

        cart = None
        if job.carteirinha_id:
            cart = db.query(Carteirinha).filter(
                Carteirinha.id == job.carteirinha_id,
                Carteirinha.user_id == job.user_id,
            ).first()
        if not cart and num_cart:
            cart = db.query(Carteirinha).filter(
                Carteirinha.carteirinha == num_cart,
                Carteirinha.id_convenio == 9,
                Carteirinha.user_id == job.user_id,
            ).first()
        if not cart and num_cart:
            cart = db.query(Carteirinha).filter(
                Carteirinha.codigo_beneficiario == num_cart,
                Carteirinha.user_id == job.user_id,
            ).first()

        if cart:
            cart.status = "ativo" if elegivel else "inativo"
            cart.codigo_benef_status = situacao
            cart.codigo_benef_validado_em = now_utc
            if nome_benef and (not (cart.paciente or "").strip() or cart.is_temporary):
                cart.paciente = nome_benef
            if num_cart and not (cart.codigo_beneficiario or "").strip():
                cart.codigo_beneficiario = num_cart
            if num_cart and not (cart.carteirinha or "").strip():
                cart.carteirinha = num_cart
            updated += 1
            synced_counts["updated"] = synced_counts.get("updated", 0) + 1
        elif encontrado and num_cart and job.user_id:
            nested = db.begin_nested()
            nova = Carteirinha(
                carteirinha=num_cart,
                codigo_beneficiario=num_cart,
                paciente=nome_benef or None,
                id_convenio=9,
                user_id=job.user_id,
                status="ativo" if elegivel else "inativo",
                codigo_benef_status=situacao,
                codigo_benef_validado_em=now_utc,
            )
            db.add(nova)
            try:
                db.flush()
                nested.commit()
                updated += 1
                synced_counts["inserted"] = synced_counts.get("inserted", 0) + 1
            except IntegrityError:
                nested.rollback()

    return updated


def _cadastrar_codigos_faturamento(db: Session, pares: list, id_convenio: int) -> int:
    """
    Cadastra o vínculo codigo_procedimento → faturamento na tabela de códigos
    public.procedimentos (decisão D2 revisada do plano AMIL: o pacote de
    faturamento da API AMIL — pacotesAutorizados[].codigo — NÃO vira coluna de
    base_guias; é o código de faturamento do procedimento no portal).

    Procedimento já existente para (codigo_procedimento, convenio): apenas
    preenche/atualiza `faturamento` (e o `nome`, se vazio). Não existente:
    cria com status ativo. Savepoint por insert — corrida não derruba o job.

    Retorna a quantidade de vínculos garantidos.
    """
    from models import Procedimento

    # Dedup por código (o worker emite o mesmo pacote para cada procedimento
    # da guia; múltiplas guias repetem os pares)
    vistos = {}
    for p in pares:
        cod = str(p.get("codigo_procedimento") or "").strip()
        fat = str(p.get("faturamento") or "").strip()
        if cod and fat:
            vistos[cod] = {"faturamento": fat, "nome": str(p.get("nome") or "").strip()}
    if not vistos:
        return 0

    garantidos = 0
    for cod, info in vistos.items():
        proc = db.query(Procedimento).filter(
            Procedimento.codigo_procedimento == cod,
            Procedimento.id_convenio == id_convenio
        ).first()
        if proc:
            if (proc.faturamento or "").strip() != info["faturamento"]:
                proc.faturamento = info["faturamento"]
                garantidos += 1
            if info["nome"] and not (proc.nome or "").strip():
                proc.nome = info["nome"]
        else:
            nested = db.begin_nested()
            try:
                db.add(Procedimento(
                    codigo_procedimento=cod,
                    nome=info["nome"] or None,
                    faturamento=info["faturamento"],
                    status="ativo",
                    id_convenio=id_convenio,
                ))
                db.flush()
                nested.commit()
                garantidos += 1
            except IntegrityError:
                nested.rollback()
    return garantidos


def bulk_upsert_guias_from_json(
    db: Session,
    results: list,
    id_convenio: int,
    user_id: int,
    carteirinha_id: int = None,
    job_id: int = None,
) -> dict:
    """
    Realiza bulk upsert de guias a partir do JSON retornado pelo worker.
    Separa guias autorizadas/liberadas para base_guias e as pendentes/negadas para solicitacoes.
    """
    if not results:
        return {"total": 0, "affected_rows": 0, "skipped": 0}
    
    # 1. Coletar códigos de beneficiário para lookup em batch
    codigos_benef = set()
    for item in results:
        if isinstance(item, dict) and item.get("codigo_beneficiario"):
            codigos_benef.add(item["codigo_beneficiario"])
            
    carteirinha_map = {}
    if codigos_benef:
        from models import Carteirinha
        carts = db.query(Carteirinha).filter(
            Carteirinha.codigo_beneficiario.in_(list(codigos_benef)),
            Carteirinha.user_id == user_id
        ).all()
        for cart in carts:
            carteirinha_map[cart.codigo_beneficiario] = cart.id
            
    records = []
    skipped = 0
    codigos_faturamento = []

    for item in results:
        if not isinstance(item, dict):
            skipped += 1
            continue
        # Normalizar status
        status_val = _normalize_status(
            item.get("status_guia", item.get("status", "Autorizado")),
            id_convenio, item
        )
        
        guia_num = str(item.get("numero_guia", item.get("guia", ""))).strip()
        if not guia_num:
            skipped += 1
            continue
        
        codigo_terapia_val = item.get("codigo_terapia", item.get("codigo_procedimento"))
        
        # Resolver carteirinha_id dinâmico se necessário
        current_cid = carteirinha_id or item.get("carteirinha_id")
        if not current_cid and item.get("codigo_beneficiario"):
            current_cid = carteirinha_map.get(item["codigo_beneficiario"])

        # AMIL (9): o worker envia carteirinha=numeroAssociado e paciente=
        # nomeAssociado — garante vínculo/criação da carteirinha com o nome do
        # beneficiário (o fluxo genérico só casa codigo_beneficiario cadastrado)
        if id_convenio == 9 and (item.get("carteirinha") or item.get("paciente")):
            current_cid = _ensure_carteirinha_amil(db, item, user_id) or current_cid

        # Parse timestamp_captura
        ts_captura_raw = item.get("timestamp_captura")
        ts_captura_val = None
        if ts_captura_raw:
            if isinstance(ts_captura_raw, datetime):

                ts_captura_val = ts_captura_raw
            else:
                for fmt in ["%d/%m/%Y %H:%M", "%d/%m/%Y %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M:%S.%fZ"]:
                    try:
                        ts_captura_val = datetime.strptime(str(ts_captura_raw).strip(), fmt)
                        break
                    except ValueError:
                        continue

        records.append({
            "id_convenio": id_convenio,
            "carteirinha_id": current_cid,
            "guia": guia_num,
            "guia_prestador": item.get("guia_prestador"),
            "historico_observacoes": item.get("historico_observacoes"),
            "anexos_guia": item.get("anexos_guia"),
            "codigo_terapia": codigo_terapia_val,
            "nome_terapia": item.get("nome_terapia"),
            "senha": str(item.get("senha", "")).strip() if item.get("senha") else None,
            "status_guia": status_val,
            # Cronologia CHECK 0127: sol := min(sol, aut) — payload do portal vem
            # com sol = dia da captura > aut (regressão job 31718, quarentenado)
            "data_solicitacao": datas_saneadas_val(
                _parse_date(item.get("data_solicitacao")),
                _parse_date(item.get("data_autorizacao")),
            ),
            "data_autorizacao": _parse_date(item.get("data_autorizacao")),
            "validade": _parse_date(
                item.get("validade_senha", item.get("data_validade", item.get("validade")))
            ),
            "qtde_solicitada": _parse_int(
                item.get("qtde_solicitada", item.get("qtde_solicitado")), 0
            ),
            "sessoes_autorizadas": _parse_int(
                item.get("qtde_autorizada",
                         item.get("sessoes_autorizadas",
                                  item.get("qtde_autorizado"))), 0
            ),
            "codigo_beneficiario": item.get("codigo_beneficiario"),
            "cod_prestador": item.get("cod_prestador"),
            # AMIL (plano D2): pedidoConfirmado do detalhe da guia. O pacote de
            # faturamento não é coluna de base_guias — vai para a tabela de
            # códigos (procedimentos.faturamento) via _cadastrar_codigos_faturamento.
            "status_token": item.get("status_token"),
            "user_id": user_id,
            "timestamp_captura": ts_captura_val
        })

        # AMIL: pacote de faturamento (pacotesAutorizados[].codigo) vinculado ao
        # código do procedimento — coleta para cadastro em procedimentos (D2 revisada)
        pacote_cod = str(item.get("codigo_faturamento") or "").strip()
        if pacote_cod and codigo_terapia_val:
            codigos_faturamento.append({
                "codigo_procedimento": str(codigo_terapia_val).strip(),
                "nome": str(item.get("nome_terapia") or "").strip(),
                "faturamento": pacote_cod,
            })

    if not records:
        return {"total": len(results), "inserted": 0, "updated": 0, "skipped": skipped, "affected_rows": 0}

    # AMIL (D2 revisada): cadastro dos vínculos proc→faturamento em procedimentos.
    # Metadado de códigos — falha aqui não pode impedir a gravação das guias.
    if codigos_faturamento:
        try:
            _cadastrar_codigos_faturamento(db, codigos_faturamento, id_convenio)
        except Exception as cod_err:
            print(f"[CODIGOS_FATURAMENTO] Erro no cadastro: {cod_err}")

    authorized_records = []
    non_authorized_records = []
    
    for r in records:
        if is_authorized_status(r["status_guia"], id_convenio):
            # historico_observacoes e anexos_guia existem apenas em solicitacoes; a guia
            # autorizada sai da fila e não persiste as colunas (BaseGuia não as tem)
            r.pop("historico_observacoes", None)
            r.pop("anexos_guia", None)
            authorized_records.append(r)
        else:
            non_authorized_records.append(r)
            
    count_inserted = 0
    count_updated = 0
    
    # ─── PROCESSAR GUIAS AUTORIZADAS (base_guias) ───
    if authorized_records:
        guia_list = list({r["guia"] for r in authorized_records})
        convenio_list = list({r["id_convenio"] for r in authorized_records})

        # Pré-check SEM filtro de user_id: o índice único uq_guia_conv_ter_cart é
        # global (não inclui user_id). Se filtrar por user, uma linha de outro
        # tenant com a mesma guia não é vista e o INSERT abaixo viola o índice
        # (causa-raiz das quarentenas de 2026-09). A guarda de tenant no loop
        # (existing.user_id != user_id -> skip) decide o que fazer com cada linha.
        existing_guias = db.query(BaseGuia).filter(
            BaseGuia.guia.in_(guia_list),
            BaseGuia.id_convenio.in_(convenio_list)
        ).all()

        existing_map = {}
        for eg in existing_guias:
            norm_guia = str(eg.guia).strip()
            norm_conv = eg.id_convenio
            norm_ter = str(eg.codigo_terapia).strip() if eg.codigo_terapia else ""
            key = (norm_guia, norm_conv, norm_ter)
            if key not in existing_map or (eg.carteirinha_id and not existing_map[key].carteirinha_id):
                existing_map[key] = eg

        for record in authorized_records:
            norm_guia = record["guia"]
            norm_conv = record["id_convenio"]
            norm_ter = str(record["codigo_terapia"]).strip() if record["codigo_terapia"] else ""

            key = (norm_guia, norm_conv, norm_ter)
            existing = existing_map.get(key)

            if existing:
                if existing.user_id and existing.user_id != user_id:
                    skipped += 1
                    continue

                # Update
                _apply_guia_update(existing, record, user_id)
                count_updated += 1
            else:
                new_guia = BaseGuia(**record)
                new_guia.created_at = datetime.now(timezone.utc)
                new_guia.updated_at = datetime.now(timezone.utc)
                # Savepoint ANTES do add: begin_nested() tira um snapshot da sessão
                # com flush implícito dos objetos pendentes — se o INSERT entrar no
                # snapshot, ele roda FORA do SAVEPOINT e não pode ser revertido.
                nested = db.begin_nested()
                db.add(new_guia)
                try:
                    db.flush()
                    nested.commit()
                    existing_map[key] = new_guia
                    count_inserted += 1
                except IntegrityError:
                    # Corrida: outro runner/writer gravou a mesma chave entre o
                    # pré-check e o flush. Desfaz só este INSERT (savepoint), adota
                    # a linha existente e segue pelo caminho de update — o job não
                    # pode mais morrer por UniqueViolation (incidente job #10791).
                    # (o rollback do savepoint já expurga new_guia da sessão)
                    nested.rollback()
                    raced = _reselect_guia_por_chave_indice(db, record)
                    if raced:
                        if raced.user_id and raced.user_id != user_id:
                            skipped += 1
                        else:
                            _apply_guia_update(raced, record, user_id)
                            existing_map[key] = raced
                            count_updated += 1
                    else:
                        # Constraint diversa (não é a chave do índice): reprovar
                        # o registro sem derrubar o job inteiro.
                        skipped += 1
                
            # Atualizar status em solicitações caso exista e vincular base_guia_id
            from models import Solicitacao
            sol = None
            if job_id:
                sol = db.query(Solicitacao).filter(
                    Solicitacao.job_id == job_id,
                    Solicitacao.user_id == user_id,
                    Solicitacao.codigo_terapia == record["codigo_terapia"],
                    Solicitacao.carteirinha_id == record["carteirinha_id"]
                ).first()

            # ── Cadeia TISS (plano E6.1): para guia AUTORIZADA capturada do portal
            # sem cadeia da plataforma, garante solicitacao_pedidos/autorizacoes/
            # guias + solicitacao origem=EXTERNA_PORTAL (idempotente; falha aqui
            # NÃO derruba o job — savepoint por guia dentro do serviço).
            try:
                from services.solicitacao_externa_service import garantir_cadeia_tiss
                bg_atual = existing_map.get(key)
                if bg_atual is not None and bg_atual.autorizacao_id is None:
                    garantir_cadeia_tiss(db, bg_atual, origem="EXTERNA_PORTAL")
            except Exception as cadeia_err:  # metadado não impede a gravação
                print(f"[TISS_EXTERNA] erro na cadeia da guia {norm_guia}: {cadeia_err}")

            if not sol:
                sol = db.query(Solicitacao).filter(
                    Solicitacao.guia == norm_guia,
                    Solicitacao.id_convenio == norm_conv,
                    Solicitacao.codigo_terapia == record["codigo_terapia"],
                    Solicitacao.user_id == user_id
                ).first()

            if not sol:
                # Fallback tolerante (guia 25939699): o portal pode reportar
                # codigo_terapia/carteirinha diferentes entre a listagem de
                # solicitações e a de guias autorizadas; sem este fallback a
                # solicitação ficava órfã para sempre ('Aguardando...' na aba
                # Solicitações com a guia autorizada na aba Guias). Só adota
                # quando existe exatamente UMA candidata pendente para a guia
                # cujo procedimento NÃO está no mesmo lote como pendente.
                terapias_pendentes_no_lote = {
                    (r["guia"], r["id_convenio"],
                     str(r["codigo_terapia"]).strip() if r["codigo_terapia"] else "")
                    for r in non_authorized_records
                }
                candidatas = db.query(Solicitacao).filter(
                    Solicitacao.guia == norm_guia,
                    Solicitacao.id_convenio == norm_conv,
                    Solicitacao.user_id == user_id,
                    Solicitacao.base_guia_id.is_(None),
                    ~Solicitacao.status_solicitacao.ilike('%autorizad%')
                ).all()
                candidatas = [
                    c for c in candidatas
                    if (norm_guia, norm_conv,
                        str(c.codigo_terapia).strip() if c.codigo_terapia else "")
                    not in terapias_pendentes_no_lote
                ]
                sol = candidatas[0] if len(candidatas) == 1 else None
                
            if sol:
                conflict_sol = db.query(Solicitacao).filter(
                    Solicitacao.guia == norm_guia,
                    Solicitacao.id_convenio == norm_conv,
                    Solicitacao.codigo_terapia == record["codigo_terapia"],
                    Solicitacao.carteirinha_id == record["carteirinha_id"],
                    Solicitacao.user_id == user_id,
                    Solicitacao.id != sol.id
                ).first()
                
                if conflict_sol:
                    conflict_sol.job_id = job_id or conflict_sol.job_id
                    conflict_sol.status_solicitacao = record["status_guia"]
                    conflict_sol.base_guia_id = existing_map[key].id
                    conflict_sol.sessoes_autorizadas = record["sessoes_autorizadas"]
                    conflict_sol.senha = record["senha"]
                    conflict_sol.validade = record["validade"]
                    conflict_sol.data_autorizacao = record["data_autorizacao"]
                    conflict_sol.updated_at = datetime.now(timezone.utc)
                    db.delete(sol)
                else:
                    sol.guia = norm_guia
                    sol.status_solicitacao = record["status_guia"]
                    sol.base_guia_id = existing_map[key].id
                    sol.sessoes_autorizadas = record["sessoes_autorizadas"]
                    sol.senha = record["senha"]
                    sol.validade = record["validade"]
                    sol.data_autorizacao = record["data_autorizacao"]
                    sol.updated_at = datetime.now(timezone.utc)
                
    # ─── PROCESSAR GUIAS NÃO AUTORIZADAS (solicitacoes) ───
    if non_authorized_records:
        from models import Solicitacao
        guia_list = list({r["guia"] for r in non_authorized_records})
        convenio_list = list({r["id_convenio"] for r in non_authorized_records})
        
        existing_sols = db.query(Solicitacao).filter(
            Solicitacao.user_id == user_id,
            Solicitacao.guia.in_(guia_list),
            Solicitacao.id_convenio.in_(convenio_list)
        ).all()
        
        existing_sol_map = {}
        for es in existing_sols:
            norm_guia = str(es.guia).strip()
            norm_conv = es.id_convenio
            norm_ter = str(es.codigo_terapia).strip() if es.codigo_terapia else ""
            key = (norm_guia, norm_conv, norm_ter)
            existing_sol_map[key] = es
            
        for record in non_authorized_records:
            norm_guia = record["guia"]
            norm_conv = record["id_convenio"]
            norm_ter = str(record["codigo_terapia"]).strip() if record["codigo_terapia"] else ""
            
            key = (norm_guia, norm_conv, norm_ter)
            existing_sol = None
            if job_id:
                # FIX (incidente AMIL 28845/28846): o filtro PRECISA incluir a
                # guia — a AMIL tem múltiplos pedidos (guias distintas) com a
                # MESMA terapia+carteirinha; sem a guia, o registro posterior
                # achava a linha do anterior e o UPDATE sobrescrevia a guia
                # (6 solicitacoes CANCELADO perdidas por run).
                existing_sol = db.query(Solicitacao).filter(
                    Solicitacao.job_id == job_id,
                    Solicitacao.user_id == user_id,
                    Solicitacao.guia == record["guia"],
                    Solicitacao.codigo_terapia == record["codigo_terapia"],
                    Solicitacao.carteirinha_id == record["carteirinha_id"]
                ).first()

            if not existing_sol:
                existing_sol = existing_sol_map.get(key)
            
            if existing_sol:
                if existing_sol.user_id and existing_sol.user_id != user_id:
                    skipped += 1
                    continue
                
                # Check for unique constraint conflict
                conflict_sol = db.query(Solicitacao).filter(
                    Solicitacao.guia == record["guia"],
                    Solicitacao.id_convenio == record["id_convenio"],
                    Solicitacao.codigo_terapia == record["codigo_terapia"],
                    Solicitacao.carteirinha_id == record["carteirinha_id"],
                    Solicitacao.user_id == user_id,
                    Solicitacao.id != existing_sol.id
                ).first()
                
                if conflict_sol:
                    conflict_sol.job_id = job_id or conflict_sol.job_id
                    for key_attr in ["senha", "validade", "qtde_solicitada", "sessoes_autorizadas",
                                     "nome_terapia", "codigo_beneficiario", "data_solicitacao", "data_autorizacao",
                                     "guia_prestador", "historico_observacoes", "anexos_guia"]:
                        if record.get(key_attr) is not None:
                            setattr(conflict_sol, key_attr, record[key_attr])
                    conflict_sol.status_solicitacao = record["status_guia"]
                    conflict_sol.updated_at = datetime.now(timezone.utc)
                    db.delete(existing_sol)
                else:
                    # Update
                    existing_sol.guia = record["guia"]
                    for key_attr in ["senha", "validade", "qtde_solicitada", "sessoes_autorizadas",
                                     "nome_terapia", "codigo_beneficiario", "data_solicitacao", "data_autorizacao",
                                     "guia_prestador", "historico_observacoes", "anexos_guia"]:
                        if record.get(key_attr) is not None:
                            setattr(existing_sol, key_attr, record[key_attr])
                    existing_sol.status_solicitacao = record["status_guia"]
                    if record.get("carteirinha_id") is not None:
                        existing_sol.carteirinha_id = record["carteirinha_id"]
                    existing_sol.user_id = user_id
                    existing_sol.updated_at = datetime.now(timezone.utc)
            else:
                # Criar nova solicitação (savepoint antes do add, ver bloco de
                # base_guias acima: begin_nested() daria flush implícito).
                nested_sol = db.begin_nested()
                new_sol = Solicitacao(
                    user_id=user_id,
                    carteirinha_id=record["carteirinha_id"],
                    id_convenio=record["id_convenio"],
                    guia=record["guia"],
                    guia_prestador=record.get("guia_prestador"),
                    historico_observacoes=record.get("historico_observacoes"),
                    anexos_guia=record.get("anexos_guia"),
                    codigo_terapia=record["codigo_terapia"],
                    nome_terapia=record["nome_terapia"],
                    qtde_solicitada=record["qtde_solicitada"],
                    sessoes_autorizadas=record["sessoes_autorizadas"],
                    data_solicitacao=record["data_solicitacao"],
                    data_autorizacao=record["data_autorizacao"],
                    senha=record["senha"],
                    validade=record["validade"],
                    status_solicitacao=record["status_guia"],
                    job_id=job_id
                )
                db.add(new_sol)
                try:
                    db.flush()
                    nested_sol.commit()
                    existing_sol_map[key] = new_sol
                except IntegrityError:
                    # Mesma corrida protegida em base_guias: adotar a linha
                    # existente e atualizar em vez de derrubar o job.
                    # (o rollback do savepoint já expurga new_sol da sessão)
                    nested_sol.rollback()
                    raced_sol = db.query(Solicitacao).filter(
                        Solicitacao.guia == record["guia"],
                        Solicitacao.id_convenio == record["id_convenio"],
                        Solicitacao.codigo_terapia == record["codigo_terapia"],
                        Solicitacao.carteirinha_id == record["carteirinha_id"],
                        Solicitacao.user_id == user_id
                    ).first()
                    if raced_sol:
                        for key_attr in ["senha", "validade", "qtde_solicitada", "sessoes_autorizadas",
                                         "nome_terapia", "codigo_beneficiario", "data_solicitacao", "data_autorizacao",
                                         "guia_prestador", "historico_observacoes", "anexos_guia"]:
                            if record.get(key_attr) is not None:
                                setattr(raced_sol, key_attr, record[key_attr])
                        raced_sol.status_solicitacao = record["status_guia"]
                        raced_sol.updated_at = datetime.now(timezone.utc)
                        existing_sol_map[key] = raced_sol
                    else:
                        skipped += 1
                
            # Remover de base_guias se existir lá por engano — EXCETO se o mesmo
            # lote traz a guia como autorizada: o portal lista uma linha por
            # procedimento e a mesma guia pode conviver com status distintos;
            # a linha irmã pendente não pode apagar a linha autorizada.
            existing_base = db.query(BaseGuia).filter(
                BaseGuia.guia == norm_guia,
                BaseGuia.id_convenio == norm_conv,
                BaseGuia.codigo_terapia == record["codigo_terapia"],
                BaseGuia.user_id == user_id
            ).first()
            autorizada_no_lote = any(
                r["guia"] == norm_guia
                and r["id_convenio"] == norm_conv
                and (str(r["codigo_terapia"]).strip() if r["codigo_terapia"] else "") == norm_ter
                for r in authorized_records
            )
            if existing_base and not autorizada_no_lote:
                db.delete(existing_base)
                
    db.commit()
    try:
        from cache import cache
        cache.invalidate_tenant(user_id)
    except Exception as cache_err:
        print(f"Error invalidating cache for user {user_id} in bulk_upsert_guias_from_json: {cache_err}")

    
    return {
        "total": len(results),
        "inserted": count_inserted,
        "updated": count_updated,
        "skipped": skipped,
        "affected_rows": count_inserted + count_updated,
    }


def bulk_insert_carteirinhas(
    db: Session,
    records: list[dict],
    user_id: int,
) -> dict:
    """
    Bulk insert de carteirinhas ignorando duplicatas.
    Usa INSERT ... ON CONFLICT DO NOTHING no índice único
    (carteirinha, COALESCE(id_convenio,0), user_id) — migration 0110.

    Args:
        db: Sessão SQLAlchemy
        records: Lista de dicts com dados das carteirinhas
        user_id: ID do usuário (tenant)

    Returns:
        dict com contadores
    """
    from models import Carteirinha
    
    if not records:
        return {"total": 0, "inserted": 0, "skipped": 0}
    
    # Normalizar registros
    normalized = []
    for r in records:
        normalized.append({
            "carteirinha": str(r.get("carteirinha", "")).strip(),
            "paciente": str(r.get("paciente", "")).strip() if r.get("paciente") else None,
            "id_paciente": str(r.get("id_paciente", "")).strip() if r.get("id_paciente") else None,
            "codigo_beneficiario": str(r.get("codigo_beneficiario", "")).strip() if r.get("codigo_beneficiario") else None,
            "id_convenio": r.get("id_convenio"),
            "user_id": user_id,
            "status": r.get("status", "ativo"),
        })
    
    # Filtrar registros sem carteirinha
    normalized = [r for r in normalized if r["carteirinha"]]
    
    if not normalized:
        return {"total": 0, "inserted": 0, "skipped": 0}
    
    # INSERT ON CONFLICT DO NOTHING — inferência pelo índice expressão da 0110
    stmt = pg_insert(Carteirinha).values(normalized)
    stmt = stmt.on_conflict_do_nothing(
        index_elements=[
            text("carteirinha"),
            text("COALESCE(id_convenio, 0)"),
            text("user_id"),
        ]
    )
    
    result = db.execute(stmt)
    db.commit()
    
    inserted = result.rowcount
    return {
        "total": len(normalized),
        "inserted": inserted,
        "skipped": len(normalized) - inserted,
    }


def _extract_results_list(result_data):
    if not result_data:
        return []
    if isinstance(result_data, list):
        return result_data
    if isinstance(result_data, dict):
        d1 = result_data.get("data")
        if isinstance(d1, list):
            return d1
        if isinstance(d1, dict):
            d2 = d1.get("data")
            if isinstance(d2, list):
                return d2
            return [d1]
        return [result_data]
    return []


def _resolve_job_integrador(db: Session, job):
    """id_integrador (espaço W, worker.integradores) do convênio do job.

    Usa o mapeamento 1:N convenios.id_integrador; None quando sem mapeamento."""
    from models import Convenio
    row = db.query(Convenio.id_integrador).filter(Convenio.id_convenio == job.id_convenio).first()
    return row[0] if row and row[0] else None


# Status do hub que uma exclusão por AUSÊNCIA da grade não mexe (a guia já está em
# faturamento). Substituída/reposição/cancelada no portal é informação explícita do
# portal e vira Excluído mesmo assim (_unlink_guia_if_eligible protege lote enviado/fechado).
_STATUS_PROTEGIDOS_ORFAO = ("Excluído", "Faturado", "Faturamento Solicitado")


def _sync_evoluir_op9(db: Session, job, synced_counts: dict):
    """OP9 Evoluir (onda 2, DEV-11): upserta a grade da agenda via de-para (D8/0140).

    Identidade: id_externo = id do item OU chave composta nome|data|sala|profissional
    (texto do portal), único por (user_id, id_integrador). Item cuja chave, com o
    texto normalizado, é a de uma linha já gravada reusa a chave gravada: caixa ou
    acento diferente entre relatório e grade não duplica a linha.
    Entidades resolvidas pelo mapeamento_service com as chaves universais do portal
    (plano_saude_id, paciente_id, profissional_id). Placeholder tolerante (§5.4):
    agendamento sempre salvo; pendências ficam na fila do de-para.
    Itens sem plano (a grade não o traz) fecham o convênio pela carteirinha quando o
    paciente tem um único; com vários fica sem convênio (pendente no de-para).
    Status (V5: o status vem da grade do portal — é a legenda da Agenda):
      nova / pré-confirmada → A Confirmar | confirmada → Confirmado
      concluida → Confirmado + evolucao_registrada = TRUE (0141) | falta → Falta
    Substituída, reposição (marcador) e cancelada não entram: a linha já gravada
    vira Excluído (convenção do CLMF), sem criar linha nova. Linha do portal que
    sumiu da grade dentro da janela também vira Excluído — só quando a grade foi
    lida inteira (payload com `grade_na_janela`); no fallback só-relatório nada é
    excluído a mais. A duplicata do mesmo atendimento gravada com outro texto por
    sincronias antigas (relatório × grade) sai no mesmo passo: só a linha canônica
    é atualizada, a outra vira Excluído.
    Tipo_atendimento é do hub (a grade não o traz): a sincronia não o apaga.
    Guia (V5.1): o worker lê no portal, por ITEM de procedimento, a guia de cada
    atendimento (Pré-Faturamento + detalhe). Item do payload com a chave
    `numero_guia` é autoritativo: número → agendamentos.numero_guia, descontando 1
    do saldo da guia na base_guias do tenant (o que o vínculo por trigger faz);
    '' → o portal não tem guia, e a guia que o hub tinha é desvinculada com o saldo
    de volta (mesma regra da Falta); sem a chave → sem informação, o hub não mexe.
    Falta fica sem guia (regra do hub) mesmo que o portal liste uma. Atendimento
    com mais de um procedimento vem com `guias_itens` (uma guia por item, na ordem
    do portal): em numero_guia só cabe a 1ª — os itens ficam no payload do job até
    a agendamento_itens existir (plano TISS §0.3)."""
    from sqlalchemy import text as sa_text
    from sqlalchemy.dialects.postgresql import insert as pg_insert
    from sqlalchemy import func, case
    from datetime import datetime as _dt

    from services import mapeamento_service
    from services.normalizacao import normalizar_texto
    from models import Agendamento, BaseGuia, Carteirinha, Convenio

    rd = job.result_data if isinstance(job.result_data, dict) else {}
    # envelope do dispatcher: {"status", "data": {...}}; chunks antigos trazem o payload na raiz
    inner = rd.get("data") if isinstance(rd.get("data"), dict) else {}
    itens = rd.get("agendamentos") or inner.get("agendamentos") or []
    janela = rd.get("janela") if isinstance(rd.get("janela"), dict) else (inner.get("janela") or {})
    contagem = rd.get("contagem") if isinstance(rd.get("contagem"), dict) else (inner.get("contagem") or {})
    indicadores = rd.get("indicadores") if isinstance(rd.get("indicadores"), dict) \
        else (inner.get("indicadores") or {})

    def _parse_dt(v):
        if isinstance(v, str) and v:
            for fmt in ("%Y-%m-%d %H:%M:%S", "%d/%m/%Y %H:%M", "%Y-%m-%d"):
                try:
                    return _dt.strptime(v[:19], fmt)
                except ValueError:
                    continue
        return None

    def _chave_de(it):
        return "|".join(str(it.get(k) or "") for k in ("nome_paciente", "data", "sala", "nome_profissional"))

    def _status_hub(it):
        """(Status do HUB, evolucao_registrada) a partir do status da grade do portal.

        No Evoluir, quando o agendamento recebe registro de evolução o status vai
        de Confirmado para Concluído. Para o HUB os dois são 'Confirmado' — o que
        muda é o flag de já evoluído (0141)."""
        st = normalizar_texto(it.get("status")).lower()
        if "falta" in st:
            return "Falta", False
        if "conclu" in st:  # concluida / concluido / Concluído
            return "Confirmado", True
        if st in ("realizada", "realizado") or st.startswith("confirmad") or it.get("confirmed_at"):
            return "Confirmado", False
        return "A Confirmar", False  # nova / pré-confirmada

    ini, fim = _parse_dt(janela.get("data_inicio")), _parse_dt(janela.get("data_fim"))
    grade_na_janela = contagem.get("grade_na_janela")
    # grade lida inteira: só ela autoriza a exclusão por ausência. Grade vazia com
    # linha em aberto no relatório é grade quebrada, não agenda vazia → não exclui.
    grade_completa = isinstance(grade_na_janela, int) and (grade_na_janela > 0 or not contagem.get("relatorio"))

    if not itens and not grade_completa:
        db.add(Log(
            job_id=job.id, user_id=job.user_id, level="WARN",
            message="[Evoluir OP9] resultado sem 'agendamentos' — nada importado."
        ))
        return

    # linhas do portal já gravadas na janela: dão a chave canônica (texto já gravado)
    # e, quando a grade foi lida inteira, dizem o que sumiu do portal
    existentes = []
    if ini and fim and grade_completa:
        existentes = db.query(Agendamento.id, Agendamento.id_externo, Agendamento.Status).filter(
            Agendamento.user_id == job.user_id,
            Agendamento.id_integrador == 100,
            Agendamento.id_externo.isnot(None),
            Agendamento.data >= ini.date(),
            Agendamento.data <= fim.date(),
        ).order_by(Agendamento.id).all()
    por_chave_norm, status_por_chave_norm = {}, {}
    for _id, ext, st in existentes:
        k = normalizar_texto(ext)
        if k and (k not in por_chave_norm
                  or (status_por_chave_norm[k] == "Excluído" and st != "Excluído")):
            por_chave_norm[k] = ext
            status_por_chave_norm[k] = st

    # dedupe por identidade: id do item OU composto nome|data|sala|profissional
    vistos, unicos = set(), []
    for it in itens:
        if not isinstance(it, dict):
            continue
        uid = str(it.get("id") or "").strip() or _chave_de(it)
        if not uid.strip("|"):
            continue
        st_portal = normalizar_texto(it.get("status")).lower()
        if "cancel" in st_portal or "substitu" in st_portal or "reposic" in st_portal:
            continue  # morto no portal: só pela lista `excluidos` (marca Excluído o que já existe)
        uid = por_chave_norm.get(normalizar_texto(uid), uid)  # mesma linha com outro texto: mesma chave
        if uid in vistos:
            continue
        vistos.add(uid)
        it["id"] = uid  # identidade única usada como id_externo no upsert
        unicos.append(it)

    pacientes_por_nome = None  # cache lazy: nome normalizado -> carteirinha (fallback v3 sem IDs)
    nomes_convenios = {}        # cache lazy: id_convenio -> nome
    convenio_pendentes = 0      # itens sem convênio resolvido no de-para → fila p/ ajuste manual (E-04)
    linhas_por_uid = {}         # garante: o mesmo INSERT nunca carrega chave de conflito duplicada
    for it in unicos:
        uid = str(it.get("id") or "").strip()  # identidade definida no dedupe acima
        status_hub, evolucao = _status_hub(it)
        data_val = _parse_dt(it.get("data"))
        # convenio: UUID do detalhe OU nome do plano (relatório v3) — binding por nome
        plano_id = it.get("plano_saude_id")
        plano_nome = it.get("nome_plano_saude")
        binding_conv = mapeamento_service.resolver(
            db, job.user_id, 100, "convenio",
            plano_id or (f"nome:{normalizar_texto(plano_nome)}" if plano_nome else None),
            nome_externo=plano_nome)
        # paciente: UUID do detalhe OU cascade por nome (padrão dos ops Evoluir)
        pac_id = it.get("paciente_id")
        binding_pac = None
        cart = None
        if pac_id:
            binding_pac = mapeamento_service.resolver(
                db, job.user_id, 100, "paciente", pac_id,
                nome_externo=it.get("nome_paciente"))
            if binding_pac:
                cart = db.query(Carteirinha).filter(
                    Carteirinha.id == int(binding_pac.id_canonico)).first()
        nome_pac = it.get("nome_paciente")
        if cart is None and pac_id:
            # fallback pelo UUID do portal (Carteirinha.id_paciente — diretriz PO 29/12):
            # nomes divergentes ("…MOREIRA" vs "ANA BEATRIZ MENDES") e números de
            # carteirinha com traço ("6671760-09") não casam pelo nome — o id_paciente é exato
            cart = db.query(Carteirinha).filter(
                Carteirinha.user_id == job.user_id,
                Carteirinha.id_paciente == str(pac_id).strip()).first()
        if cart is None and nome_pac:
            if pacientes_por_nome is None:
                pacientes_por_nome = {}
                for c in db.query(Carteirinha).filter(Carteirinha.user_id == job.user_id).all():
                    if c.paciente:
                        pacientes_por_nome.setdefault(normalizar_texto(c.paciente), c)
            cart = pacientes_por_nome.get(normalizar_texto(nome_pac))
        id_conv = int(binding_conv.id_canonico) if binding_conv else None
        nome_conv = it.get("nome_plano_saude")
        if id_conv is None:
            # Diretriz do PO (28/12): convênio ausente no de-para = SEMPRE pendente para
            # ajuste manual na Gestão de Mapeamentos. Nada de inferir pelas carteirinhas
            # do paciente — a inferência carimbava IPASGO (conv 6) em pacientes de
            # outros planos e apagava o nome do plano do portal.
            convenio_pendentes += 1
        # profissional: UUID OU nome (resolver já casa por conselho/cpf/nome)
        prof_id = it.get("profissional_id")
        nome_prof = it.get("nome_profissional")
        binding_prof = mapeamento_service.resolver(
            db, job.user_id, 100, "profissional",
            prof_id or (f"nome:{normalizar_texto(nome_prof)}" if nome_prof else None),
            nome_externo=nome_prof)
        linhas_por_uid[uid] = {
            "id_externo": uid,
            "id_integrador": 100,
            "user_id": job.user_id,
            "id_paciente": str(it.get("paciente_id") or ""),
            "id_carteirinha": int(binding_pac.id_canonico) if binding_pac else (cart.id if cart else None),
            "carteirinha": cart.carteirinha if cart else "",
            "Nome_Paciente": it.get("nome_paciente"),
            "id_convenio": id_conv,
            "nome_convenio": nome_conv,
            "data": data_val.date() if data_val else None,
            "hora_inicio": data_val.time() if data_val else None,
            "sala": it.get("sala"),
            "Id_profissional": str(it.get("profissional_id") or ""),
            "Nome_profissional": it.get("nome_profissional"),
            "Tipo_atendimento": it.get("especialidade"),
            "numero_guia": None,  # a guia do portal entra no passo seguinte, junto com o débito do saldo
            "Status": status_hub,
            "evolucao_registrada": evolucao,
        }

    # 1 linha por chave: a mesma chave completa repetida na grade é o MESMO agendamento
    linhas = list(linhas_por_uid.values())

    if linhas:
        stmt = pg_insert(Agendamento).values(linhas)
        update_set = {
            "id_carteirinha": stmt.excluded.id_carteirinha,
            "carteirinha": stmt.excluded.carteirinha,
            "Nome_Paciente": stmt.excluded.Nome_Paciente,
            "id_convenio": stmt.excluded.id_convenio,
            "nome_convenio": stmt.excluded.nome_convenio,
            "data": stmt.excluded.data,
            "hora_inicio": stmt.excluded.hora_inicio,
            "sala": stmt.excluded.sala,
            "Id_profissional": stmt.excluded.Id_profissional,
            "Nome_profissional": stmt.excluded.Nome_profissional,
            # a grade não traz o tipo: fica o que o hub já tem (tipo editado)
            "Tipo_atendimento": func.coalesce(stmt.excluded.Tipo_atendimento, Agendamento.Tipo_atendimento),
            "Status": stmt.excluded.Status,
            "evolucao_registrada": stmt.excluded.evolucao_registrada,
            "data_update": func.now(),
        }
        stmt = stmt.on_conflict_do_update(
            index_elements=["user_id", "id_integrador", "id_externo"],
            set_=update_set,
        )
        db.execute(stmt)
        # chave INT do frontend (id_agendamento): portal-UUID recebe o surrogate
        db.execute(sa_text(
            "UPDATE public.agendamentos SET id_agendamento = id::int "
            "WHERE id_integrador = 100 AND id_agendamento IS NULL"))
        synced_counts["inserted"] += len(linhas)

    # ── guia do portal (V5.1): a chave `numero_guia` do item é autoritativa ──────────
    # número → vincula (saldo -1) | '' → desvincula a que o hub tinha (saldo +1) |
    # sem a chave → não mexe. Falta fica sem guia (regra do hub).
    alvo_guia, varios_proc = {}, 0
    for it in unicos:
        if it.get("guias_itens"):  # mais de um procedimento: uma guia por item
            varios_proc += 1
        if "numero_guia" in it:
            # Falta fica sem guia (regra do hub), mesmo que o portal liste uma
            alvo_guia[str(it.get("id") or "").strip()] = (
                "" if _status_hub(it)[0] == "Falta" else str(it.get("numero_guia") or "").strip())
    guia_qt = {"vinculadas": 0, "trocadas": 0, "removidas": 0, "mantidas": 0}
    if alvo_guia:
        uids = list(alvo_guia)
        for i in range(0, len(uids), 500):
            for ag in db.query(Agendamento).filter(
                    Agendamento.user_id == job.user_id,
                    Agendamento.id_integrador == 100,
                    Agendamento.id_externo.in_(uids[i:i + 500]),
            ).populate_existing().all():  # relê a linha: numero_guia pode ter mudado fora desta sessão
                novo = alvo_guia.get(ag.id_externo, "")
                atual = str(ag.numero_guia or "").strip()
                if novo == atual:
                    continue
                if atual:
                    _unlink_guia_if_eligible(db, ag)  # devolve o saldo (+1), como na Falta
                    if ag.numero_guia:  # lote enviado/fechado: a guia que o hub tem fica
                        guia_qt["mantidas"] += 1
                        continue
                if novo:
                    ag.numero_guia = novo
                    _descontar_saldo_guia(db, ag, novo)
                    guia_qt["trocadas" if atual else "vinculadas"] += 1
                else:
                    guia_qt["removidas"] += 1

    # substituída / reposição / cancelada no portal (a grade informa em `excluidos`):
    # a linha já gravada vira Excluído — mesma convenção do CLMF. Nunca cria linha
    # para agendamento morto, e o que está vivo no payload tem precedência.
    chaves_excl = set()
    for it in (rd.get("excluidos") or inner.get("excluidos") or []):
        if isinstance(it, dict):
            chave = _chave_de(it)
            if chave.strip("|"):
                chaves_excl.add(por_chave_norm.get(normalizar_texto(chave), chave))
    vivos_norm = {normalizar_texto(k) for k in linhas_por_uid}
    chaves_excl = {k for k in chaves_excl if normalizar_texto(k) not in vivos_norm}
    excluidos_qt = 0
    if chaves_excl:
        for ag in db.query(Agendamento).filter(
                Agendamento.user_id == job.user_id,
                Agendamento.id_integrador == 100,
                Agendamento.id_externo.in_(chaves_excl),
                Agendamento.Status != "Excluído",
        ).all():
            ag.Status = "Excluído"
            _unlink_guia_if_eligible(db, ag)
            excluidos_qt += 1

    # linha do portal dentro da janela que SUMIU da grade (remarcada para outro
    # horário, apagada, ou sobra de sincronia antiga) também é Excluído — só com a
    # grade lida inteira. Entram aqui as DUPLICATAS do mesmo atendimento gravadas
    # por sincronias antigas com outro texto (relatório "Dos Santos" × grade "dos
    # Santos"): a chave normalizada bate com a do payload, mas só a linha canônica
    # foi atualizada.
    orfaos_qt = duplicatas_qt = 0
    if existentes:
        presentes = set(linhas_por_uid) | chaves_excl  # chaves exatas que este payload cobre
        presentes_norm = {normalizar_texto(k) for k in presentes}
        ids_alvo = []
        for i, ext, st in existentes:
            if ext in presentes or st in _STATUS_PROTEGIDOS_ORFAO:
                continue
            ids_alvo.append(i)
            if normalizar_texto(ext) in presentes_norm:
                duplicatas_qt += 1
            else:
                orfaos_qt += 1
        if ids_alvo:
            for ag in db.query(Agendamento).filter(Agendamento.id.in_(ids_alvo)).all():
                ag.Status = "Excluído"
                _unlink_guia_if_eligible(db, ag)

    a_confirmar_qt = sum(1 for l in linhas if l["Status"] == "A Confirmar")
    confirmado_qt = sum(1 for l in linhas if l["Status"] == "Confirmado" and not l["evolucao_registrada"])
    evolucao_qt = sum(1 for l in linhas if l["evolucao_registrada"])
    falta_qt = sum(1 for l in linhas if l["Status"] == "Falta")
    msg = (f"[Evoluir OP9] {len(linhas)} agendamentos sincronizados "
           f"(janela {janela.get('data_inicio')}..{janela.get('data_fim')}) — "
           f"a confirmar {a_confirmar_qt} | confirmados {confirmado_qt} | já evoluídos {evolucao_qt} | "
           f"faltas {falta_qt}")
    if alvo_guia:
        com_guia = sum(1 for g in alvo_guia.values() if g)
        msg += (f" | guias do portal: {com_guia} atendimentos com guia — vinculadas {guia_qt['vinculadas']}, "
                f"trocadas {guia_qt['trocadas']}, removidas {guia_qt['removidas']}, "
                f"mantidas {guia_qt['mantidas']} (lote enviado/fechado)")
    if varios_proc:
        msg += (f" | {varios_proc} com mais de um procedimento no portal (uma guia por item: em numero_guia "
                f"só a 1ª; itens no payload do job)")
    if any(g for g in alvo_guia.values()):
        numeros = sorted({g for g in alvo_guia.values() if g})
        cadastradas = set()
        for i in range(0, len(numeros), 500):
            cadastradas.update(r[0] for r in db.query(BaseGuia.guia).filter(
                BaseGuia.guia.in_(numeros[i:i + 500]), BaseGuia.user_id == job.user_id).distinct().all())
        if len(numeros) > len(cadastradas):
            msg += f" | {len(numeros) - len(cadastradas)} de {len(numeros)} guias não cadastradas na base do hub"
    if contagem and not grade_completa:
        msg += " | grade indisponível: só o que estava em aberto no relatório, nada excluído a mais"
    if contagem.get("nao_interpretados"):
        msg += f" | {contagem['nao_interpretados']} não interpretados"
    if convenio_pendentes:
        msg += (f" | {convenio_pendentes} sem convênio no de-para (pendente p/ ajuste manual "
                "na Gestão de Mapeamentos)")
    if excluidos_qt:
        msg += f" | {excluidos_qt} marcados Excluído (substituídas/reposições/canceladas no portal)"
    if orfaos_qt:
        msg += f" | {orfaos_qt} ausentes da grade na janela → Excluído"
    if duplicatas_qt:
        msg += f" | {duplicatas_qt} duplicatas do mesmo atendimento (texto diferente) → Excluído"

    # conferência: o que o hub tem na janela × a legenda do portal (indicadores da Agenda)
    nivel = "INFO"
    if ini and fim:
        db.flush()  # sessão sem autoflush: as exclusões acima precisam entrar na contagem
        hub_ac, hub_cf, hub_ev, hub_fa, hub_ex = db.query(
            func.count(case((Agendamento.Status == "A Confirmar", 1))),
            func.count(case(((Agendamento.Status == "Confirmado")
                             & (Agendamento.evolucao_registrada.is_(False)), 1))),
            func.count(case(((Agendamento.Status == "Confirmado")
                             & (Agendamento.evolucao_registrada.is_(True)), 1))),
            func.count(case((Agendamento.Status == "Falta", 1))),
            func.count(case((Agendamento.Status == "Excluído", 1))),
        ).filter(
            Agendamento.user_id == job.user_id,
            Agendamento.id_integrador == 100,
            Agendamento.id_externo.isnot(None),
            Agendamento.data >= ini.date(),
            Agendamento.data <= fim.date(),
        ).one()
        msg += (f" | hub na janela: a confirmar {hub_ac}, confirmado {hub_cf}, evoluído {hub_ev}, "
                f"falta {hub_fa}, excluído {hub_ex}")
        if indicadores:
            pares = [
                ("a confirmar", (indicadores.get("qtdeagendados") or 0) + (indicadores.get("qtdepreconfirmados") or 0), hub_ac),
                ("confirmado", indicadores.get("qtdeconfirmados") or 0, hub_cf),
                ("evoluído", indicadores.get("qtdeevolucoes") or 0, hub_ev),
                ("falta", indicadores.get("qtdefaltas") or 0, hub_fa),
            ]
            divergem = [f"{n} portal {int(p)} × hub {h}" for n, p, h in pares if int(p) != h]
            msg += " × legenda do portal: " + ", ".join(f"{n} {int(p)}" for n, p, h in pares)
            if divergem:
                nivel = "WARN"
                msg += " → DIVERGEM: " + "; ".join(divergem)
            else:
                msg += " → batem"
    db.add(Log(
        job_id=job.id, user_id=job.user_id, level=nivel,
        message=msg + "."
    ))


def _sync_evoluir_catalogo(db: Session, job, synced_counts: dict):
    """OP importar_catalogo do Evoluir (de-para, estágio 1+2 do D5): registra
    areas/profissionais/pacientes na fila de mapeamento e tenta auto-match."""
    from services import mapeamento_service

    rd = job.result_data if isinstance(job.result_data, dict) else {}
    itens = rd.get("catalogo") or (rd.get("data") or {}).get("catalogo") or []
    if not itens:
        db.add(Log(
            job_id=job.id, user_id=job.user_id, level="WARN",
            message="[Evoluir OP catálogo] resultado sem 'catalogo' — nada importado."
        ))
        return
    contagem = mapeamento_service.importar_itens_catalogo(db, job.user_id, 100, itens)
    db.add(Log(
        job_id=job.id, user_id=job.user_id, level="INFO",
        message=(f"[Evoluir OP catálogo] {contagem['total']} itens: "
                 f"{contagem['auto']} auto / {contagem['exato']} exato / "
                 f"{contagem['pendentes']} pendentes / {contagem['conflitos']} conflitos / "
                 f"{contagem['existentes']} já ativos / {contagem['ignorados']} ignorados.")
    ))
    synced_counts["catalogo"] = contagem


# status da grade do portal → Status no HUB (mesma semântica da OP9; E-22)
_EVOLUIR_PORTAL_PARA_HUB = {
    "nova": "A Confirmar",
    "preconfirmada": "A Confirmar",
    "confirmada": "Confirmado",
    "concluida": "Confirmado",   # com evolucao_registrada — escrita nunca produz 'concluida'
    "falta": "Falta",
}


def _sync_evoluir_escrita_agenda(db: Session, job, synced_counts: dict) -> None:
    """E-22 — resultado das OPs de ESCRITA da agenda (OP10/OP11/OP12).

    result_data: {"status": "ok|ok_parcial|erro", "confirmar": bool,
                  "resultados": [{"id" (PK hub), "ok", "status_antes", "status_depois",
                                  "ja_estava"?, "portal_id"?, "payload"?, "erro"?}, …],
                  "contagem": {...}} — o dispatcher pode embrulhar em {"status", "data"}.

    Regras: só itens `ok` EFETIVOS (com `status_depois` — `simulacao` não tem nada a
    aplicar); filtro por Agendamento.id + tenant + integrador 100 (nunca por
    id_agendamento); Falta desvincula guia elegível (devolve saldo) e zera
    evolucao_registrada; falha de consumo → _quarantine_job (padrão da casa)."""
    from models import Agendamento  # import local: padrão do arquivo

    rd = job.result_data if isinstance(job.result_data, dict) else {}
    dados = rd.get("data") if isinstance(rd.get("data"), dict) else rd
    resultados = dados.get("resultados") or []
    if not resultados:
        db.add(Log(
            job_id=job.id, user_id=job.user_id, level="WARN",
            message="[Evoluir OP escrita] resultado sem 'resultados' — nada a aplicar."
        ))
        return

    aplicados, ignorados = [], 0
    for r in resultados:
        if not isinstance(r, dict) or not r.get("ok"):
            continue
        status_depois = str(r.get("status_depois") or "").lower()
        if not status_depois:
            continue  # simulacao (D-E3): resolveu UUID e não escreveu — nada a aplicar
        novo_status = _EVOLUIR_PORTAL_PARA_HUB.get(status_depois)
        if not novo_status:
            ignorados += 1
            continue
        ag = db.query(Agendamento).filter(
            Agendamento.id == r.get("id"),
            Agendamento.user_id == job.user_id,
            Agendamento.id_integrador == 100,
        ).first()
        if not ag:
            ignorados += 1
            continue
        ag.Status = novo_status
        ag.execucao_status = "concluido"
        if novo_status == "Falta":
            ag.evolucao_registrada = False
            _unlink_guia_if_eligible(db, ag)  # falta desvincula guia e devolve saldo
        aplicados.append(f"{ag.id}→{novo_status}")

    db.commit()
    _trigger_next_workflow_node(db, job)
    db.add(Log(
        job_id=job.id, user_id=job.user_id, level="INFO",
        message=(f"[Evoluir OP escrita] {job.rotina}: {len(aplicados)} aplicado(s) "
                 f"({', '.join(aplicados[:10])}{'…' if len(aplicados) > 10 else ''}), "
                 f"{ignorados} ignorado(s), "
                 f"{sum(1 for r in resultados if isinstance(r, dict) and not r.get('ok'))} erro(s) do worker.")
    ))
    synced_counts["escrita_agenda"] = {"aplicados": len(aplicados), "ignorados": ignorados,
                                       "total": len(resultados)}


def _consume_evoluir(db: Session, job, synced_counts: dict) -> None:
    """Handler de consumo de resultados do integrador Evoluir.

    Extraído do loop de sync_completed_worker_jobs (paridade 1:1); chamado por
    services.integrador_strategy.evoluir.EvoluirStrategy.consumir_resultado."""
    rotina = str(job.rotina).lower()

    if "op_catalogo" in rotina or "importar_catalogo" in rotina:
        _sync_evoluir_catalogo(db, job, synced_counts)
        return

    if "op9" in rotina or "sincronizar_agendamentos" in rotina:
        _sync_evoluir_op9(db, job, synced_counts)
        return

    if ("op11" in rotina or "registrar_falta" in rotina
            or "op12" in rotina or "remover_falta" in rotina
            or "op10" in rotina or "confirmar_agendamento" in rotina):
        # E-22: escrita na agenda (OP10/OP11/OP12 — E-32/E-42 usam o mesmo consumer)
        _sync_evoluir_escrita_agenda(db, job, synced_counts)
        return

    results_list = _extract_results_list(job.result_data)

    if results_list:
        if "op1" in rotina or rotina == "1":
            import unicodedata
            from models import Carteirinha, Job as JobModel, Convenio

            def normalize_name(name):
                if not name:
                    return ""
                name = name.upper().strip()
                name = "".join(c for c in unicodedata.normalize('NFD', name) if unicodedata.category(c) != 'Mn')
                return " ".join(name.split())

            # Cache local por execução para evitar queries repetidas
            _conv_cache = {}

            def _resolve_convenio_id(nome_plano_raw):
                """Busca convênio por nome EXATO na tabela convenios.
                Se não encontrado, insere novo usando próximo ID da sequência.
                Retorna id_convenio."""
                if not nome_plano_raw:
                    return 6  # fallback IPASGO
                nome_plano = nome_plano_raw.strip()
                if nome_plano in _conv_cache:
                    return _conv_cache[nome_plano]
                conv = db.query(Convenio).filter(
                    Convenio.nome == nome_plano
                ).first()
                if conv:
                    _conv_cache[nome_plano] = conv.id_convenio
                    return conv.id_convenio
                # Não encontrado — inserir novo convênio com próximo ID da sequência
                from sqlalchemy import text as sa_text
                next_id = db.execute(sa_text("SELECT nextval('convenios_id_convenio_seq')")).scalar()
                novo_conv = Convenio(
                    id_convenio=next_id,
                    nome=nome_plano,
                    ativo=True
                )
                db.add(novo_conv)
                db.flush()
                _conv_cache[nome_plano] = next_id
                return next_id

            for p in results_list:
                id_pac = str(p.get("id_paciente", "")).strip()
                raw_nome = p.get("paciente", "")
                nome_plano = p.get("plano", "").strip()
                if not id_pac or not raw_nome:
                    continue

                nome_norm = normalize_name(raw_nome)
                id_conv_item = _resolve_convenio_id(nome_plano)

                # 1. Buscar por id_paciente primeiro (escopado ao user_id)
                existing = db.query(Carteirinha).filter(
                    Carteirinha.id_paciente == id_pac,
                    Carteirinha.user_id == job.user_id
                ).first()

                # 2. Fallback: buscar por paciente + convênio + user_id
                if not existing:
                    existing = db.query(Carteirinha).filter(
                        Carteirinha.paciente == nome_norm,
                        Carteirinha.id_convenio == id_conv_item,
                        Carteirinha.user_id == job.user_id
                    ).first()

                # 3. Fallback amplo: buscar por paciente + user_id (qualquer convênio)
                if not existing:
                    existing = db.query(Carteirinha).filter(
                        Carteirinha.paciente == nome_norm,
                        Carteirinha.user_id == job.user_id
                    ).first()

                is_new = False
                if not existing:
                    existing = Carteirinha(
                        carteirinha=None,  # Será preenchido pelo op2 com o número real do cartão de convênio
                        paciente=nome_norm,
                        id_paciente=id_pac,
                        id_convenio=id_conv_item,
                        user_id=job.user_id,
                        status="ativo"
                    )
                    db.add(existing)
                    db.flush()
                    is_new = True
                else:
                    # Atualizar nome, id_paciente e convênio se necessário
                    if existing.paciente != nome_norm:
                        existing.paciente = nome_norm
                    if not existing.id_paciente or existing.id_paciente != id_pac:
                        existing.id_paciente = id_pac
                    if nome_plano and (not existing.id_convenio or existing.id_convenio == 100):
                        existing.id_convenio = id_conv_item

                # Evitar enfileirar OP2 e OP3 duplicados se já houver job pendente
                has_pending_op2 = db.query(JobModel.id).filter(
                    JobModel.id_convenio == 100,
                    JobModel.rotina.in_(["op2", "op2_obterDetalhes", "2"]),
                    JobModel.params.ilike(f'%"{id_pac}"%'),
                    JobModel.status.in_(["pending", "processing"])
                ).first()

                if not has_pending_op2:
                    op2_params = json.dumps({
                        "id_paciente": id_pac,
                        "id_convenio_pac": id_conv_item,
                        "nome_plano": nome_plano
                    })
                    op2_job = JobModel(
                        status="pending",
                        id_convenio=100,
                        user_id=job.user_id,
                        rotina="op2_obterDetalhes",
                        params=op2_params,
                        priority=0
                    )
                    db.add(op2_job)

                has_pending_op3 = db.query(JobModel.id).filter(
                    JobModel.id_convenio == 100,
                    JobModel.rotina.in_(["op3", "op3_ListarPTS", "3"]),
                    JobModel.params.ilike(f'%"{id_pac}"%'),
                    JobModel.status.in_(["pending", "processing"])
                ).first()

                if not has_pending_op3:
                    op3_params = json.dumps({"id_paciente": id_pac, "nome_paciente": nome_norm})
                    op3_job = JobModel(
                        status="pending",
                        id_convenio=100,
                        user_id=job.user_id,
                        rotina="op3_ListarPTS",
                        params=op3_params,
                        priority=0
                    )
                    db.add(op3_job)

        elif "op2" in rotina or rotina == "2":
            from models import Carteirinha, BaseGuia, Job as JobModel
            # Recuperar id_convenio_pac dos params do job (injetado pelo op1)
            try:
                job_params_raw = json.loads(job.params) if isinstance(job.params, str) else (job.params or {})
            except Exception:
                job_params_raw = {}
            id_conv_from_job = job_params_raw.get("id_convenio_pac")

            for item in results_list:
                id_pac = str(item.get("id_paciente", "")).strip()
                raw_cart_num = item.get("carteirinha")
                cart_num = str(raw_cart_num).strip() if raw_cart_num is not None else ""
                # Ignorar se cart_num for dict cru em formato texto, None ou placeholder
                if cart_num.startswith('{') or cart_num.startswith('EVOLUIR_') or cart_num.lower() == 'none':
                    cart_num = ""

                cid_val = str(item.get("cid") or item.get("patologia") or "").strip()
                if not cid_val or cid_val.lower() == 'none':
                    cid_val = None

                if not id_pac:
                    continue

                cart = db.query(Carteirinha).filter(
                    Carteirinha.id_paciente == id_pac,
                    Carteirinha.user_id == job.user_id
                ).first()

                if cart:
                    # Atualizar id_convenio se o op1 passou via job params
                    if id_conv_from_job and cart.id_convenio != int(id_conv_from_job):
                        cart.id_convenio = int(id_conv_from_job)

                    if cart_num:
                        cart.codigo_beneficiario = cart_num

                        # Verificar se já existe outra carteirinha com esse cart_num para este mesmo user_id
                        other_cart = db.query(Carteirinha).filter(
                            Carteirinha.carteirinha == cart_num,
                            Carteirinha.user_id == job.user_id,
                            Carteirinha.id != cart.id
                        ).first()

                        if other_cart:
                            # Consolidar: mesclar id_paciente/cid no registro já existente com carteirinha real
                            if not other_cart.id_paciente:
                                other_cart.id_paciente = id_pac
                            if id_conv_from_job and not other_cart.id_convenio:
                                other_cart.id_convenio = int(id_conv_from_job)
                            if cid_val and not other_cart.cid:
                                other_cart.cid = cid_val
                            other_cart.codigo_beneficiario = cart_num

                            db.query(JobModel).filter(JobModel.carteirinha_id == cart.id).update({JobModel.carteirinha_id: other_cart.id}, synchronize_session=False)
                            db.query(BaseGuia).filter(BaseGuia.carteirinha_id == cart.id).update({BaseGuia.carteirinha_id: other_cart.id}, synchronize_session=False)

                            db.delete(cart)
                            cart = None
                        else:
                            cart.carteirinha = cart_num

                    if cid_val and cart is not None:
                        cart.cid = cid_val

        elif "op3" in rotina or rotina == "3":
            from models import RelatorioClinico

            # Resolve patient ID fallback from job params
            job_id_paciente = None
            try:
                p_params = json.loads(job.params) if isinstance(job.params, str) else (job.params or {})
                job_id_paciente = p_params.get("id_paciente")
            except Exception:
                pass
            if not job_id_paciente and job.carteirinha_id:
                from models import Carteirinha
                cart = db.query(Carteirinha).filter(Carteirinha.id == job.carteirinha_id).first()
                if cart:
                    job_id_paciente = cart.id_paciente

            for r in results_list:
                id_rel = str(r.get("id_relatorio", "")).strip()
                if not id_rel:
                    continue

                id_pac_val = r.get("id_paciente") or job_id_paciente
                t_rel = r.get("tipo_relatorio", "PTS")

                existing_rel = db.query(RelatorioClinico).filter(
                    RelatorioClinico.id_paciente == id_pac_val,
                    RelatorioClinico.id_relatorio == id_rel,
                    RelatorioClinico.tipo_relatorio == t_rel,
                    RelatorioClinico.user_id == job.user_id
                ).first()

                data_rel = None
                if r.get("data"):
                    try:
                        data_rel = datetime.strptime(str(r["data"]).strip()[:10], "%Y-%m-%d").date()
                    except Exception:
                        pass

                if not existing_rel:
                    new_rel = RelatorioClinico(
                        user_id=job.user_id,
                        id_paciente=id_pac_val,
                        nome_paciente=r.get("nome_paciente"),
                        tipo_relatorio=t_rel,
                        id_relatorio=id_rel,
                        url_arquivo=r.get("url_arquivo"),
                        carga=str(r.get("carga")) if r.get("carga") is not None else None,
                        tipo_carga_horaria=r.get("tipo_carga_horaria"),
                        id_area=r.get("id_area"),
                        data=data_rel,
                        nome_profissional=r.get("nome_profissional")
                    )
                    db.add(new_rel)
                else:
                    existing_rel.nome_paciente = r.get("nome_paciente")
                    existing_rel.url_arquivo = r.get("url_arquivo")
                    existing_rel.carga = str(r.get("carga")) if r.get("carga") is not None else None
                    existing_rel.tipo_carga_horaria = r.get("tipo_carga_horaria")
                    existing_rel.id_area = r.get("id_area")
                    existing_rel.nome_profissional = r.get("nome_profissional")
                    if data_rel:
                        existing_rel.data = data_rel

        elif "op5" in rotina or rotina == "5":
            from models import CorpoClinico
            # Fase 2 (D9): tenant do job — fim do hardcode user_id=14 (quebrava o
            # isolamento multi-tenant assim que um 2º tenant Evoluir existisse).
            tenant_id = job.user_id
            for p in results_list:
                id_prof = str(p.get("id_profissional", "")).strip()
                nome_prof = p.get("nome_profissional")
                cpf_val = p.get("cpf")
                registro_val = p.get("registro")
                specs = p.get("especialidades") or []

                if not id_prof or not nome_prof:
                    continue

                if not specs:
                    specs = ['']

                for spec in specs:
                    spec_clean = str(spec).strip()
                    spec_lower = spec_clean.lower()

                    conselho_val = None
                    if "fisioterapia" in spec_lower or "terapia ocupacional" in spec_lower or "terapeuta ocupacional" in spec_lower:
                        conselho_val = "CREFITO"
                    elif "fonoaudiologia" in spec_lower:
                        conselho_val = "CREFONO"
                    elif "psicologia" in spec_lower:
                        conselho_val = "CRP"
                    elif "psicopedagogia" in spec_lower:
                        has_crp = db.query(CorpoClinico).filter(
                            CorpoClinico.user_id == tenant_id,
                            CorpoClinico.id_profissional == id_prof,
                            CorpoClinico.conselho == "CRP"
                        ).first() is not None
                        conselho_val = "CRP" if has_crp else "ABPP"
                    elif "psicomotricista" in spec_lower or "psicomotricidade" in spec_lower:
                        has_crefito = db.query(CorpoClinico).filter(
                            CorpoClinico.user_id == tenant_id,
                            CorpoClinico.id_profissional == id_prof,
                            CorpoClinico.conselho == "CREFITO"
                        ).first() is not None
                        conselho_val = "CREFITO" if has_crefito else "CREF"
                    elif "musicoterapia" in spec_lower:
                        conselho_val = "AGMT"

                    cbo_val = None
                    if "fisioterapia" in spec_lower:
                        cbo_val = "223605"
                    elif "terapia ocupacional" in spec_lower or "terapeuta ocupacional" in spec_lower:
                        cbo_val = "223905"
                    elif "fonoaudiologia" in spec_lower:
                        cbo_val = "223810"
                    elif "psicologia" in spec_lower:
                        cbo_val = "251510"
                    elif "psicopedagogia" in spec_lower:
                        cbo_val = "239425"
                    elif "psicomotricista" in spec_lower or "psicomotricidade" in spec_lower:
                        cbo_val = "223910"
                    elif "musicoterapia" in spec_lower:
                        cbo_val = "223915"

                    existing_prof = db.query(CorpoClinico).filter(
                        CorpoClinico.user_id == tenant_id,
                        CorpoClinico.id_profissional == id_prof,
                        CorpoClinico.area == spec_clean
                    ).first()

                    if existing_prof:
                        existing_prof.nome = nome_prof
                        if cpf_val:
                            existing_prof.cpf = cpf_val
                        if registro_val:
                            existing_prof.registro = registro_val
                        if conselho_val:
                            existing_prof.conselho = conselho_val
                        if cbo_val:
                            existing_prof.CBO = cbo_val
                        existing_prof.status = "ativo"
                        existing_prof.tipo_profissional = "profissional"
                        existing_prof.user_id = tenant_id
                        synced_counts["updated"] += 1
                    else:
                        if not conselho_val or not cbo_val:
                            any_prof_record = db.query(CorpoClinico).filter(
                                CorpoClinico.user_id == tenant_id,
                                CorpoClinico.id_profissional == id_prof
                            ).first()
                            if any_prof_record:
                                if not conselho_val:
                                    conselho_val = any_prof_record.conselho
                                if not cbo_val:
                                    cbo_val = any_prof_record.CBO

                        new_prof = CorpoClinico(
                            id_profissional=id_prof,
                            nome=nome_prof,
                            cpf=cpf_val,
                            area=spec_clean,
                            conselho=conselho_val,
                            registro=registro_val,
                            UF=None,  # UF não vem do portal — tenant preenche (fim do "GO" hardcoded)
                            CBO=cbo_val,
                            status="ativo",
                            tipo_profissional="profissional",
                            user_id=tenant_id
                        )
                        db.add(new_prof)
                        synced_counts["inserted"] += 1
        elif "op8" in rotina or "importrelatoriosmedicos" in rotina:
            # OP8: relatórios médicos do portal Evoluir -> public.relatorios_medicos
            # (listados no modal /docs/relatorios-medicos e enviáveis ao Gemini).
            import unicodedata as _ud
            from models import RelatorioMedico, Carteirinha as _Cart

            def _norm_rm_nome(nome):
                if not nome:
                    return ""
                nome = "".join(c for c in _ud.normalize("NFD", str(nome).upper())
                               if _ud.category(c) != "Mn")
                return " ".join(nome.split())

            # Em modo "todos" a linha do portal não traz id_paciente: resolve pelo
            # nome normalizado contra as carteirinhas do tenant (id_paciente Evoluir).
            _pac_by_nome = None

            def _resolver_id_paciente(nome, fallback_id):
                if fallback_id:
                    return fallback_id
                nonlocal _pac_by_nome
                if _pac_by_nome is None:
                    _pac_by_nome = {}
                    for cart in db.query(_Cart).filter(
                        _Cart.id_paciente.isnot(None),
                        _Cart.user_id == job.user_id
                    ).all():
                        _pac_by_nome.setdefault(_norm_rm_nome(cart.paciente), cart.id_paciente)
                return _pac_by_nome.get(_norm_rm_nome(nome))

            def _parse_rm_date(val):
                if not val:
                    return None
                try:
                    return datetime.strptime(str(val).strip()[:10], "%Y-%m-%d").date()
                except Exception:
                    return None

            for r in results_list:
                id_rel = str(r.get("id_relatorio", "")).strip()
                if not id_rel:
                    continue

                id_pac_val = _resolver_id_paciente(r.get("nome_paciente"), r.get("id_paciente"))
                if not id_pac_val:
                    synced_counts.setdefault("rm_sem_paciente", 0)
                    synced_counts["rm_sem_paciente"] += 1
                    continue

                data_rel = _parse_rm_date(r.get("data"))
                data_val = _parse_rm_date(r.get("data_validade"))
                obs_val = f"Plano: {r['plano']}" if r.get("plano") else None

                existing_rm = db.query(RelatorioMedico).filter(
                    RelatorioMedico.user_id == job.user_id,
                    RelatorioMedico.id_paciente == id_pac_val,
                    RelatorioMedico.id_relatorio == id_rel
                ).first()

                if not existing_rm:
                    db.add(RelatorioMedico(
                        user_id=job.user_id,
                        id_paciente=id_pac_val,
                        nome_paciente=r.get("nome_paciente"),
                        id_relatorio=id_rel,
                        url_arquivo=r.get("url_arquivo"),
                        data_relatorio=data_rel,
                        data_validade=data_val,
                        nome_medico=r.get("nome_medico"),
                        observacoes=obs_val
                    ))
                    synced_counts["inserted"] += 1
                else:
                    existing_rm.nome_paciente = r.get("nome_paciente") or existing_rm.nome_paciente
                    existing_rm.url_arquivo = r.get("url_arquivo") or existing_rm.url_arquivo
                    existing_rm.nome_medico = r.get("nome_medico") or existing_rm.nome_medico
                    if data_rel:
                        existing_rm.data_relatorio = data_rel
                    if data_val:
                        existing_rm.data_validade = data_val
                    if obs_val and not existing_rm.observacoes:
                        existing_rm.observacoes = obs_val
                    synced_counts["updated"] += 1

        elif "op7" in rotina or "consultadocs" in rotina:
            # OP_consultaDocs gera arquivo Excel e insere excel_url no result_data do Job.
            pass

    job.result_consumed = True
    synced_counts["jobs_processed"] += 1
    db.commit()

    # Invalidar cache Redis e local do tenant para que as carteirinhas atualizadas fiquem visíveis imediatamente
    try:
        from cache import cache
        cache.invalidate_tenant(job.user_id)
    except Exception as _ce:
        pass
    return


def _consume_aba_clmf(db: Session, job, synced_counts: dict) -> None:
    """Handler de consumo de resultados do integrador ABA CLMF.

    Extraído do loop de sync_completed_worker_jobs (paridade 1:1); chamado por
    services.integrador_strategy.clmf.AbaClmfStrategy.consumir_resultado."""
    rotina = str(job.rotina).lower()
    results_list = _extract_results_list(job.result_data)

    if "op_catalogo" in rotina or "importar_catalogo" in rotina:
        _sync_aba_clmf_catalogo(db, job, synced_counts)
    elif "op1" in rotina or "importar_agendamentos" in rotina or rotina == "1":
        _sync_aba_clmf_op1(db, job, results_list, synced_counts)
    elif "op2" in rotina or "consultar_carteirinha" in rotina or rotina == "2":
        _sync_aba_clmf_op2(db, job, results_list, synced_counts)
    elif "op3" in rotina or "confirmar_agendamento" in rotina or rotina == "3":
        p_params = json.loads(job.params) if isinstance(job.params, str) else (job.params or {})
        ids = p_params.get("id_agendamento", [])
        if isinstance(ids, (int, str)): ids = [int(ids)]
        else: ids = [int(i) for i in ids]
        num_situacao = p_params.get("num_situacao", 1)
        new_status = "Confirmado" if num_situacao == 1 else "A Confirmar"
        if ids:
            from models import Agendamento, UserConvenio, Job as JobModel
            db.query(Agendamento).filter(Agendamento.id_agendamento.in_(ids)).update({
                Agendamento.Status: new_status,
                Agendamento.execucao_status: "concluido"
            }, synchronize_session=False)

            # Automated Workflow Pipeline Chain: If auto_executar is enabled for user+convenio, auto-enqueue execution
            if num_situacao == 1:
                uc = db.query(UserConvenio).filter(
                    UserConvenio.user_id == job.user_id,
                    UserConvenio.id_convenio == 101
                ).first()
                if uc and uc.auto_executar:
                    for ag_id in ids:
                        exec_job = JobModel(
                            status="pending",
                            id_convenio=101,
                            user_id=job.user_id,
                            rotina="op3_execucao",
                            params=json.dumps({"agendamento_id": ag_id}),
                            priority=0
                        )
                        db.add(exec_job)

    elif "op4" in rotina or "registrar_falta" in rotina or rotina == "4":
        p_params = json.loads(job.params) if isinstance(job.params, str) else (job.params or {})
        ids = p_params.get("id_agendamento", [])
        if isinstance(ids, (int, str)): ids = [int(ids)]
        else: ids = [int(i) for i in ids]
        if ids:
            from models import Agendamento
            falta_ags = db.query(Agendamento).filter(Agendamento.id_agendamento.in_(ids)).all()
            for ag in falta_ags:
                ag.Status = "Falta"
                ag.execucao_status = "concluido"
                _unlink_guia_if_eligible(db, ag)
    elif "op5" in rotina or "remover_falta" in rotina or rotina == "5":
        p_params = json.loads(job.params) if isinstance(job.params, str) else (job.params or {})
        ids = p_params.get("id_agendamento", [])
        if isinstance(ids, (int, str)): ids = [int(ids)]
        else: ids = [int(i) for i in ids]
        if ids:
            from models import Agendamento
            db.query(Agendamento).filter(Agendamento.id_agendamento.in_(ids)).update({
                Agendamento.Status: "A Confirmar",
                Agendamento.execucao_status: "concluido"
            }, synchronize_session=False)

    elif "op6" in rotina or "atualizar_rc" in rotina or rotina == "6":
        # OP6 ABA_CLMF (101): Atualizar Relatorio Clinico Mensal + baixar PDF.
        # Resultado vem em result_data como {status, op, paciente, id_paciente,
        # data_RC, pdf_caminho, pdf_nome}. O Hub apenas registra evento/log;
        # persistencia adicional (tabela de RCs) fica para versao futura.
        try:
            rd = job.result_data if isinstance(job.result_data, dict) else {}
            pdf_caminho = rd.get("pdf_caminho") or rd.get("pdf_path") or ""
            paciente = rd.get("paciente", "")
            if str(rd.get("status", "")).lower() == "success":
                db.add(Log(
                    job_id=job.id,
                    user_id=job.user_id,
                    level="INFO",
                    message=f"[ABA_clmf OP6] RC atualizado para paciente='{paciente}'. PDF: {pdf_caminho}"
                ))
            else:
                db.add(Log(
                    job_id=job.id,
                    user_id=job.user_id,
                    level="WARN",
                    message=f"[ABA_clmf OP6] Falha relatada pelo worker: {rd.get('message', '')} (code={rd.get('code', '')})"
                ))
        except Exception as log_e:
            # Log de falha de log nao deve impedir o consumo do job.
            try:
                db.add(Log(
                    job_id=job.id,
                    user_id=job.user_id,
                    level="ERROR",
                    message=f"[ABA_clmf OP6] Erro ao registrar log de conclusao: {log_e}"
                ))
            except Exception:
                pass

    _trigger_next_workflow_node(db, job)
    job.result_consumed = True
    synced_counts["jobs_processed"] += 1
    db.commit()
    return


def _quarantine_job(db: Session, job_id: int, motivo: str) -> None:
    """Registra em log de ERROR um job cujo processamento falhou (quarentena).

    Desde o claim atômico (_claim_job_for_sync), o job já chega marcado como
    consumido ANTES do processamento — o job com problema não prende o lote e
    não é reprocessado pelo loop (sem isso, a exceção rolava back as marcas de
    consumo de todos e o loop re-transportava o lote inteiro a cada ciclo,
    causa-raiz do consumo de egress de 2026-08). O result_data é preservado no
    banco para análise/reprocesso manual."""
    from models import Job, Log
    try:
        job = db.query(Job).filter(Job.id == job_id).first()
        if job:
            db.add(Log(
                job_id=job.id,
                user_id=job.user_id,
                carteirinha_id=job.carteirinha_id,
                level="ERROR",
                message=f"[SYNC] Consumo falhou; job colocado em quarentena: {motivo[:500]}"
            ))
            db.commit()
    except Exception as e:
        db.rollback()
        print(f"[SYNC] Falha ao quarentenar job {job_id}: {e}")


# Rotinas cujo resultado NÃO é importação de guias: impressão (OP12 IPASGO,
# OP5 demais convênios). O consumidor genérico tratava o payload de impressão
# como import e criava linhas fantasma em base_guias — sem terapia, prestador
# nem datas (caso guia 26260116 / job 19073).
ROTINAS_NAO_IMPORTAVEIS = {
    "5", "12", "op5_imprimir_guia", "op12_imprimir_guia",
    # OP23 (dados da fatura/NF do IPASGO): resultado é consulta financeira —
    # fica no result_data; importar aqui criaria linha fantasma em base_guias.
    "23", "op23_dados_nota_fatura",
}


def _rotina_nao_importavel(rotina) -> bool:
    r = str(rotina or "").lower().strip()
    if r in ("op5_faturamento", "op5_importar_faturamento"):
        return False
    return r in ROTINAS_NAO_IMPORTAVEIS or r.startswith(("op5_", "op12_"))


def _process_single_job(db: Session, job, synced_counts: dict) -> None:
    """Dispatch de consumo de um ÚNICO job (extraído 1:1 do antigo loop único)."""
    if not job.result_data:
        job.result_consumed = True
        return

    # Impressão de guia: o payload descreve a guia impressa, não é import —
    # consumir aqui criaria linhas duplicadas/fantasma em base_guias.
    if _rotina_nao_importavel(job.rotina):
        print(f"[SYNC] Job {job.id} rotina '{job.rotina}' (impressão): resultado ignorado na importação de guias.")
        job.result_consumed = True
        synced_counts["skipped"] += 1
        return

    # Se for rotina OP4 (Exames Finalizados) da Unimed Goiânia / Geral
    if str(job.rotina).lower() in ("4", "op4", "op4_finalizados", "finalizados", "exames_finalizados"):
        _sync_goiania_op4(db, job, synced_counts)
        job.result_consumed = True
        synced_counts["jobs_processed"] += 1
        return

    # Integradores tipo agendamento: consumo delegado à estratégia do integrador,
    # resolvido via convenios.id_integrador (espaço W) — sem hardcode de id_convenio.
    _id_integrador_w = _resolve_job_integrador(db, job)
    if _id_integrador_w:
        from services.integrador_strategy import get_strategy, NullStrategy
        _strategy = get_strategy(db, _id_integrador_w)
        if not isinstance(_strategy, NullStrategy):
            _strategy.consumir_resultado(job, synced_counts)
            return

    # Se for convênio IPASGO (ID 6)
    if job.id_convenio == 6:
        rotina = str(job.rotina).lower()
        res_data = job.result_data

        # Recurso de Glosa: consumo delegado ao serviço dedicado (OPs 10/16)
        if rotina in ["10", "op10", "op10_recurso_glosa"] and res_data:
            from services.recurso_glosa_service import upsert_itens_recurso_glosa
            upsert_itens_recurso_glosa(db, job, res_data, synced_counts)
            return

        if rotina in ["16", "op16", "op16_enviar_recurso_glosa"] and res_data:
            from services.recurso_glosa_service import marcar_itens_enviados
            marcar_itens_enviados(db, job, res_data, synced_counts)
            return

        # Conferência de Faturamento (novo modal): consumo delegado ao serviço dedicado
        if rotina in ["17", "op17", "op17_importar_conferencia"] and res_data:
            from services.faturamento_conferencia_service import upsert_itens_conferencia
            upsert_itens_conferencia(db, job, res_data, synced_counts)
            return

        if rotina in ["18", "op18", "op18_conferir_faturamento"] and res_data:
            from services.faturamento_conferencia_service import marcar_itens_conferidos
            marcar_itens_conferidos(db, job, res_data, synced_counts)
            return

        if rotina in ["19", "op19", "op19_anexar_arquivo_guia"]:
            from services.faturamento_conferencia_service import marcar_guia_com_anexo
            marcar_guia_com_anexo(db, job, res_data or {}, synced_counts)
            return

        if rotina in ["21", "op21", "op21_anexar_recurso_glosa"]:
            # OP21 anexa arquivo ao recurso de glosa no IPASGO.
            # O worker já salva o resultado estruturado no job.
            synced_counts["op21"] = synced_counts.get("op21", 0) + 1
            return

        if rotina in ["20", "op20", "op20_validar_codigo_beneficiario"]:
            from services.carteirinha_codigo_service import consumir_resultado_op20
            consumir_resultado_op20(db, job, res_data or {}, synced_counts)
            return

        if (rotina in ["6", "op6", "op6_check_baixados"]) and res_data:
            p_params = json.loads(job.params) if isinstance(job.params, str) else (job.params or {})
            numero_lote = p_params.get("numero_lote", p_params.get("loteId"))
            codigo_prestador = p_params.get("codigoPrestador", "")
            id_lote_interno = p_params.get("id_lote_interno")

            results_list = []
            if isinstance(res_data, list):
                results_list = res_data
            elif isinstance(res_data, dict):
                results_list = res_data.get("data", [])
                if not isinstance(results_list, list):
                    if isinstance(res_data, dict) and "detalheId" in res_data:
                        results_list = [res_data]
                    else:
                        results_list = []

            from models import LoteConvenio, FaturamentoLote, LoteAgendamentoItem, LoteAgendamento
            lote_interno = None
            if id_lote_interno:
                lote_interno = db.query(LoteConvenio).filter_by(id_lote=id_lote_interno).first()
            if not lote_interno and numero_lote:
                lote_interno = db.query(LoteConvenio).filter(
                    LoteConvenio.numero_lote == int(numero_lote),
                    LoteConvenio.id_convenio == 6
                ).first()

            if not lote_interno and numero_lote:
                datas = []
                for item in results_list:
                    dt_val = item.get('dataRealizacao')
                    if dt_val:
                        try:
                            if isinstance(dt_val, str):
                                dt = datetime.fromisoformat(dt_val.split('T')[0])
                                datas.append(dt.date())
                        except Exception:
                            pass
                data_inicio_lote = min(datas) if datas else None
                data_fim_lote = max(datas) if datas else None

                lote_interno = LoteConvenio(
                    id_convenio=6,
                    numero_lote=int(numero_lote),
                    cod_prestador=codigo_prestador,
                    status="Aberto",
                    user_id=job.user_id,
                    data_inicio=data_inicio_lote,
                    data_fim=data_fim_lote
                )
                db.add(lote_interno)
                db.flush()

            lote_interno_id = lote_interno.id_lote if lote_interno else None

            if results_list and lote_interno_id:
                detalhe_ids = [item['detalheId'] for item in results_list if 'detalheId' in item]
                existing_items = {}
                chunk_size = 900
                for i in range(0, len(detalhe_ids), chunk_size):
                    chunk = detalhe_ids[i:i+chunk_size]
                    db_items = db.query(FaturamentoLote).filter(FaturamentoLote.detalheId.in_(chunk)).all()
                    for db_item in db_items:
                        existing_items[db_item.detalheId] = db_item

                now_utc = datetime.now(timezone.utc)
                lotes_ag_para_reconciliar = set()

                for item in results_list:
                    det_id = item['detalheId']
                    existing = existing_items.get(det_id)
                    new_data_realizacao = item.get('dataRealizacao')
                    if new_data_realizacao and isinstance(new_data_realizacao, str):
                        try:
                            new_data_realizacao = datetime.fromisoformat(new_data_realizacao.split('T')[0]).date()
                        except:
                            pass

                    new_status = item.get('StatusConferencia', 0)

                    if existing:
                        data_mudou = str(existing.dataRealizacao) != str(new_data_realizacao)
                        status_era_conferido = existing.StatusConferencia == 67
                        status_mudou = existing.StatusConferencia != new_status

                        deve_desvincular = (
                            existing.agendamento_id is not None and
                            (data_mudou or (status_era_conferido and status_mudou))
                        )

                        if deve_desvincular:
                            lai = db.query(LoteAgendamentoItem).filter(
                                LoteAgendamentoItem.id_faturamento_lote == existing.id
                            ).first()
                            if lai:
                                lotes_ag_para_reconciliar.add(lai.id_lote_ag)
                                lai.status_conciliacao = "Não Conciliado"
                                lai.id_faturamento_lote = None

                            existing.agendamento_id = None
                            existing.StatusConciliacao = "pendente"

                        existing.dataRealizacao = new_data_realizacao
                        existing.Guia = str(item.get('Guia', ''))
                        existing.StatusConferencia = new_status
                        existing.ValorProcedimento = item.get('ValorProcedimento', 0.0)
                        existing.CodigoBeneficiario = item.get('CodigoBeneficiario', '')
                        existing.cod_procedimento_fat = item.get('cod_procedimento_fat', '')
                        existing.updated_at = now_utc
                        existing.id_lote = lote_interno_id
                        existing.user_id = job.user_id
                    else:
                        novo = FaturamentoLote(
                            detalheId=det_id,
                            CodigoBeneficiario=item.get('CodigoBeneficiario', ''),
                            dataRealizacao=new_data_realizacao,
                            Guia=str(item.get('Guia', '')),
                            StatusConferencia=new_status,
                            ValorProcedimento=item.get('ValorProcedimento', 0.0),
                            cod_procedimento_fat=item.get('cod_procedimento_fat', ''),
                            id_lote=lote_interno_id,
                            StatusConciliacao="pendente",
                            updated_at=now_utc,
                            user_id=job.user_id
                        )
                        db.add(novo)

                db.commit()

                if lotes_ag_para_reconciliar:
                    try:
                        from routes.conciliacao import process_conciliacao_bg
                        for id_lote_ag in lotes_ag_para_reconciliar:
                            lote_ag = db.query(LoteAgendamento).filter_by(id_lote_ag=id_lote_ag).first()
                            if lote_ag and lote_ag.id_lote_convenio:
                                process_conciliacao_bg(lote_ag.id_lote_convenio, id_lote_ag, job.user_id)
                    except Exception as e:
                        print(f"Error triggering background reconciliation: {e}")

            job.result_consumed = True
            synced_counts["jobs_processed"] += 1
            db.commit()
            return

        elif (rotina in ["7", "op7", "op7_fat_facplan"]) and isinstance(res_data, dict):
            itens_sucesso = res_data.get("itens_sucesso", [])
            p_params = json.loads(job.params) if isinstance(job.params, str) else (job.params or {})
            status_env = p_params.get("status")

            status_map = {}
            if not status_env:
                itens_param = p_params.get("itens", [])
                status_map = {str(it.get("detalheId")): it.get("status") for it in itens_param}

            from models import FaturamentoLote
            if itens_sucesso:
                fats = db.query(FaturamentoLote).filter(
                    FaturamentoLote.detalheId.in_(itens_sucesso)
                ).all()
                for f in fats:
                    f.StatusConferencia = status_map.get(str(f.detalheId), status_env or 67)
                    f.updated_at = datetime.now(timezone.utc)
                db.commit()

            job.result_consumed = True
            synced_counts["jobs_processed"] += 1
            db.commit()
            return

        elif (rotina in ["13", "op13", "op13_criar_lote"]) and isinstance(res_data, dict):
            id_lote_interno = res_data.get("id_lote_interno")
            cod_prestador = res_data.get("cod_prestador")
            data_fim = res_data.get("data_fim")

            from models import LoteConvenio, Job as JobModel
            if id_lote_interno:
                lote_obj = db.query(LoteConvenio).filter_by(id_lote=id_lote_interno).first()
                if lote_obj:
                    lote_obj.status = "Criando"
                    db.commit()

            if data_fim:
                parts = data_fim.split('/')
                data_fim_iso = f"{parts[2]}-{parts[1]}-{parts[0]}" if len(parts) == 3 else data_fim
                poll_params = {
                    "cod_prestador": cod_prestador,
                    "data_fim": data_fim,
                    "data_fim_iso": data_fim_iso,
                    "id_lote_interno": id_lote_interno,
                    "poll_attempt": 0
                }
                new_job = JobModel(
                    id_convenio=job.id_convenio,
                    rotina="13_poll",
                    params=json.dumps(poll_params),
                    status="pending",
                    priority=10,
                    user_id=job.user_id
                )
                db.add(new_job)
                db.commit()

            job.result_consumed = True
            synced_counts["jobs_processed"] += 1
            db.commit()
            return

        elif (rotina in ["13_poll", "op13_poll"]) and isinstance(res_data, dict):
            status_lote = res_data.get("status")
            id_lote_interno = res_data.get("id_lote_interno")
            lote_id_api = res_data.get("lote_id_api")
            cod_prestador = res_data.get("cod_prestador")
            poll_attempt = res_data.get("poll_attempt", 0)

            from models import LoteConvenio, Job as JobModel
            if status_lote == "ready" and lote_id_api:
                if id_lote_interno:
                    lote_obj = db.query(LoteConvenio).filter_by(id_lote=id_lote_interno).first()
                    if lote_obj:
                        lote_obj.numero_lote = lote_id_api
                        lote_obj.status = "Aberto"
                        # Protocolo do novo portal (se o LoadLotes já o expuser)
                        protocolo_pronto = res_data.get("protocolo")
                        if protocolo_pronto and not lote_obj.protocolo:
                            lote_obj.protocolo = str(protocolo_pronto)
                        db.commit()

                # Importação pelo novo módulo ConferenciaFaturamento (OP17):
                # exige protocolo (capa). Sem protocolo conhecido, o job falha
                # com mensagem clara e o usuário informa na tela de lotes.
                protocolo_job = res_data.get("protocolo")
                if not protocolo_job and id_lote_interno:
                    lote_obj = db.query(LoteConvenio).filter_by(id_lote=id_lote_interno).first()
                    protocolo_job = (lote_obj.protocolo if lote_obj else None) or ""
                op17_params = {
                    "protocolo": str(protocolo_job or ""),
                    "numero_lote": lote_id_api,
                    "codigoPrestador": cod_prestador,
                    "id_lote_interno": id_lote_interno
                }
                new_job = JobModel(
                    id_convenio=job.id_convenio,
                    rotina="17",
                    params=json.dumps(op17_params),
                    status="pending",
                    priority=10,
                    user_id=job.user_id
                )
                db.add(new_job)
                db.commit()
            elif status_lote == "processing":
                p_params = json.loads(job.params) if isinstance(job.params, str) else (job.params or {})
                poll_params = {
                    "cod_prestador": cod_prestador,
                    "data_fim": p_params.get("data_fim"),
                    "data_fim_iso": p_params.get("data_fim_iso"),
                    "id_lote_interno": id_lote_interno,
                    "poll_attempt": poll_attempt + 1
                }
                new_job = JobModel(
                    id_convenio=job.id_convenio,
                    rotina="13_poll",
                    params=json.dumps(poll_params),
                    status="pending",
                    priority=15,
                    user_id=job.user_id
                )
                db.add(new_job)
                db.commit()

            job.result_consumed = True
            synced_counts["jobs_processed"] += 1
            db.commit()
            return

        elif rotina in ["14", "op14", "op14_cancelar_lote"]:
            p_params = json.loads(job.params) if isinstance(job.params, str) else (job.params or {})
            id_lote_interno = p_params.get("id_lote_interno")
            numero_lote = p_params.get("numero_lote")

            from models import LoteConvenio, FaturamentoLote
            lote_obj = None
            if id_lote_interno:
                lote_obj = db.query(LoteConvenio).filter_by(id_lote=id_lote_interno).first()
            if not lote_obj and numero_lote:
                lote_obj = db.query(LoteConvenio).filter_by(numero_lote=numero_lote).first()

            if lote_obj:
                lote_obj.status = "Cancelado"
                items = db.query(FaturamentoLote).filter_by(id_lote=lote_obj.id_lote).all()
                for item in items:
                    item.StatusConciliacao = "bloqueado"
                db.commit()

            job.result_consumed = True
            synced_counts["jobs_processed"] += 1
            db.commit()
            return

    # Se for convênio AMIL (ID 9) — OP5 Importar Faturamento (Contas Automáticas)
    if job.id_convenio == 9 and str(job.rotina or "").lower() in ("5", "op5", "op5_faturamento", "op5_importar_faturamento"):
        from services.amil_faturamento_service import upsert_itens_faturamento_amil
        upsert_itens_faturamento_amil(db, job, job.result_data, synced_counts)
        job.result_consumed = True
        synced_counts["jobs_processed"] += 1
        db.commit()
        return

    # Se for convênio AMIL (ID 9) — OP6 Enviar Digitação Faturamento
    if job.id_convenio == 9 and str(job.rotina or "").lower() in ("6", "op6", "op6_enviar_digitacao", "op6_envio_faturamento"):
        from services.amil_faturamento_service import consumir_envio_digitacao_amil
        consumir_envio_digitacao_amil(db, job, job.result_data, synced_counts)
        job.result_consumed = True
        synced_counts["jobs_processed"] += 1
        db.commit()
        return

    # Se for convênio AMIL (ID 9) — OP2 Elegibilidade: atualiza status/paciente da carteirinha
    if job.id_convenio == 9 and str(job.rotina or "").lower() in ("2", "op2", "op2_elegibilidade", "elegibilidade"):
        _sync_amil_op2_elegibilidade(db, job, synced_counts)
        job.result_consumed = True
        synced_counts["jobs_processed"] += 1
        db.commit()
        return

    # Se for convênio Unimeds (ID 2 ou 3)
    if job.id_convenio in [2, 3]:
        rotina = str(job.rotina).lower()
        res_data = job.result_data

        if rotina in ["3", "op3_execucao"] and res_data:
            results_list = []
            if isinstance(res_data, list):
                results_list = res_data
            elif isinstance(res_data, dict):
                results_list = res_data.get("data", [])
                if not isinstance(results_list, list):
                    results_list = [results_list]

            from models import Agendamento
            for item in results_list:
                ag_id = item.get("agendamento_id")
                executado = item.get("executado", False)
                if ag_id and executado:
                    agenda = db.query(Agendamento).filter(Agendamento.id_agendamento == int(ag_id)).first()
                    if agenda:
                        agenda.execucao_status = "sucesso"
            db.commit()

            job.result_consumed = True
            synced_counts["jobs_processed"] += 1
            db.commit()
            return

        # Unimed Goiania (id_convenio=3), rotina op1_consulta:
        # o worker devolve result_data.valida_prestador com {tipo_json, guias}.
        # IMPORTANTE: NAO fazemos `continue` aqui - deixamos o fluxo cair no
        # fallback generico abaixo, que executa bulk_upsert_guias_from_json e
        # insere/atualiza as guias em public.base_guias. Apos o upsert, aplicamos
        # o valida_prestador (no finally do loop). Para sinalizar que este job
        # tem valida_prestador para aplicar, marcamos um flag no synced_counts.
        if job.id_convenio == 3 and rotina in ["1", "op1_consulta", "consulta_guias"] and res_data:
            valida = res_data.get("valida_prestador") if isinstance(res_data, dict) else None
            if isinstance(valida, dict) and valida.get("guias"):
                # Flag: apos o bulk_upsert, aplicar valida_prestador para as guias deste job.
                synced_counts.setdefault("_pending_valida_prestador", [])
                synced_counts["_pending_valida_prestador"].append({
                    "job_id": job.id,
                    "valida": valida,
                })

    results_list = []
    if isinstance(job.result_data, dict):
        # Se for dicionário, pode ter a chave 'data' ou 'op11_data' que contém a lista
        data_payload = job.result_data.get("data", {})
        if isinstance(data_payload, dict):
            if "op11_data" in data_payload and isinstance(data_payload["op11_data"], list):
                results_list = data_payload["op11_data"]
            elif "data" in data_payload and isinstance(data_payload["data"], list):
                results_list = data_payload["data"]
            else:
                results_list = [data_payload]
        elif isinstance(data_payload, list):
            results_list = data_payload
        else:
            results_list = [job.result_data]
    elif isinstance(job.result_data, list):
        results_list = job.result_data

    # Multiprestador: separa guias "Capturada por outro prestador" (nao gravar como
    # capturada) e cria job de consulta para re-sincronizar a carteirinha.
    if results_list:
        results_list, qtd_outro_prestador = _split_capturadas_por_outro_prestador(db, job, results_list)
        if qtd_outro_prestador:
            synced_counts.setdefault("capturadas_por_outro_prestador", 0)
            synced_counts["capturadas_por_outro_prestador"] += qtd_outro_prestador

    if results_list:
        res = bulk_upsert_guias_from_json(
            db=db,
            results=results_list,
            id_convenio=job.id_convenio,
            user_id=job.user_id,
            carteirinha_id=job.carteirinha_id,
            job_id=job.id
        )
        synced_counts["inserted"] += res.get("inserted", 0)
        synced_counts["updated"] += res.get("updated", 0)
        synced_counts["skipped"] += res.get("skipped", 0)

        # Apos o bulk_upsert, as guias deste job ja existem em base_guias.
        # Se houver valida_prestador pendente para este job, aplica-lo agora.
        pending = synced_counts.get("_pending_valida_prestador") or []
        pending_for_job = [p for p in pending if p.get("job_id") == job.id]
        if pending_for_job:
            persisted = 0
            for entry in pending_for_job:
                valida = entry.get("valida") or {}
                for guia_num, attr in (valida.get("guias") or {}).items():
                    codigo_proc = (attr or {}).get("codigo_procedimento") or (attr or {}).get("codigo_terapia")
                    persisted += _persist_valida_prestador(db, guia_num, codigo_proc, attr or {})
            synced_counts.setdefault("valida_prestador_persisted", 0)
            synced_counts["valida_prestador_persisted"] += persisted
            # Remove da lista de pendentes
            synced_counts["_pending_valida_prestador"] = [
                p for p in pending if p.get("job_id") != job.id
            ]

        # IPASGO: guias com senha e sem PDF oficial armazenado → OP12 encadeada
        # (download do PDF). Falha nesse passo não pode derrubar o consumo da
        # importação — por isso o savepoint.
        if job.id_convenio == 6:
            nested = db.begin_nested()
            try:
                agendados = _agendar_op12_pdf_guias(db, job)
                if agendados:
                    db.add(Log(
                        job_id=job.id,
                        user_id=job.user_id,
                        carteirinha_id=job.carteirinha_id,
                        level="INFO",
                        message=(
                            f"[SYNC] {agendados} guia(s) com senha sem PDF armazenado → "
                            f"job(s) OP12 (download do PDF oficial) agendado(s)."
                        ),
                    ))
                db.flush()
                nested.commit()
                synced_counts.setdefault("op12_pdf_agendados", 0)
                synced_counts["op12_pdf_agendados"] += agendados
            except Exception as pdf_err:
                nested.rollback()
                print(f"[IPASGO PDF] Job {job.id}: falha ao agendar OP12 de PDF ({pdf_err}).")



# Limite por ciclo do loop de sync: controla o volume transferido por poll e
# evita que a listagem carregue a fila inteira de uma vez (egress).
SYNC_BATCH_LIMIT = int(os.getenv("SYNC_BATCH_LIMIT", "100"))


def _claim_job_for_sync(db: Session, job_id: int) -> bool:
    """Claim atômico de um job para consumo: marca result_consumed ANTES de processar.

    Vários runners selecionam a mesma fila sem lock de linha (loop de 15s,
    BackgroundTask de cada webhook recebido, sync manual, outra instância
    durante deploy): o UPDATE condicional garante que só UM conquista cada job
    — era a causa-raiz das quarentenas por UniqueViolation (job #10791: dois
    runners, dois logs de quarentena com 33ms de diferença) e do esgotamento
    do threadpool (503). Advisory locks de sessão não são confiáveis no pooler
    Supabase em modo transação (porta 6543); o claim via UPDATE é o mecanismo
    seguro neste ambiente.

    Se o processamento falhar após o claim, o job vai para quarentena
    (semântica terminal preservada) e o result_data continua no banco.
    """
    from models import Job
    from sqlalchemy import update
    rowcount = db.execute(
        update(Job)
        .where(Job.id == job_id, Job.result_consumed == False)  # noqa: E712
        .values(result_consumed=True)
        .execution_options(synchronize_session=False)
    ).rowcount
    db.commit()
    return bool(rowcount)


def sync_completed_worker_jobs(db: Session) -> dict:
    """
    Consome resultados de jobs concluídos com sucesso e sincroniza com a base de guias.

    Otimização de egress (2026-08-26): a listagem busca apenas o id (sem
    params/result_data), ordena por updated_at e limita por ciclo; cada job é
    carregado e processado isoladamente com commit incremental e quarentena em
    caso de erro — a falha de um job nunca mais prende o lote inteiro.

    Exclusão mútua (2026-09-02): cada job é reivindicado atomicamente via
    _claim_job_for_sync antes do processamento; runners concorrentes
    pulam jobs já conquistados.
    """
    from models import Job

    rows = db.query(Job.id).filter(
        Job.status == "success",
        Job.result_consumed == False  # noqa: E712
    ).order_by(
        Job.updated_at.asc()
    ).limit(SYNC_BATCH_LIMIT).all()

    synced_counts = {"jobs_processed": 0, "inserted": 0, "updated": 0, "skipped": 0}
    users_to_invalidate = set()

    for row in rows:
        if not _claim_job_for_sync(db, row.id):
            # Outro runner (webhook bg / loop / instância) conquistou este job.
            continue
        job = db.query(Job).filter(Job.id == row.id).first()
        if not job:
            continue
        try:
            if not job.result_data:
                db.commit()
            else:
                _process_single_job(db, job, synced_counts)
                db.commit()
            synced_counts["jobs_processed"] += 1
            if job.user_id:
                users_to_invalidate.add(job.user_id)
        except Exception as e:
            db.rollback()
            _quarantine_job(db, row.id, str(e))
            synced_counts["jobs_processed"] += 1

    if users_to_invalidate:
        try:
            from cache import cache
            for uid in users_to_invalidate:
                cache.invalidate_tenant(uid)
        except Exception as e:
            print(f"Error invalidating cache after sync_completed_worker_jobs: {e}")

    return synced_counts


def sync_completed_worker_jobs_bg():
    """
    Executa a sincronização em background usando uma nova sessão do banco de dados.
    """
    from database import SessionLocal
    db = SessionLocal()
    try:
        sync_completed_worker_jobs(db)
    except Exception as e:
        try:
            db.rollback()
        except:
            pass
        print(f"Error in background sync: {e}")
    finally:
        db.close()


def _normalize_and_resolve_convenio_id(db: Session, conv_text_or_id: str | int | None = None, pagamento_id: int | None = None, is_carteirinha: bool = False) -> tuple[int, str]:
    """
    Mapeia texto do convênio ou pagamento_id para (id_convenio, nome_convenio).
    Regras estritas:
    1. IDs Fixos (3, 6, 8, 9, 21, 31): vinculação direta por ID no banco.
    2. Demais convênios: match EXATO e ÚNICO pelo nome do convênio. Se não existir, cadastra novo convênio com nome real.
    3. Carteirinhas (is_carteirinha=True): de-para de texto específico:
       - IPASGO - TEA -> IPASGO (id=6)
       - Unimed Goiânia Guia -> Unimed Goiânia (id=3)
       - Sulamérica -> SULAMERICA (id=8)
    """
    from models import Convenio
    import unicodedata

    def strip_accents(text):
        if not text: return ""
        return "".join(c for c in unicodedata.normalize('NFD', str(text)) if unicodedata.category(c) != 'Mn').lower().strip()

    KNOWN_IDS = {
        3: "UNIMED GOIANIA",
        6: "IPASGO",
        8: "SULAMERICA",
        9: "AMIL",
        21: "UNIMED INTERCAMBIO",
        31: "IPASGO - GERAL"
    }

    # 1. Tentar por pagamento_id se for um dos IDs conhecidos
    if pagamento_id is not None:
        try:
            pid = int(pagamento_id)
            if pid in KNOWN_IDS:
                conv = db.query(Convenio).filter(Convenio.id_convenio == pid).first()
                nome = conv.nome if conv else KNOWN_IDS[pid]
                return (pid, nome)
        except (ValueError, TypeError):
            pass

    # 2. Tentar por conv_text_or_id se for numérico e for um dos IDs conhecidos
    if conv_text_or_id is not None:
        try:
            cid = int(conv_text_or_id)
            if cid in KNOWN_IDS:
                conv = db.query(Convenio).filter(Convenio.id_convenio == cid).first()
                nome = conv.nome if conv else KNOWN_IDS[cid]
                return (cid, nome)
        except (ValueError, TypeError):
            pass

        raw_str = str(conv_text_or_id).strip()
        clean_str = strip_accents(raw_str)

        if not clean_str:
            return (None, None)

        # 3. Parse específico de nomes exclusivamente para carteirinhas
        if is_carteirinha:
            if "ipasgo" in clean_str and "geral" not in clean_str and "eventual" not in clean_str:
                return (6, "IPASGO")
            if "unimed goiania" in clean_str or "unimed goiânia" in clean_str or clean_str == "unimed goiania guia":
                return (3, "UNIMED GOIANIA")
            if "sulamerica" in clean_str or "sul america" in clean_str or "sulamérica" in clean_str:
                return (8, "SULAMERICA")

        # 4. Match EXATO e ÚNICO por igualdade de nome para todos os outros convênios
        all_convs = db.query(Convenio).all()
        for c in all_convs:
            if strip_accents(c.nome) == clean_str:
                return (c.id_convenio, c.nome)

        # Se não encontrou por nome exato, insere novo convênio com o nome real
        conv_db = Convenio(nome=raw_str)
        db.add(conv_db)
        db.flush()
        return (conv_db.id_convenio, conv_db.nome)

    return (None, None)


def _sync_aba_clmf_catalogo(db: Session, job, synced_counts: dict):
    """OP importar_catalogo (de-para, estágio 1+2 do D5): registra o catálogo do portal
    na fila de mapeamento e tenta auto-match determinístico. Nunca cria entidades."""
    from services import mapeamento_service

    rd = job.result_data if isinstance(job.result_data, dict) else {}
    # worker pode devolver no topo ou aninhado em "data" (padrão do server.py)
    itens = rd.get("catalogo") or (rd.get("data") or {}).get("catalogo") or []
    if not itens:
        db.add(Log(
            job_id=job.id, user_id=job.user_id, level="WARN",
            message="[ABA_clmf OP catálogo] resultado sem 'catalogo' — nada importado."
        ))
        return
    contagem = mapeamento_service.importar_itens_catalogo(db, job.user_id, 101, itens)
    db.add(Log(
        job_id=job.id, user_id=job.user_id, level="INFO",
        message=(f"[ABA_clmf OP catálogo] {contagem['total']} itens: "
                 f"{contagem['auto']} auto / {contagem['exato']} exato / "
                 f"{contagem['pendentes']} pendentes / {contagem['conflitos']} conflitos / "
                 f"{contagem['existentes']} já ativos / {contagem['ignorados']} ignorados.")
    ))
    synced_counts["catalogo"] = contagem


def _sync_aba_clmf_op1(db: Session, job, agendamentos_data: list, synced_counts: dict):
    """
    Processa resultados da OP1 (Importar Agendamentos) do ABA_clmf.
    Garante que 100% dos agendamentos do JSON sejam salvos imediatamente na tabela agendamentos em alta velocidade.
    """
    from models import Agendamento, Carteirinha, Convenio, Job as JobModel

    if not agendamentos_data:
        return

    # Pre-fetch convênios para lookup de nome pós-binding (sem N+1)
    convs_by_id = {c.id_convenio: c for c in db.query(Convenio).all()}

    # De-para (D5/§5.5): convenios/unidades resolvidos SOMENTE pelo mapeamento_service.
    # KNOWN_IDS viram bindings 'exato' na migration 0131 (paridade de resultado).
    # Desconhecido -> pendente na fila + placeholder; NUNCA auto-create silencioso.
    from services import mapeamento_service
    from services.normalizacao import normalizar_texto
    unidades_ok = mapeamento_service.unidades_permitidas(db, job.user_id, 101) or {"1", "3", "5"}

    _conv_memo: dict = {}

    def resolver_conv(pagamento_id, nome_portal):
        """Binding do de-para por (tenant, integrador 101) — KNOWN_IDS seedeads = 'exato';
        desconhecido -> pendente + placeholder (None). Memo p/ performance do loop."""
        chave = (str(pagamento_id or ""), normalizar_texto(nome_portal))
        if chave in _conv_memo:
            return _conv_memo[chave]
        binding = mapeamento_service.resolver(
            db, job.user_id, 101, "convenio",
            id_externo=str(pagamento_id) if pagamento_id else f"nome:{chave[1]}",
            nome_externo=nome_portal,
        )
        _conv_memo[chave] = binding
        return binding

    # Bulk pre-fetch all user carteirinhas
    all_carts = db.query(Carteirinha).filter(Carteirinha.user_id == job.user_id).all()
    carts_by_pac_conv = {(str(c.id_paciente).strip(), c.id_convenio): c for c in all_carts if c.id_paciente}

    # Pre-fetch pending OP2 jobs to avoid querying inside loop
    existing_op2_jobs = db.query(JobModel).filter(
        JobModel.id_convenio == 101,
        JobModel.rotina.in_(["op2_consultar_carteirinha", "op2"]),
        JobModel.status.in_(["pending", "processing"]),
        JobModel.user_id == job.user_id
    ).all()
    
    op2_patients_map = {}
    for p_job in existing_op2_jobs:
        try:
            p_params = json.loads(p_job.params) if isinstance(p_job.params, str) else (p_job.params or {})
            pid = str(p_params.get("id_paciente", "")).strip()
            if pid:
                op2_patients_map[pid] = (p_job, p_params)
        except Exception: pass

    op2_new_payloads = {}

    ag_dicts_to_upsert = []
    from datetime import datetime

    for item in agendamentos_data:
        if not isinstance(item, dict):
            continue

        id_ag = item.get("id_agendamento")
        id_paciente = str(item.get("id_paciente", "")).strip()
        id_unidade = item.get("id_unidade", 0)

        if not id_ag or not id_paciente:
            continue

        if str(id_unidade) not in unidades_ok:
            synced_counts["skipped"] += 1
            continue

        # registra/consolida o binding de unidade (id_externo -> unidades.id do tenant)
        mapeamento_service.resolver(db, job.user_id, 101, "unidade",
                                    id_externo=str(id_unidade), registrar_pendente=True)

        pagamento_id = _parse_int(item.get("schedule_pagamento_id"), default=0)
        binding_conv = resolver_conv(pagamento_id, item.get("convenio_nome"))
        if binding_conv is not None:
            id_convenio = int(binding_conv.id_canonico)
            conv_obj = convs_by_id.get(id_convenio)
            nome_conv = conv_obj.nome if conv_obj else binding_conv.nome_externo
        else:
            # placeholder tolerante (§5.4): agendamento é salvo; reconciliar() resolve depois
            id_convenio, nome_conv = None, item.get("convenio_nome")

        cart = carts_by_pac_conv.get((id_paciente, id_convenio))
        id_carteirinha = cart.id if cart else None
        carteirinha_num = cart.carteirinha if cart else ""

        if not cart:
            if id_paciente in op2_patients_map:
                p_job, p_params = op2_patients_map[id_paciente]
                ag_list = p_params.get("agendamentos_pendentes") or []
                ag_list.append(item)
                p_params["agendamentos_pendentes"] = ag_list
                p_job.params = json.dumps(p_params)
            elif id_paciente not in op2_new_payloads:
                op2_new_payloads[id_paciente] = [item]
            else:
                op2_new_payloads[id_paciente].append(item)

        data_val = item.get("data")
        if isinstance(data_val, str) and data_val:
            try: data_val = datetime.strptime(data_val[:10], "%Y-%m-%d").date()
            except ValueError: data_val = None

        hora_val = item.get("hora_inicio")
        if isinstance(hora_val, str) and hora_val:
            try: hora_val = datetime.strptime(hora_val[:8], "%H:%M:%S").time()
            except ValueError:
                try: hora_val = datetime.strptime(hora_val[:5], "%H:%M").time()
                except ValueError: hora_val = None

        ag_dicts_to_upsert.append({
            "id_agendamento": int(id_ag),
            "id_externo": str(int(id_ag)),  # D8 final: espelho do schedule_id na identidade universal
            "id_integrador": 101,  # D8: origem CLMF (espaço W)
            "id_paciente": str(id_paciente),
            "id_unidade": int(id_unidade),
            "id_carteirinha": id_carteirinha,
            "carteirinha": carteirinha_num or "",
            "Nome_Paciente": item.get("Nome_Paciente"),
            "id_convenio": int(id_convenio) if id_convenio is not None else None,
            "nome_convenio": nome_conv,
            "data": data_val,
            "hora_inicio": hora_val,
            "sala": item.get("sala"),
            "Id_profissional": str(item.get("Id_profissional")),
            "Nome_profissional": item.get("Nome_profissional"),
            "Tipo_atendimento": item.get("Tipo_atendimento"),
            "cod_procedimento_aut": item.get("cod_procedimento_aut"),
            "cod_procedimento_fat": item.get("cod_procedimento_fat"),
            "valor_procedimento": 0.0,
            "Status": item.get("Status", "A Confirmar"),
            "user_id": job.user_id
        })

    if ag_dicts_to_upsert:
        from sqlalchemy.dialects.postgresql import insert as pg_insert
        from sqlalchemy import func

        # Deduplicate ag_dicts_to_upsert by id_agendamento in python first
        unique_ag_map = {d["id_agendamento"]: d for d in ag_dicts_to_upsert}
        ag_list_unique = list(unique_ag_map.values())

        stmt = pg_insert(Agendamento).values(ag_list_unique)
        update_set = {
            "id_paciente": stmt.excluded.id_paciente,
            "id_unidade": stmt.excluded.id_unidade,
            "Nome_Paciente": stmt.excluded.Nome_Paciente,
            "id_convenio": stmt.excluded.id_convenio,
            "nome_convenio": stmt.excluded.nome_convenio,
            "data": stmt.excluded.data,
            "hora_inicio": stmt.excluded.hora_inicio,
            "sala": stmt.excluded.sala,
            "Id_profissional": stmt.excluded.Id_profissional,
            "Nome_profissional": stmt.excluded.Nome_profissional,
            "Tipo_atendimento": stmt.excluded.Tipo_atendimento,
            "cod_procedimento_aut": stmt.excluded.cod_procedimento_aut,
            "cod_procedimento_fat": stmt.excluded.cod_procedimento_fat,
            "Status": stmt.excluded.Status,
            "user_id": stmt.excluded.user_id,
            "data_update": func.now()
        }
        stmt = stmt.on_conflict_do_update(
            index_elements=['id_agendamento'],
            set_=update_set
        )
        db.execute(stmt)
        synced_counts["updated"] += len(ag_list_unique)

    # Queue new OP2 jobs for missing carteirinhas in bulk
    for pid, ag_items in op2_new_payloads.items():
        op2_params = json.dumps({
            "id_paciente": pid,
            "agendamentos_pendentes": ag_items
        })
        new_op2_job = JobModel(
            status="pending",
            id_convenio=101,
            user_id=job.user_id,
            rotina="op2_consultar_carteirinha",
            params=op2_params,
            priority=0
        )
        db.add(new_op2_job)
    # Processa atendimentos excluídos retornados pelo portal no job de importação
    excluidos_ids = []
    if isinstance(job.result_data, dict):
        excluidos_ids = job.result_data.get("atendimentos_excluidos") or []
        if not excluidos_ids and isinstance(job.result_data.get("data"), dict):
            excluidos_ids = job.result_data["data"].get("atendimentos_excluidos") or []
    elif isinstance(agendamentos_data, dict):
        excluidos_ids = agendamentos_data.get("atendimentos_excluidos") or []

    if excluidos_ids:
        excl_int_ids = []
        for x in excluidos_ids:
            try:
                excl_int_ids.append(int(x))
            except (ValueError, TypeError): pass

        if excl_int_ids:
            excl_ags = db.query(Agendamento).filter(
                Agendamento.id_agendamento.in_(excl_int_ids),
                Agendamento.user_id == job.user_id
            ).all()

            for ag in excl_ags:
                ag.Status = "Excluído"
                _unlink_guia_if_eligible(db, ag)

    db.commit()


def _sync_aba_clmf_op2(db: Session, job, results_list: list, synced_counts: dict):
    """
    Processa resultados da OP2 (Consultar Carteirinha) do ABA_clmf.
    Mapeia e cria carteirinhas vinculadas ao convenio de saude REAL (nunca 101) e atualiza agendamentos.
    """
    from models import Carteirinha, Convenio, Agendamento

    for res in results_list:
        if not isinstance(res, dict):
            continue

        id_paciente = str(res.get("id_paciente", "")).strip()
        carteirinhas_found = res.get("carteirinhas") or []
        agendamentos_pendentes = res.get("agendamentos_pendentes") or []

        if not id_paciente:
            continue

        # 1. Processar cada carteirinha encontrada no portal HTML
        for cart_item in carteirinhas_found:
            cart_num = str(cart_item.get("carteirinha", "")).strip()
            conv_texto = str(cart_item.get("convenio_texto", "")).strip()
            status_cart = str(cart_item.get("status", "Ativa")).strip()

            if not cart_num or not conv_texto:
                continue

            id_convenio, nome_conv = _normalize_and_resolve_convenio_id(db, conv_text_or_id=conv_texto, pagamento_id=None, is_carteirinha=True)

            # Garantir que nunca usamos id_convenio = 101 para carteirinhas
            if id_convenio == 101:
                id_convenio = 6
                nome_conv = "IPASGO"

            existing_cart = db.query(Carteirinha).filter(
                Carteirinha.carteirinha == cart_num,
                Carteirinha.user_id == job.user_id
            ).first()

            if not existing_cart:
                existing_cart = db.query(Carteirinha).filter(
                    Carteirinha.id_paciente == id_paciente,
                    Carteirinha.id_convenio == id_convenio,
                    Carteirinha.user_id == job.user_id
                ).first()

            patient_name = agendamentos_pendentes[0].get("Nome_Paciente") if agendamentos_pendentes else f"Paciente {id_paciente}"

            if not existing_cart:
                existing_cart = Carteirinha(
                    carteirinha=cart_num,
                    paciente=patient_name,
                    id_paciente=id_paciente,
                    id_convenio=id_convenio,
                    user_id=job.user_id,
                    status=status_cart.lower() if status_cart else "ativo"
                )
                try:
                    with db.begin_nested():
                        db.add(existing_cart)
                        db.flush()
                except Exception:
                    existing_cart = db.query(Carteirinha).filter(
                        Carteirinha.user_id == job.user_id,
                        (Carteirinha.id_paciente == id_paciente) | (Carteirinha.carteirinha == cart_num)
                    ).first()
            else:
                existing_cart.id_paciente = id_paciente
                existing_cart.id_convenio = id_convenio
                if cart_num:
                    existing_cart.carteirinha = cart_num

        # 2. Garantir que agendamentos pendentes recebam os updates necessários
        for ag in agendamentos_pendentes:
            if not isinstance(ag, dict):
                continue
            ag_conv_nome = ag.get("convenio_nome") or ag.get("nome_convenio")
            ag_pag_id = _parse_int(ag.get("schedule_pagamento_id"), default=0)
            ag_conv_id, _ = _normalize_and_resolve_convenio_id(db, ag_conv_nome, pagamento_id=ag_pag_id)

            matching_cart = db.query(Carteirinha).filter(
                Carteirinha.id_paciente == id_paciente,
                Carteirinha.id_convenio == ag_conv_id,
                Carteirinha.user_id == job.user_id
            ).first()

            cart_id = matching_cart.id if matching_cart else None
            cart_num = matching_cart.carteirinha if matching_cart else ""

            _upsert_agendamento(db, ag, cart_id, cart_num, ag_conv_id, job.user_id, synced_counts)


def _upsert_agendamento(db: Session, item: dict, id_carteirinha: int | None, carteirinha_num: str | None, id_convenio: int | str, user_id: int, synced_counts: dict, nome_conv_override: str | None = None):
    """
    Auxiliar para realizar UPSERT atomico na tabela agendamentos via pg_insert ON CONFLICT DO UPDATE.
    """
    from models import Agendamento, Convenio
    from datetime import datetime, date, time
    from sqlalchemy.dialects.postgresql import insert as pg_insert
    from sqlalchemy import func

    id_ag = int(item["id_agendamento"])
    if nome_conv_override:
        nome_conv = nome_conv_override
        id_convenio = int(id_convenio)
    elif isinstance(id_convenio, int) or (isinstance(id_convenio, str) and id_convenio.isdigit()):
        conv = db.query(Convenio).filter(Convenio.id_convenio == int(id_convenio)).first()
        nome_conv = conv.nome if conv else ""
        id_convenio = int(id_convenio)
    else:
        id_convenio, nome_conv = _normalize_and_resolve_convenio_id(db, conv_text_or_id=id_convenio)

    data_val = item.get("data")
    if isinstance(data_val, str) and data_val:
        try:
            data_val = datetime.strptime(data_val[:10], "%Y-%m-%d").date()
        except ValueError:
            data_val = None

    hora_val = item.get("hora_inicio")
    if isinstance(hora_val, str) and hora_val:
        try:
            hora_val = datetime.strptime(hora_val[:8], "%H:%M:%S").time()
        except ValueError:
            try:
                hora_val = datetime.strptime(hora_val[:5], "%H:%M").time()
            except ValueError:
                hora_val = None

    ag_dict = {
        "id_agendamento": id_ag,
        "id_paciente": str(item.get("id_paciente")),
        "id_unidade": int(item.get("id_unidade", 0)),
        "id_carteirinha": id_carteirinha,
        "carteirinha": carteirinha_num or "",
        "Nome_Paciente": item.get("Nome_Paciente"),
        "id_convenio": id_convenio,
        "nome_convenio": nome_conv,
        "data": data_val,
        "hora_inicio": hora_val,
        "sala": item.get("sala"),
        "Id_profissional": str(item.get("Id_profissional")),
        "Nome_profissional": item.get("Nome_profissional"),
        "Tipo_atendimento": item.get("Tipo_atendimento"),
        "cod_procedimento_aut": item.get("cod_procedimento_aut"),
        "cod_procedimento_fat": item.get("cod_procedimento_fat"),
        "valor_procedimento": 0.0,
        "Status": item.get("Status", "A Confirmar"),
        "user_id": user_id
    }

    stmt = pg_insert(Agendamento).values(ag_dict)

    update_set = {
        "id_paciente": stmt.excluded.id_paciente,
        "id_unidade": stmt.excluded.id_unidade,
        "Nome_Paciente": stmt.excluded.Nome_Paciente,
        "id_convenio": stmt.excluded.id_convenio,
        "nome_convenio": stmt.excluded.nome_convenio,
        "data": stmt.excluded.data,
        "hora_inicio": stmt.excluded.hora_inicio,
        "sala": stmt.excluded.sala,
        "Id_profissional": stmt.excluded.Id_profissional,
        "Nome_profissional": stmt.excluded.Nome_profissional,
        "Tipo_atendimento": stmt.excluded.Tipo_atendimento,
        "cod_procedimento_aut": stmt.excluded.cod_procedimento_aut,
        "cod_procedimento_fat": stmt.excluded.cod_procedimento_fat,
        "Status": stmt.excluded.Status,
        "user_id": stmt.excluded.user_id,
        "data_update": func.now()
    }

    if id_carteirinha is not None:
        update_set["id_carteirinha"] = stmt.excluded.id_carteirinha
    if carteirinha_num:
        update_set["carteirinha"] = stmt.excluded.carteirinha

    stmt = stmt.on_conflict_do_update(
        index_elements=['id_agendamento'],
        set_=update_set
    )
    db.execute(stmt)
    synced_counts["updated"] += 1


def _resolve_op4_lote(db: Session, job, params: dict) -> int:
    """
    Obtém (ou cria) o LoteConvenio do job OP4 e devolve o id_lote.
    Reescrito de _sync_goiania_op4 para ser reutilizado pela entrega
    parcial em chunks (POST /api/jobs/{id}/result/partial).
    """
    from models import LoteConvenio

    id_lote = params.get("id_lote") or params.get("id_lote_interno")
    if id_lote:
        return id_lote

    cod_prestador = str(params.get("cod_prestador") or params.get("codigoPrestador") or "2209525").strip()
    data_ini_str = str(params.get("data_ini") or "").strip()
    data_fim_str = str(params.get("data_fim") or "").strip()

    dt_ini = _parse_date(data_ini_str)
    dt_fim = _parse_date(data_fim_str)

    lote = db.query(LoteConvenio).filter(
        LoteConvenio.id_convenio == (job.id_convenio or 3),
        LoteConvenio.user_id == job.user_id,
        LoteConvenio.cod_prestador == cod_prestador,
        LoteConvenio.data_fim == dt_fim
    ).first()

    if not lote:
        lote = LoteConvenio(
            id_convenio=job.id_convenio or 3,
            user_id=job.user_id,
            cod_prestador=cod_prestador,
            status="Aberto",
            data_inicio=dt_ini,
            data_fim=dt_fim,
        )
        db.add(lote)
        db.flush()

    params["id_lote"] = lote.id_lote
    return lote.id_lote


def _upsert_op4_guias(db: Session, job, guias_list: list, synced_counts: dict, id_lote: int) -> tuple:
    """
    Insere (idempotente, dedup por detalheId = int(cd_guia + seq)) as guias
    OP4 em faturamento_lotes. Extraído de _sync_goiania_op4 para reuso na
    entrega parcial em chunks — chunks repetidos não duplicam itens.
    """
    from models import FaturamentoLote, LoteConvenio
    from sqlalchemy.exc import IntegrityError

    seen_in_payload = set()
    _status_lote_cache = {}  # id_lote -> status (evita N queries na reabsorção)

    for guia in guias_list:
        if not isinstance(guia, dict):
            continue

        cd_guia = str(guia.get("cd_guia") or "").strip()
        nr_guia = str(guia.get("guia") or "").strip()
        if not cd_guia:
            continue

        cart_raw = str(guia.get("carteirinha") or "").strip()
        if " - " in cart_raw:
            cart_raw = cart_raw.split(" - ")[0].strip()

        cod_proc = str(guia.get("cod_procedimento") or "").strip()
        series = guia.get("series") or []

        if not series:
            series = [{"seq": 1, "data": guia.get("data_atendimento"), "hora": ""}]

        for serie in series:
            if not isinstance(serie, dict):
                continue
            seq = serie.get("seq", 1)
            try:
                detalhe_id = int(f"{cd_guia}{int(seq)}")
            except (ValueError, TypeError):
                continue

            # Deduplicação 1: Pular se já visto no mesmo payload/execução
            if detalhe_id in seen_in_payload:
                synced_counts["skipped"] += 1
                continue
            seen_in_payload.add(detalhe_id)

            # Deduplicação 2: detalheId é único GLOBAL. Item já presente em lote
            # ATIVO → pular (idempotência). Item preso em lote CANCELADO →
            # REABSORVER: mover para o lote desta importação e desbloquear
            # (regra 2026-10-19: todos os itens do filtro da OP4 pertencem ao
            # lote do período — cancelamento não pode "roubar" itens do lote novo).
            existing = db.query(FaturamentoLote).filter(
                FaturamentoLote.detalheId == detalhe_id
            ).first()
            if existing is not None:
                if existing.id_lote and existing.id_lote != id_lote:
                    if existing.id_lote not in _status_lote_cache:
                        _st = db.query(LoteConvenio.status).filter(
                            LoteConvenio.id_lote == existing.id_lote).first()
                        _status_lote_cache[existing.id_lote] = _st[0] if _st else None
                    if _status_lote_cache[existing.id_lote] == "Cancelado":
                        existing.id_lote = id_lote
                        existing.StatusConciliacao = "Não Conciliado"
                        synced_counts["updated"] += 1
                        continue
                synced_counts["skipped"] += 1
                continue

            data_serie_str = str(serie.get("data") or "").strip()
            data_realizacao = _parse_date(data_serie_str) if data_serie_str else None

            fat = FaturamentoLote(
                detalheId=detalhe_id,
                id_lote=id_lote,
                user_id=job.user_id,
                CodigoBeneficiario=cart_raw or None,
                Guia=nr_guia or None,
                dataRealizacao=data_realizacao,
                cod_procedimento_fat=cod_proc or None,
                StatusConciliacao="Não Conciliado",
                StatusConferencia=0,
            )
            db.add(fat)
            synced_counts["inserted"] += 1

    try:
        db.commit()
    except IntegrityError:
        # Fallback defensivo contra condição de corrida: rollback e insere item a item
        db.rollback()
        for detalhe_id in seen_in_payload:
            existing = db.query(FaturamentoLote.id).filter(FaturamentoLote.detalheId == detalhe_id).first()
            if existing:
                continue
            # Se não existe, podemos inserir individualmente
            try:
                # encontrar dados do item
                for guia in guias_list:
                    cdg = str(guia.get("cd_guia") or "").strip()
                    srs = guia.get("series") or [{"seq": 1, "data": guia.get("data_atendimento")}]
                    for s in srs:
                        try:
                            if int(f"{cdg}{int(s.get('seq', 1))}") == detalhe_id:
                                c_raw = str(guia.get("carteirinha") or "").split(" - ")[0].strip()
                                dt_s = str(s.get("data") or "").strip()
                                fat_indiv = FaturamentoLote(
                                    detalheId=detalhe_id,
                                    id_lote=id_lote,
                                    user_id=job.user_id,
                                    CodigoBeneficiario=c_raw or None,
                                    Guia=str(guia.get("guia") or "").strip() or None,
                                    dataRealizacao=_parse_date(dt_s) if dt_s else None,
                                    cod_procedimento_fat=str(guia.get("cod_procedimento") or "").strip() or None,
                                    StatusConciliacao="Não Conciliado",
                                    StatusConferencia=0,
                                )
                                db.add(fat_indiv)
                                db.commit()
                        except Exception:
                            db.rollback()
            except Exception:
                db.rollback()

    return (synced_counts["inserted"], synced_counts["skipped"])


def _sync_goiania_op4(db: Session, job, synced_counts: dict = None) -> tuple:
    """
    Processa os resultados do job OP4 da Unimed Goiânia (Exames Finalizados):
    1. Garante a existência do LoteConvenio correspondente (cria um se não houver id_lote no job).
    2. Extrai cada guia e série do JSON de resposta.
    3. Normaliza carteirinha (remove partes com nome do beneficiário).
    4. Insere em faturamento_lotes com detalheId = int(cd_guia + str(seq)) (idempotente/sem duplicatas).
    """
    if synced_counts is None:
        synced_counts = {"jobs_processed": 0, "inserted": 0, "updated": 0, "skipped": 0}

    params = job.params or {}
    if isinstance(params, str):
        try:
            params = json.loads(params)
        except Exception:
            params = {}

    result_data = job.result_data or {}
    guias_list = []
    if isinstance(result_data, dict):
        guias_list = result_data.get("data", [])
    elif isinstance(result_data, list):
        guias_list = result_data

    if not guias_list:
        return (0, 0)

    # 1. Obter ou criar LoteConvenio (persiste id_lote de volta no job.params)
    id_lote = _resolve_op4_lote(db, job, params)
    job.params = params

    # 2. Inserir itens (idempotente por detalheId) — reuso do upsert de chunks
    return _upsert_op4_guias(db, job, guias_list, synced_counts, id_lote)





import json
import os
import re

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from database import get_db
from models import LoteConvenio, FaturamentoLote, Job, Carteirinha, LoteAgendamentoItem, BaseGuia, CorpoClinico, Procedimento, UserConvenio
from dependencies import get_current_user, get_allowed_convenio_ids
from typing import Optional, List
from pydantic import BaseModel
from datetime import date

router = APIRouter(
    prefix="/lotes",
    tags=["lotes"]
)

class CreateLoteRequest(BaseModel):
    id_convenio: int
    cod_prestador: str
    data_fim: date
    data_inicio: Optional[date] = None  # strategies de período (Unimed); mensal_fixo deriva sozinho

class CancelLoteRequest(BaseModel):
    cod_prestador: str

@router.get("/")
def list_lotes(
    id_convenio: Optional[int] = None,
    status: Optional[str] = None,
    limit: int = 50,
    skip: int = 0,
    db: Session = Depends(get_db),
    current_user = Depends(get_current_user)
):
    allowed_ids = get_allowed_convenio_ids(current_user)
    
    query = db.query(LoteConvenio)
    if not current_user.is_admin:
        query = query.filter(LoteConvenio.user_id == current_user.id)
    
    if id_convenio:
        if allowed_ids and id_convenio not in allowed_ids:
            raise HTTPException(status_code=403, detail="Sem permissão para este convênio.")
        query = query.filter(LoteConvenio.id_convenio == id_convenio)
    elif allowed_ids:
        query = query.filter(LoteConvenio.id_convenio.in_(allowed_ids))
        
    if status:
        query = query.filter(LoteConvenio.status == status)
        
    total = query.count()
    lotes = query.order_by(LoteConvenio.created_at.desc()).offset(skip).limit(limit).all()
    
    return {"data": lotes, "total": total}

@router.post("/")
def create_lote(
    request: CreateLoteRequest,
    db: Session = Depends(get_db),
    current_user = Depends(get_current_user)
):
    allowed_ids = get_allowed_convenio_ids(current_user)
    if allowed_ids and request.id_convenio not in allowed_ids:
        raise HTTPException(status_code=403, detail="Sem permissão para este convênio.")

    # Strategy de lote por convênio (plano lote_strategy): número (IPASGO,
    # comportamento atual) × período (Unimed Goiânia/Intercâmbio — OP4 filtra
    # exatamente o período do lote e vincula todos os itens do filtro).
    from services.lote_strategy import get_lote_strategy
    strategy = get_lote_strategy(db, request.id_convenio)
    return strategy.criar_lote(db, current_user, request)


@router.get("/form-config")
def lote_form_config(
    id_convenio: int,
    db: Session = Depends(get_db),
    current_user = Depends(get_current_user)
):
    """Configuração do formulário de criação de lote para o convênio
    (tipo de formato + auto-período quando mensal_fixo)."""
    allowed_ids = get_allowed_convenio_ids(current_user)
    if allowed_ids and id_convenio not in allowed_ids:
        raise HTTPException(status_code=403, detail="Sem permissão para este convênio.")

    from models import Convenio
    convenio = db.query(Convenio).filter(Convenio.id_convenio == id_convenio).first()
    if not convenio:
        raise HTTPException(status_code=404, detail="Convênio não encontrado.")

    from services.lote_strategy import get_lote_strategy
    strategy = get_lote_strategy(db, id_convenio)
    return strategy.form_config(db, convenio)

@router.post("/{id_lote}/cancelar")
def cancelar_lote(
    id_lote: int,
    request: CancelLoteRequest,
    db: Session = Depends(get_db),
    current_user = Depends(get_current_user)
):
    lote = db.query(LoteConvenio).filter(LoteConvenio.id_lote == id_lote).first()
    if not lote:
        raise HTTPException(status_code=404, detail="Lote não encontrado")

    if not current_user.is_admin and lote.user_id != current_user.id:
        raise HTTPException(status_code=403, detail="Sem permissão para este lote.")

    allowed_ids = get_allowed_convenio_ids(current_user)
    if allowed_ids and lote.id_convenio not in allowed_ids:
        raise HTTPException(status_code=403, detail="Sem permissão.")

    # Strategy de lote: períodos (Unimed, sem numero_lote) cancelam LOCALMENTE
    # (reversão de itens/conciliações, sem job no portal); números (IPASGO)
    # mantêm o fluxo OP14 via worker.
    from services.lote_strategy import get_lote_strategy
    strategy = get_lote_strategy(db, lote.id_convenio)
    cancelamento_local = bool(getattr(strategy, "cancelamento_local", False))

    if not cancelamento_local and not lote.numero_lote:
        raise HTTPException(status_code=400, detail="Lote ainda não possui numero_lote gerado (ainda processando?)")

    lote.status = "Cancelado" if cancelamento_local else "Cancelando"

    # Block operations on dependent items + reverse conciliation
    items = db.query(FaturamentoLote).filter(FaturamentoLote.id_lote == lote.id_lote).all()
    for item in items:
        # Se tinha agendamento vinculado, desfazer conciliação
        if item.agendamento_id:
            # Buscar o item do lote de agendamento vinculado e resetar
            lote_ag_items = db.query(LoteAgendamentoItem).filter(
                LoteAgendamentoItem.id_faturamento_lote == item.id
            ).all()
            for lai in lote_ag_items:
                lai.status_conciliacao = "Não Conciliado"
                lai.id_faturamento_lote = None
            item.agendamento_id = None
        item.StatusConciliacao = "bloqueado"

    if cancelamento_local:
        db.commit()
        return {"message": "Lote cancelado localmente. Itens bloqueados e conciliações revertidas."}

    import json
    new_job = Job(
        id_convenio=lote.id_convenio,
        rotina="14", # OP14_cancelar_lote
        status="pending",
        params=json.dumps({
            "cod_prestador": request.cod_prestador,
            "numero_lote": lote.numero_lote,
            "id_lote_interno": lote.id_lote
        }),
        user_id=current_user.id
    )
    db.add(new_job)
    db.commit()

    return {"message": "Cancelamento solicitado. Itens bloqueados."}

@router.get("/{id_lote}")
def get_lote_detalhe(
    id_lote: int,
    db: Session = Depends(get_db),
    current_user = Depends(get_current_user)
):
    lote = db.query(LoteConvenio).filter(LoteConvenio.id_lote == id_lote).first()
    if not lote:
        raise HTTPException(status_code=404, detail="Lote não encontrado")
    if not current_user.is_admin and lote.user_id != current_user.id:
        raise HTTPException(status_code=403, detail="Sem permissão para este lote.")
    allowed_ids = get_allowed_convenio_ids(current_user)
    if allowed_ids and lote.id_convenio not in allowed_ids:
        raise HTTPException(status_code=403, detail="Sem permissão.")
    return lote


@router.get("/{id_lote}/faturamentos")
def list_faturamentos_por_lote(
    id_lote: int,
    limit: int = 100,
    skip: int = 0,
    db: Session = Depends(get_db),
    current_user = Depends(get_current_user)
):
    lote = db.query(LoteConvenio).filter(LoteConvenio.id_lote == id_lote).first()
    if not lote:
        raise HTTPException(status_code=404, detail="Lote não encontrado")
        
    if not current_user.is_admin and lote.user_id != current_user.id:
        raise HTTPException(status_code=403, detail="Sem permissão para este lote.")
        
    allowed_ids = get_allowed_convenio_ids(current_user)
    if allowed_ids and lote.id_convenio not in allowed_ids:
        raise HTTPException(status_code=403, detail="Sem permissão.")
        
    if not lote.id_lote:
        return {"data": [], "total": 0}
    
    from sqlalchemy.orm import aliased
    from models import AreaAtuacao
    from services.amil_faturamento_service import codigo_amil_para_cbo
    prof = aliased(CorpoClinico)

    query = (
        db.query(
            FaturamentoLote,
            prof.codigo_amil.label("profissional_codigo_amil"),
            prof.CBO.label("profissional_cbo_padrao"),
            prof.codigo_amil_por_cbo.label("profissional_codigo_amil_por_cbo"),
        )
        .outerjoin(prof, FaturamentoLote.id_corpo_clinico == prof.id)
        .filter(FaturamentoLote.id_lote == lote.id_lote)
    )
    if not current_user.is_admin:
        query = query.filter(FaturamentoLote.user_id == current_user.id)

    total = query.count()
    rows = query.order_by(FaturamentoLote.created_at.desc()).offset(skip).limit(limit).all()

    # Batch lookup de carteirinhas em 1 única query (evita N+1 / correlated subquery)
    cart_map = {}
    guia_terapia_map = {}
    proc_fat_map = {}
    proc_cbo_map = {}
    if rows:
        uid_filter = lote.user_id if lote.user_id is not None else current_user.id
        carts = db.query(Carteirinha.codigo_beneficiario, Carteirinha.carteirinha, Carteirinha.paciente).filter(
            Carteirinha.id_convenio == lote.id_convenio,
            Carteirinha.user_id == uid_filter,
            Carteirinha.paciente.isnot(None),
            Carteirinha.paciente != "",
        ).all()
        for cod_b, num_c, pac in carts:
            for key_raw in (cod_b, num_c):
                k = str(key_raw or "").strip()
                if k:
                    cart_map.setdefault(k, pac)
                    k_trim = k.lstrip("0")
                    if k_trim:
                        cart_map.setdefault(k_trim, pac)

        if lote.id_convenio == 9:
            guias_nums = list({str(fat.Guia).strip() for fat, _, _, _ in rows if fat.Guia})
            if guias_nums:
                q_bg = db.query(BaseGuia.guia, BaseGuia.codigo_terapia).filter(
                    BaseGuia.id_convenio == 9,
                    BaseGuia.guia.in_(guias_nums),
                )
                if lote.user_id is not None:
                    q_bg = q_bg.filter(BaseGuia.user_id == lote.user_id)
                for g, ter in q_bg.all():
                    if g and ter and str(g).strip() not in guia_terapia_map:
                        guia_terapia_map[str(g).strip()] = str(ter).strip()
            for cod_p, fat_c, area_cbo in (
                db.query(Procedimento.codigo_procedimento, Procedimento.faturamento, AreaAtuacao.cbo)
                .outerjoin(AreaAtuacao, Procedimento.id_area == AreaAtuacao.id_area)
                .filter(Procedimento.id_convenio == 9)
                .all()
            ):
                if cod_p:
                    ck = str(cod_p).strip()
                    proc_fat_map[ck] = (str(fat_c).strip() if fat_c else "")
                    if area_cbo:
                        cbo_limpo = str(area_cbo).strip()
                        # Fonoaudiologia na tabela areas_atuacao usa 223910, mas portal AMIL usa 223810
                        proc_cbo_map[ck] = "223810" if cbo_limpo == "223910" else cbo_limpo

    data = []
    for fat, prof_cod_amil, prof_cbo_padrao, prof_por_cbo in rows:
        dic = {c.name: getattr(fat, c.name) for c in fat.__table__.columns}
        cod_b = str(dic.get("CodigoBeneficiario") or "").strip()
        nome_ben = cart_map.get(cod_b) or (cart_map.get(cod_b.lstrip("0")) if cod_b else None)
        meta_dict = fat.portal_meta if isinstance(fat.portal_meta, dict) else {}
        meta_benef = meta_dict.get("beneficiario")
        item_cbo = str(meta_dict.get("cbo") or prof_cbo_padrao or "").strip() or None
        dic["nome_beneficiario"] = nome_ben or meta_benef or cod_b
        dic["profissional_cbo"] = item_cbo
        dic["profissional_codigo_amil"] = codigo_amil_para_cbo(prof_cod_amil, prof_por_cbo, item_cbo)
        if lote.id_convenio == 9:
            cod_aut = guia_terapia_map.get(str(dic.get("Guia") or "").strip())
            dic["codigo_autorizacao"] = cod_aut
            dic["codigo_faturamento_tabela"] = proc_fat_map.get(cod_aut) if cod_aut else None
            dic["codigo_autorizacao_cbo"] = proc_cbo_map.get(cod_aut) if cod_aut else None
        data.append(dic)
    
    return {"data": data, "total": total}

class ProtocoloLoteRequest(BaseModel):
    protocolo: str

@router.put("/{id_lote}/protocolo")
def update_lote_protocolo(
    id_lote: int,
    request: ProtocoloLoteRequest,
    db: Session = Depends(get_db),
    current_user = Depends(get_current_user)
):
    """Grava o protocolo/capa do lote no portal (ex.: ConferenciaFaturamento IPASGO)."""
    protocolo = request.protocolo.strip()
    if not protocolo or not protocolo.isdigit():
        raise HTTPException(status_code=400, detail="Informe o protocolo numérico do lote no portal.")

    lote = db.query(LoteConvenio).filter(LoteConvenio.id_lote == id_lote).first()
    if not lote:
        raise HTTPException(status_code=404, detail="Lote não encontrado.")
    if not current_user.is_admin and lote.user_id != current_user.id:
        raise HTTPException(status_code=403, detail="Sem permissão para este lote.")

    lote.protocolo = protocolo
    db.commit()
    return {"id_lote": lote.id_lote, "protocolo": lote.protocolo}


# ══════════════ Anexos por guia (OP19 — ConferenciaFaturamento IPASGO) ══════════════
# PDFs nomeados "...<senha11>.pdf" (ex.: rhaviluizgoncalvesdacruz24768401331.pdf):
# a senha tem 11 dígitos e a guia são exatamente os 8 primeiros dígitos.

ANEXO_MAX_BYTES = 5 * 1024 * 1024  # mesmo limite do fluxo de autorização (op1)
_ANEXO_SENHA_RE = re.compile(r"(?<!\d)(\d{11})\.pdf$", re.IGNORECASE)
# Expansão de pastas: o usuário cola a pasta do MÊS (ex. IPASGO-NOVEMBRO), cujo
# nível só tem subpastas (UNIFICADO, "… - Copia") — descemos até a 1ª camada com
# PDFs. Pastas do sistema ($RECYCLE.BIN do drive G:) e temporárias (~$) ficam de fora.
ANEXO_EXPANSAO_PROFUNDIDADE = 3
ANEXO_EXPANSAO_MAX_ARQUIVOS = 2000
_PASTA_OCULTA_RE = re.compile(r"^(\$|~\$)", re.IGNORECASE)


def _parse_anexo_filename(nome):
    """Retorna (senha, guia) do nome do arquivo, ou (None, None) se inválido."""
    match = _ANEXO_SENHA_RE.search(nome or "")
    if not match:
        return None, None
    senha = match.group(1)
    return senha, senha[:8]


def _listar_pdfs_nivel(pasta):
    """(pdfs_ordenados, subpastas_ordenadas, ignorados) de um nível de pasta.

    Subpastas válidas não contam como ignoradas (são candidatas à descida);
    pastas ocultas/sistema e arquivos não-PDF contam.
    """
    pdfs, subpastas, ignorados = [], [], 0
    with os.scandir(pasta) as it:
        itens = list(it)
    for e in itens:
        if e.is_file():
            if e.name.lower().endswith(".pdf"):
                pdfs.append(e.path)
            else:
                ignorados += 1
        elif e.is_dir() and not _PASTA_OCULTA_RE.match(e.name):
            subpastas.append(e.path)
        else:
            ignorados += 1
    return sorted(pdfs), sorted(subpastas), ignorados


def _expandir_caminhos_anexos(caminhos):
    """
    Expande as entradas fornecidas: PASTA -> PDFs do nível; se o nível não tem
    nenhum PDF (pasta do mês com só subpastas), desce 1 nível por vez até a
    1ª camada com PDFs (máx. ANEXO_EXPANSAO_PROFUNDIDADE); arquivo -> ele
    mesmo. Retorna (arquivos, resumo, ignorados).

    Cópias do mesmo PDF em pastas irmãs ("… - Copia" espelha a UNIFICADO)
    são colapsadas por senha: 1 anexo por guia — sem isso, colar a pasta do
    mês criaria 2 jobs por guia (cópia + original).
    """
    arquivos, resumo, ignorados = [], [], 0
    senhas_vistas, truncado = set(), False
    for entrada in caminhos:
        entrada = str(entrada or "").strip().strip('"').strip()
        if not entrada:
            continue
        entrada = os.path.normpath(entrada)
        if os.path.isdir(entrada):
            pdfs, subpastas, ign = _listar_pdfs_nivel(entrada)
            ignorados += ign
            nivel = 0
            # Nível sem PDFs: desce (BFS) até achar PDFs ou esbarrar no limite
            while not pdfs and subpastas and nivel < ANEXO_EXPANSAO_PROFUNDIDADE:
                nivel += 1
                prox_pdfs, prox_subpastas = [], []
                for sp in subpastas:
                    sp_pdfs, sp_sub, sp_ign = _listar_pdfs_nivel(sp)
                    prox_pdfs.extend(sp_pdfs)
                    prox_subpastas.extend(sp_sub)
                    ignorados += sp_ign
                pdfs, subpastas = sorted(prox_pdfs), prox_subpastas
            # Subpastas do nível onde paramos não são varridas -> ignoradas
            if pdfs and subpastas:
                ignorados += len(subpastas)
            duplicados, unicos = 0, []
            for c in pdfs:
                m = _ANEXO_SENHA_RE.search(os.path.basename(c))
                chave = m.group(1) if m else c.lower()
                if chave in senhas_vistas:
                    duplicados += 1
                    continue
                senhas_vistas.add(chave)
                if len(arquivos) + len(unicos) >= ANEXO_EXPANSAO_MAX_ARQUIVOS:
                    truncado = True
                    break
                unicos.append(c)
            arquivos.extend(unicos)
            resumo.append({
                "entrada": entrada,
                "arquivos": len(unicos),
                "subnivel": nivel or None,
                "duplicados": duplicados,
            })
            if truncado:
                resumo[-1]["truncado"] = True
                break
        else:
            arquivos.append(entrada)
            resumo.append({"entrada": entrada, "arquivos": 1, "subnivel": None, "duplicados": 0})
    # Deduplica preservando a ordem (pasta + arquivo avulso repetido)
    arquivos = list(dict.fromkeys(arquivos))
    return arquivos, resumo, ignorados


def _analisar_caminho_anexo(db: Session, lote: LoteConvenio, caminho: str) -> dict:
    """Valida 1 caminho de anexo: nome (senha/guia), arquivo, guia no lote."""
    caminho = str(caminho or "").strip().strip('"')
    nome = os.path.basename(caminho)
    senha, guia = _parse_anexo_filename(nome)

    resultado = {"caminho": caminho, "arquivo": nome, "senha": senha, "guia": guia,
                 "valido": False, "motivo": None}

    if not caminho:
        resultado["motivo"] = "Caminho vazio."
        return resultado
    if os.path.isdir(caminho):
        resultado["motivo"] = "Caminho é uma pasta (esperado um PDF)."
        return resultado
    if senha is None:
        resultado["motivo"] = "Nome não termina com <senha11 dígitos>.pdf"
        return resultado
    if not os.path.isfile(caminho):
        resultado["motivo"] = "Arquivo não encontrado (o worker roda na mesma máquina dos PDFs)."
        return resultado
    if not nome.lower().endswith(".pdf"):
        resultado["motivo"] = "Somente PDF."
        return resultado
    tamanho = os.path.getsize(caminho)
    if tamanho == 0:
        resultado["motivo"] = "Arquivo vazio."
        return resultado
    if tamanho > ANEXO_MAX_BYTES:
        resultado["motivo"] = f"Arquivo de {tamanho/1024/1024:.1f}MB (limite 5MB)."
        return resultado

    no_lote = db.query(FaturamentoLote.id).filter(
        FaturamentoLote.id_lote == lote.id_lote,
        FaturamentoLote.Guia == guia,
    ).first()
    if not no_lote:
        resultado["motivo"] = f"Guia {guia} não pertence ao lote."
        return resultado

    # Guia fora do prazo: itens expirados não aceitam ação no portal. Regra de
    # negócio: se a guia tem ao menos 1 item Aceito ('A'), o anexo é PERMITIDO
    # (serve aos itens faturáveis) — se o portal recusar, a OP19 classifica
    # como PermanentError (1 tentativa, sem cascata/retry). Bloqueia apenas
    # quando há item 'F' e NENHUM 'A' (anexo sem propósito, portal recusa).
    # (lote 106616 / guia 25473630: 2 itens 'A' + 4 'F')
    statuses = {
        s for (s,) in db.query(FaturamentoLote.status_conferencia).filter(
            FaturamentoLote.id_lote == lote.id_lote,
            FaturamentoLote.Guia == guia,
        ).all()
    }
    if "F" in statuses and "A" not in statuses:
        resultado["motivo"] = (
            f"Guia {guia} com prazo de faturamento expirado no portal e "
            "nenhum item aceito — o portal não aceita anexos nesta guia."
        )
        return resultado

    # Consistência senha↔guia na base (aviso, não bloqueia: a guia do lote é a âncora)
    bg = db.query(BaseGuia.guia).filter(BaseGuia.senha == senha, BaseGuia.id_convenio == 6).first()
    if bg and bg[0] and bg[0].lstrip("0") != guia.lstrip("0"):
        resultado["motivo"] = f"Senha {senha} pertence à guia {bg[0]} na base (arquivo nomeado errado?)."
        return resultado

    resultado["valido"] = True
    return resultado


class AnexosLoteRequest(BaseModel):
    caminhos: List[str]


@router.post("/{id_lote}/anexos/analisar")
def analisar_anexos_lote(
    id_lote: int,
    request: AnexosLoteRequest,
    db: Session = Depends(get_db),
    current_user = Depends(get_current_user)
):
    """Pré-visualiza o parse/validação dos caminhos de anexo (sem criar jobs).

    Aceita PASTAS (expande para os .pdf do nível; se o nível não tiver PDFs,
    desce até ANEXO_EXPANSAO_PROFUNDIDADE subpastas) e/ou arquivos avulsos.
    """
    lote = db.query(LoteConvenio).filter(LoteConvenio.id_lote == id_lote).first()
    if not lote:
        raise HTTPException(status_code=404, detail="Lote não encontrado.")
    if not current_user.is_admin and lote.user_id != current_user.id:
        raise HTTPException(status_code=403, detail="Sem permissão para este lote.")

    arquivos, resumo, ignorados = _expandir_caminhos_anexos(request.caminhos)
    if not arquivos:
        raise HTTPException(
            status_code=400,
            detail=(
                "Nenhum PDF encontrado nas entradas informadas: a pasta existe, "
                f"mas não tem PDFs (nem em até {ANEXO_EXPANSAO_PROFUNDIDADE} subníveis). "
                "Cole o caminho da pasta que contém os PDFs."
            ),
        )
    data = [_analisar_caminho_anexo(db, lote, c) for c in arquivos]
    return {
        "data": data,
        "validos": sum(1 for d in data if d["valido"]),
        "expansao": resumo,
        "ignorados_nao_pdf": ignorados,
    }


@router.post("/{id_lote}/anexos")
def criar_jobs_anexos_lote(
    id_lote: int,
    request: AnexosLoteRequest,
    db: Session = Depends(get_db),
    current_user = Depends(get_current_user)
):
    """Cria 1 job OP19 (upload do PDF) por caminho válido. Exige protocolo no lote."""
    lote = db.query(LoteConvenio).filter(LoteConvenio.id_lote == id_lote).first()
    if not lote:
        raise HTTPException(status_code=404, detail="Lote não encontrado.")
    if not current_user.is_admin and lote.user_id != current_user.id:
        raise HTTPException(status_code=403, detail="Sem permissão para este lote.")

    protocolo = (lote.protocolo or "").strip()
    if not protocolo:
        raise HTTPException(
            status_code=400,
            detail="Lote sem protocolo informado. Grave o protocolo (capa) antes de anexar arquivos.",
        )

    # Pasta -> PDFs (descendo subpastas se o nível não tiver nenhum); cada PDF vira 1 job
    arquivos, _resumo, _ignorados = _expandir_caminhos_anexos(request.caminhos)
    if not arquivos:
        raise HTTPException(
            status_code=400,
            detail=(
                "Nenhum PDF encontrado nas entradas informadas: a pasta existe, "
                f"mas não tem PDFs (nem em até {ANEXO_EXPANSAO_PROFUNDIDADE} subníveis). "
                "Cole o caminho da pasta que contém os PDFs."
            ),
        )

    validos, rejeitados = [], []
    for caminho in arquivos:
        analise = _analisar_caminho_anexo(db, lote, caminho)
        if analise["valido"]:
            validos.append(analise)
        else:
            rejeitados.append({"arquivo": analise["arquivo"], "motivo": analise["motivo"]})

    # Se havia job OP19 anterior preso em pending/processing para o mesmo arquivo+protocolo,
    # cancela o antigo (evita travar reenvio quando um job anterior falhou/foi interrompido)
    caminhos_novos = {os.path.normpath(a["caminho"]) for a in validos}
    if caminhos_novos:
        pendentes = db.query(Job).filter(
            Job.rotina.in_(["19", "op19_anexar_arquivo_guia"]),
            Job.status.in_(["pending", "running", "processing"]),
        ).all()
        for j_antigo in pendentes:
            try:
                p_raw = j_antigo.params
                p_dict = json.loads(p_raw) if isinstance(p_raw, str) else (p_raw or {})
                if (
                    str(p_dict.get("protocolo") or "").strip() == protocolo
                    and os.path.normpath(str(p_dict.get("caminho_arquivo") or "")) in caminhos_novos
                ):
                    j_antigo.status = "error"
                    j_antigo.error_message = "Substituído por novo envio de anexo (OP19)."
                    j_antigo.locked_by = None
                    j_antigo.attempts = j_antigo.max_attempts or 3
            except Exception:
                pass

    for anexo in validos:
        db.add(Job(
            carteirinha_id=None,
            id_convenio=6,
            rotina="19",  # OP19: AnexarArquivoGuia (ConferenciaFaturamento)
            params=json.dumps({
                "protocolo": protocolo,
                "numeroGuiaOperadora": anexo["guia"],
                "senha_guia": anexo["senha"],
                "caminho_arquivo": anexo["caminho"],
                "nome_arquivo": anexo["arquivo"],
            }),
            status="pending",
            user_id=lote.user_id or current_user.id,
        ))
    db.commit()

    return {"criados": len(validos), "rejeitados": rejeitados}


class ReprocessarAnexosRequest(BaseModel):
    job_ids: Optional[List[int]] = None


@router.get("/{id_lote}/anexos/status")
def status_anexos_lote(
    id_lote: int,
    db: Session = Depends(get_db),
    current_user = Depends(get_current_user)
):
    """Consulta o status consolidado de envio de anexos (OP19) deste lote."""
    from services.worker_service import sync_and_abort_op19_jobs, is_bloqueio_ipasgo, is_instabilidade_portal, e_cascata_op19
    sync_and_abort_op19_jobs(db)
    lote = db.query(LoteConvenio).filter(LoteConvenio.id_lote == id_lote).first()
    if not lote:
        raise HTTPException(status_code=404, detail="Lote não encontrado.")
    if not current_user.is_admin and lote.user_id != current_user.id:
        raise HTTPException(status_code=403, detail="Sem permissão para este lote.")

    protocolo = str(lote.protocolo or "").strip()
    if not protocolo:
        return {
            "total": 0, "concluidos": 0, "processando": 0, "pendentes": 0,
            "erros": 0, "abortados": 0, "bloqueio_detectado": False,
            "sessao_rejeitada_detectada": False, "itens": []
        }

    jobs_query = db.query(Job).filter(
        Job.rotina.in_(["19", "op19_anexar_arquivo_guia"]),
        Job.id_convenio == 6
    )
    if not current_user.is_admin:
        jobs_query = jobs_query.filter(Job.user_id == current_user.id)

    todos_jobs = jobs_query.order_by(Job.id.desc()).all()

    itens = []
    concluidos = 0
    processando = 0
    pendentes = 0
    erros = 0
    abortados = 0
    bloqueio_detectado = False
    sessao_rejeitada_detectada = False

    for j in todos_jobs:
        p_raw = j.params
        p = json.loads(p_raw) if isinstance(p_raw, str) else (p_raw or {})
        if str(p.get("protocolo") or "").strip() != protocolo:
            continue

        attempts = j.attempts or 0
        max_attempts = j.max_attempts or 3
        err_msg = str(j.error_message or "")

        # Só classifica como bloqueio/sessão job que de fato FALHOU contra o
        # portal. Jobs reprocessados com sucesso carregavam error_message
        # residual, e mensagens de cascata ("não foi tentado") traziam a palavra
        # "bloqueio" sem ter havido bloqueio — ambos mantinham o banner ativo.
        is_block = False
        is_sessao = False
        if j.status == "error" and not e_cascata_op19(err_msg):
            is_block = is_bloqueio_ipasgo(err_msg)
            is_sessao = not is_block and is_instabilidade_portal(err_msg)
            if is_block:
                bloqueio_detectado = True
            elif is_sessao:
                sessao_rejeitada_detectada = True

        is_aborted = (j.status == "error" and (attempts >= max_attempts or "abortad" in err_msg.lower() or is_block or is_sessao))

        if j.status == "success":
            concluidos += 1
        elif j.status in ("running", "processing"):
            processando += 1
        elif j.status == "pending":
            pendentes += 1
        elif j.status == "error":
            erros += 1
            if is_aborted:
                abortados += 1

        itens.append({
            "id": j.id,
            "guia": p.get("numeroGuiaOperadora") or p.get("guia"),
            "senha": p.get("senha_guia") or p.get("senha"),
            "arquivo": p.get("nome_arquivo") or (os.path.basename(str(p.get("caminho_arquivo") or "")) if p.get("caminho_arquivo") else "-"),
            "caminho": p.get("caminho_arquivo"),
            "status": j.status,
            "attempts": attempts,
            "max_attempts": max_attempts,
            "error_message": err_msg,
            "is_abortado": is_aborted,
            "bloqueio": is_block,
            "sessao_rejeitada": is_sessao,
            "created_at": j.created_at.isoformat() if j.created_at else None,
            "updated_at": j.updated_at.isoformat() if j.updated_at else None,
        })

    return {
        "total": len(itens),
        "concluidos": concluidos,
        "processando": processando,
        "pendentes": pendentes,
        "erros": erros,
        "abortados": abortados,
        "bloqueio_detectado": bloqueio_detectado,
        "sessao_rejeitada_detectada": sessao_rejeitada_detectada,
        "itens": itens
    }


@router.post("/{id_lote}/anexos/reprocessar")
def reprocessar_anexos_lote(
    id_lote: int,
    request: Optional[ReprocessarAnexosRequest] = None,
    db: Session = Depends(get_db),
    current_user = Depends(get_current_user)
):
    """Reenvia para a fila (status='pending', attempts=0) os anexos pendentes ou abortados."""
    lote = db.query(LoteConvenio).filter(LoteConvenio.id_lote == id_lote).first()
    if not lote:
        raise HTTPException(status_code=404, detail="Lote não encontrado.")
    if not current_user.is_admin and lote.user_id != current_user.id:
        raise HTTPException(status_code=403, detail="Sem permissão para este lote.")

    protocolo = str(lote.protocolo or "").strip()
    if not protocolo:
        raise HTTPException(status_code=400, detail="Lote sem protocolo.")

    query = db.query(Job).filter(
        Job.rotina.in_(["19", "op19_anexar_arquivo_guia"]),
        Job.id_convenio == 6
    )
    if not current_user.is_admin:
        query = query.filter(Job.user_id == current_user.id)

    specified_ids = set(request.job_ids) if request and request.job_ids else None

    # Erros permanentes (guia fora do prazo etc.) nunca têm sucesso — reenviar
    # só recria o loop de falha. Ficam em error para ciência do usuário.
    from services.worker_service import e_erro_permanente

    candidate_jobs = query.all()
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc)
    reprocessados = 0
    ignorados_permanentes = 0

    for j in candidate_jobs:
        p_raw = j.params
        p = json.loads(p_raw) if isinstance(p_raw, str) else (p_raw or {})
        if str(p.get("protocolo") or "").strip() != protocolo:
            continue
        if specified_ids is not None and j.id not in specified_ids:
            if j.status == "error" and j.error_message and not str(j.error_message).lower().startswith("abortado -"):
                j.error_message = f"Abortado - {j.error_message}"[:1000]
            continue
        # Não reprocessa o que já teve sucesso a menos que seja explicitamente pedido por job_ids
        if j.status == "success" and not specified_ids:
            continue
        # Erros permanentes (guia fora do prazo sem item aceito etc.) ficam de
        # fora do reprocesso em MASSA — reenviar só recria a falha. Com job_ids
        # explícitos o usuário decide: reprocessa mesmo assim (a OP19 tenta 1x
        # e falha como PermanentError, sem cascata e sem loop).
        if e_erro_permanente(str(j.error_message or "")) and not specified_ids:
            ignorados_permanentes += 1
            continue

        j.status = "pending"
        j.attempts = 0
        j.locked_by = None
        j.error_message = None
        j.updated_at = now
        reprocessados += 1

    db.commit()
    try:
        from cache import cache
        cache.clear()
    except Exception:
        pass
    msg = f"{reprocessados} job(s) de anexo reenviados para a fila."
    if ignorados_permanentes:
        msg += (f" {ignorados_permanentes} job(s) ignorado(s): erro permanente "
                "(guia fora do prazo no portal — reenvio não terá sucesso).")
    return {"message": msg, "reprocessados": reprocessados, "ignorados_permanentes": ignorados_permanentes}


@router.post("/{id_lote}/anexos/abortar")
def abortar_anexos_lote(
    id_lote: int,
    db: Session = Depends(get_db),
    current_user = Depends(get_current_user)
):
    """Aborta manualmente os jobs de anexo pendentes ou em processamento do lote (ex.: IPASGO bloqueado)."""
    lote = db.query(LoteConvenio).filter(LoteConvenio.id_lote == id_lote).first()
    if not lote:
        raise HTTPException(status_code=404, detail="Lote não encontrado.")
    if not current_user.is_admin and lote.user_id != current_user.id:
        raise HTTPException(status_code=403, detail="Sem permissão para este lote.")

    protocolo = str(lote.protocolo or "").strip()
    if not protocolo:
        raise HTTPException(status_code=400, detail="Lote sem protocolo.")

    query = db.query(Job).filter(
        Job.rotina.in_(["19", "op19_anexar_arquivo_guia"]),
        Job.id_convenio == 6,
        Job.status.in_(["pending", "processing", "running", "error"])
    )
    if not current_user.is_admin:
        query = query.filter(Job.user_id == current_user.id)

    candidate_jobs = query.all()
    from datetime import datetime, timezone
    from models import Worker
    now = datetime.now(timezone.utc)
    abortados = 0
    aborted_ids = []

    for j in candidate_jobs:
        p_raw = j.params
        p = json.loads(p_raw) if isinstance(p_raw, str) else (p_raw or {})
        if str(p.get("protocolo") or "").strip() != protocolo:
            continue
        aborted_ids.append(j.id)
        if j.status in ("pending", "processing", "running") or (j.attempts or 0) < 3:
            j.status = "error"
            j.error_message = "Abortado manualmente (bloqueio do IPASGO). Pendente para reprocessamento posterior."
            j.locked_by = None
            j.attempts = max(3, j.attempts or 0)
            j.updated_at = now
            abortados += 1

    if aborted_ids:
        busy_workers = db.query(Worker).filter(Worker.current_job_id.in_(aborted_ids)).all()
        for w in busy_workers:
            w.status = "idle"
            w.current_job_id = None
            w.command = "restart"

    db.commit()
    try:
        from cache import cache
        cache.clear()
    except Exception:
        pass
    return {"message": f"{abortados} job(s) de anexo abortados. Ficaram pendentes para reprocessamento.", "abortados": abortados}


_HORA_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")


class UpdateLoteItemRequest(BaseModel):
    status_conferencia: Optional[int] = None
    auto_envio: Optional[bool] = False
    data_realizacao: Optional[str] = None
    hora_inicio: Optional[str] = None
    hora_fim: Optional[str] = None
    id_corpo_clinico: Optional[int] = None
    cbo: Optional[str] = None
    cod_procedimento_fat: Optional[str] = None


class EnviarAmilLoteRequest(BaseModel):
    item_ids: Optional[List[int]] = None
    enviar_observacao: bool = True
    observacao_texto: Optional[str] = None


class AcaoLoteItensRequest(BaseModel):
    item_ids: List[int]
    status_conferencia: int
    auto_envio: bool = False


def _validar_hora_hhmm(valor: Optional[str], campo: str) -> Optional[str]:
    if valor is None:
        return None
    v = valor.strip()
    if not v:
        return None
    if not _HORA_RE.match(v):
        raise HTTPException(status_code=400, detail=f"Formato inválido para {campo}. Use HH:MM (00:00 a 23:59).")
    return v

@router.put("/itens/{id}")
def update_lote_item(
    id: int,
    request: UpdateLoteItemRequest,
    db: Session = Depends(get_db),
    current_user = Depends(get_current_user)
):
    item = db.query(FaturamentoLote).filter(FaturamentoLote.id == id).first()
    if not item:
        raise HTTPException(status_code=404, detail="Item de faturamento não encontrado.")
    if not current_user.is_admin and item.user_id != current_user.id:
        raise HTTPException(status_code=403, detail="Sem permissão para este item.")
        
    lote = db.query(LoteConvenio).filter(LoteConvenio.id_lote == item.id_lote).first()
    if not lote:
        raise HTTPException(status_code=404, detail="Lote associado não encontrado.")

    # Status ANTES de qualquer mutação: o espelhamento abaixo sobrescreveria
    # "I" por "A", e a guarda do auto_envio precisa enxergar o status original.
    status_letra_original = item.status_conferencia

    if request.data_realizacao is not None:
        try:
            item.dataRealizacao = date.fromisoformat(request.data_realizacao)
        except ValueError:
            raise HTTPException(status_code=400, detail="Formato de data inválido. Use AAAA-MM-DD.")

    editado_amil = False
    if request.hora_inicio is not None:
        item.hora_inicio = _validar_hora_hhmm(request.hora_inicio, "hora_inicio")
        editado_amil = True
    if request.hora_fim is not None:
        item.hora_fim = _validar_hora_hhmm(request.hora_fim, "hora_fim")
        editado_amil = True
    if item.hora_inicio and item.hora_fim and item.hora_fim <= item.hora_inicio:
        raise HTTPException(status_code=400, detail="hora_fim deve ser maior que hora_inicio.")

    if request.cod_procedimento_fat is not None:
        item.cod_procedimento_fat = request.cod_procedimento_fat.strip() or None
        editado_amil = True

    if request.id_corpo_clinico is not None:
        if request.id_corpo_clinico == 0:
            item.id_corpo_clinico = None
            item.profissional_nome = None
        else:
            q_prof = db.query(CorpoClinico).filter(CorpoClinico.id == request.id_corpo_clinico)
            if not current_user.is_admin:
                q_prof = q_prof.filter((CorpoClinico.user_id == current_user.id) | (CorpoClinico.user_id.is_(None)))
            prof_obj = q_prof.first()
            if not prof_obj:
                raise HTTPException(status_code=404, detail="Profissional não encontrado no Corpo Clínico.")
            item.id_corpo_clinico = prof_obj.id
            item.profissional_nome = prof_obj.nome
            if request.cbo is None and prof_obj.CBO:
                meta_tmp = dict(item.portal_meta or {}) if isinstance(item.portal_meta, dict) else {}
                meta_tmp["cbo"] = str(prof_obj.CBO).strip()
                item.portal_meta = meta_tmp
        editado_amil = True

    if request.cbo is not None:
        meta_tmp = dict(item.portal_meta or {}) if isinstance(item.portal_meta, dict) else {}
        cbo_val = request.cbo.strip()
        if cbo_val:
            meta_tmp["cbo"] = cbo_val
        else:
            meta_tmp.pop("cbo", None)
        item.portal_meta = meta_tmp
        editado_amil = True

    if editado_amil:
        meta = dict(item.portal_meta or {}) if isinstance(item.portal_meta, dict) else {}
        meta["editado_local"] = True
        item.portal_meta = meta
            
    if request.status_conferencia is not None:
        item.StatusConferencia = request.status_conferencia
        # Espelha o status legado (67/78/82) na letra do novo portal (A/P/R)
        item.status_conferencia = {67: "A", 78: "P", 82: "R"}.get(request.status_conferencia)

    # Auto envio ao portal (IPASGO): job OP18 no módulo ConferenciaFaturamento.
    # Item Inapto (sem data de realização) ou Fora do Prazo (guia expirada no
    # portal — "Nenhuma ação é permitida") não é enviável ao portal — conferido
    # pelo status ORIGINAL ("I"/"F" ou sem data), pois o espelhamento acima já
    # pode ter sobrescrito a letra para "A". A exceção ocorre antes do commit,
    # então nem o status nem o job são gravados.
    if request.auto_envio and lote.id_convenio == 6:
        if status_letra_original == "F":
            raise HTTPException(
                status_code=400,
                detail="Guia com prazo de faturamento expirado no portal — o portal não permite mais nenhuma ação neste item.",
            )
        if status_letra_original == "I" or (
            item.dataRealizacao is None and request.data_realizacao is None
        ):
            raise HTTPException(
                status_code=400,
                detail="Item Inapto (sem data de realização) não pode ser enviado ao portal.",
            )
        protocolo = (lote.protocolo or "").strip()
        if not protocolo:
            raise HTTPException(
                status_code=400,
                detail="Lote sem protocolo informado. Grave o protocolo (capa) do lote antes de enviar ao portal.",
            )
        import json
        status_portal = {67: "Aceito", 82: "Recusado", 78: "Pendente"}.get(
            item.StatusConferencia, "Aceito"
        )
        new_job = Job(
            carteirinha_id=None,
            id_convenio=6,
            rotina="18",  # OP18: ConferirItem + EditarDataRealizacao (novo portal)
            params=json.dumps({
                "protocolo": protocolo,
                "codigoPrestador": lote.cod_prestador,
                "idServico": item.detalheId,
                "idDetalhe": None,
                "status": status_portal,
                # Status antes do update otimista local: se o portal recusar a
                # conferência, o consumer da OP18 reverte para esta letra.
                "statusAnterior": status_letra_original,
                "dataRealizacao": item.dataRealizacao.strftime("%d/%m/%Y") if item.dataRealizacao else None,
            }),
            status="pending",
            user_id=current_user.id
        )
        db.add(new_job)

    db.commit()
    return {"message": "Item atualizado com sucesso."}


@router.post("/{id_lote}/itens/acao-lote")
def acao_em_massa_itens_lote(
    id_lote: int,
    request: AcaoLoteItensRequest,
    db: Session = Depends(get_db),
    current_user = Depends(get_current_user),
):
    """Atualiza status_conferencia (67=Conferido/Aceito, 82=Removido/Recusado,
    78=Pendente) e cria os jobs OP18 correspondentes em uma única transação,
    evitando centenas de commits sequenciais que sobrecarregam o banco."""
    if request.status_conferencia not in (67, 78, 82):
        raise HTTPException(status_code=400, detail="status_conferencia inválido. Use 67, 78 ou 82.")

    lote = db.query(LoteConvenio).filter(LoteConvenio.id_lote == id_lote).first()
    if not lote:
        raise HTTPException(status_code=404, detail="Lote não encontrado.")
    if not current_user.is_admin and lote.user_id != current_user.id:
        raise HTTPException(status_code=403, detail="Sem permissão para este lote.")

    ids_unicos = list(dict.fromkeys(int(i) for i in (request.item_ids or []) if i is not None))
    if not ids_unicos:
        return {
            "atualizados": 0,
            "jobs_criados": 0,
            "atualizados_ids": [],
            "ignorados_inaptos": 0,
            "ignorados_fora_prazo": 0,
        }

    protocolo = (lote.protocolo or "").strip()
    if request.auto_envio and lote.id_convenio == 6 and not protocolo:
        raise HTTPException(
            status_code=400,
            detail="Lote sem protocolo informado. Grave o protocolo (capa) do lote antes de enviar ao portal.",
        )

    q_itens = db.query(FaturamentoLote).filter(
        FaturamentoLote.id_lote == id_lote,
        FaturamentoLote.id.in_(ids_unicos),
    )
    if not current_user.is_admin:
        q_itens = q_itens.filter(FaturamentoLote.user_id == current_user.id)
    itens = q_itens.all()

    import json
    letra_nova = {67: "A", 78: "P", 82: "R"}[request.status_conferencia]
    status_portal = {67: "Aceito", 82: "Recusado", 78: "Pendente"}[request.status_conferencia]

    atualizados_ids = []
    new_jobs = []
    ignorados_inaptos = 0
    ignorados_fora_prazo = 0

    for item in itens:
        status_letra_original = item.status_conferencia
        if status_letra_original == "F":
            ignorados_fora_prazo += 1
            continue
        if status_letra_original == "I" or (
            request.auto_envio
            and lote.id_convenio == 6
            and request.status_conferencia == 67
            and item.dataRealizacao is None
        ):
            ignorados_inaptos += 1
            continue

        item.StatusConferencia = request.status_conferencia
        item.status_conferencia = letra_nova
        atualizados_ids.append(item.id)

        if request.auto_envio and lote.id_convenio == 6:
            new_jobs.append(Job(
                carteirinha_id=None,
                id_convenio=6,
                rotina="18",
                params=json.dumps({
                    "protocolo": protocolo,
                    "codigoPrestador": lote.cod_prestador,
                    "idServico": item.detalheId,
                    "idDetalhe": None,
                    "status": status_portal,
                    "statusAnterior": status_letra_original,
                    "dataRealizacao": item.dataRealizacao.strftime("%d/%m/%Y") if item.dataRealizacao else None,
                }),
                status="pending",
                user_id=current_user.id,
            ))

    if new_jobs:
        db.add_all(new_jobs)
    db.commit()

    return {
        "atualizados": len(atualizados_ids),
        "jobs_criados": len(new_jobs),
        "atualizados_ids": atualizados_ids,
        "ignorados_inaptos": ignorados_inaptos,
        "ignorados_fora_prazo": ignorados_fora_prazo,
    }


@router.post("/{id_lote}/importar-codigos-faturamento-amil")
def importar_codigos_faturamento_amil(
    id_lote: int,
    db: Session = Depends(get_db),
    current_user = Depends(get_current_user)
):
    """Aplica nos itens do lote AMIL o código de faturamento correspondente da guia
    via base_guias.codigo_terapia -> public.procedimentos.faturamento (id_convenio=9)."""
    lote = db.query(LoteConvenio).filter(LoteConvenio.id_lote == id_lote).first()
    if not lote or lote.id_convenio != 9:
        raise HTTPException(status_code=404, detail="Lote AMIL não encontrado.")
    if not current_user.is_admin and lote.user_id != current_user.id:
        raise HTTPException(status_code=403, detail="Sem permissão para este lote.")

    itens = db.query(FaturamentoLote).filter(FaturamentoLote.id_lote == id_lote).all()
    if not itens:
        return {"atualizados": 0, "sem_vinculo": 0, "message": "Lote sem itens."}

    # Mapa codigo_procedimento -> faturamento da tabela procedimentos (convênio 9)
    procs = db.query(Procedimento.codigo_procedimento, Procedimento.faturamento).filter(
        Procedimento.id_convenio == 9,
        Procedimento.faturamento.isnot(None),
        Procedimento.faturamento != "",
    ).all()
    proc_map = {str(cod).strip(): str(fat).strip() for cod, fat in procs if cod and fat}

    # Mapa guia (numeroPedido) -> codigo_terapia em base_guias
    guias_nums = list({str(it.Guia).strip() for it in itens if it.Guia})
    guia_terapia_map = {}
    if guias_nums:
        q_bg = db.query(BaseGuia.guia, BaseGuia.codigo_terapia).filter(
            BaseGuia.id_convenio == 9,
            BaseGuia.guia.in_(guias_nums),
        )
        if lote.user_id is not None:
            q_bg = q_bg.filter(BaseGuia.user_id == lote.user_id)
        for g, ter in q_bg.all():
            if g and ter and str(g).strip() not in guia_terapia_map:
                guia_terapia_map[str(g).strip()] = str(ter).strip()

    atualizados = 0
    sem_vinculo = 0
    for it in itens:
        ter = guia_terapia_map.get(str(it.Guia or "").strip())
        fat_code = proc_map.get(ter) if ter else None
        if fat_code:
            it.cod_procedimento_fat = fat_code
            meta = dict(it.portal_meta or {}) if isinstance(it.portal_meta, dict) else {}
            meta["editado_local"] = True
            it.portal_meta = meta
            atualizados += 1
        else:
            sem_vinculo += 1

    db.commit()
    return {
        "atualizados": atualizados,
        "sem_vinculo": sem_vinculo,
        "message": f"Códigos de faturamento aplicados em {atualizados} item(ns)"
                   + (f" ({sem_vinculo} sem vínculo em Base Guias/Procedimentos)." if sem_vinculo else "."),
    }


@router.post("/{id_lote}/enviar-amil")
def preparar_envio_amil_lote(
    id_lote: int,
    request: EnviarAmilLoteRequest,
    db: Session = Depends(get_db),
    current_user = Depends(get_current_user)
):
    """Valida os itens do lote AMIL e enfileira o job OP6 (op6_enviar_digitacao) no worker."""
    lote = db.query(LoteConvenio).filter(LoteConvenio.id_lote == id_lote).first()
    if not lote or lote.id_convenio != 9:
        raise HTTPException(status_code=404, detail="Lote AMIL não encontrado.")
    if not current_user.is_admin and lote.user_id != current_user.id:
        raise HTTPException(status_code=403, detail="Sem permissão para este lote.")

    q = db.query(FaturamentoLote).filter(FaturamentoLote.id_lote == id_lote)
    if request.item_ids:
        q = q.filter(FaturamentoLote.id.in_(request.item_ids))
    itens = q.all()
    if not itens:
        raise HTTPException(status_code=400, detail="Nenhum item selecionado para envio.")

    prof_ids = list({it.id_corpo_clinico for it in itens if it.id_corpo_clinico})
    prof_map = {}
    if prof_ids:
        for p in db.query(CorpoClinico).filter(CorpoClinico.id.in_(prof_ids)).all():
            prof_map[p.id] = p

    invalidos = []
    itens_payload = []
    from services.amil_faturamento_service import codigo_amil_para_cbo
    for it in itens:
        faltantes = []
        if not it.dataRealizacao:
            faltantes.append("dataRealizacao")
        if not it.hora_inicio:
            faltantes.append("hora_inicio")
        if not it.hora_fim:
            faltantes.append("hora_fim")
        if it.hora_inicio and it.hora_fim and it.hora_fim <= it.hora_inicio:
            faltantes.append("hora_fim_invalida (hora_fim <= hora_inicio)")
        prof = prof_map.get(it.id_corpo_clinico) if it.id_corpo_clinico else None
        if not prof:
            faltantes.append("profissional")
        if not (it.cod_procedimento_fat or "").strip():
            faltantes.append("cod_procedimento_fat")
        if faltantes:
            invalidos.append({"id": it.id, "guia": it.Guia, "faltantes": faltantes})
            continue

        meta = it.portal_meta if isinstance(it.portal_meta, dict) else {}
        # Multi-CBO: um código AMIL por CBO no portal — usa o par do CBO do
        # contexto do item (portal_meta.cbo) com fallback ao CBO da linha e
        # ao codigo_amil único.
        item_cbo = str(meta.get("cbo") or prof.CBO or "").strip()
        itens_payload.append({
            "id": it.id,
            "detalhe_id": it.detalheId,
            "codigo_guia": str(meta.get("codigo_guia") or it.detalheId),
            "guia": it.Guia,
            "senha": it.senha,
            "data_realizacao": it.dataRealizacao.isoformat(),
            "hora_inicio": it.hora_inicio,
            "hora_fim": it.hora_fim,
            "cod_procedimento_fat": it.cod_procedimento_fat.strip(),
            "profissional": {
                "nome": prof.nome,
                "cpf": prof.cpf,
                "cbo": item_cbo,
                "conselho": prof.conselho,
                "registro": prof.registro,
                "uf": prof.UF,
                "codigo_amil": codigo_amil_para_cbo(
                    prof.codigo_amil, prof.codigo_amil_por_cbo, item_cbo
                ),
                "grau_participacao": it.grau_participacao or 12,
            },
        })

    if invalidos:
        raise HTTPException(
            status_code=400,
            detail={
                "message": f"{len(invalidos)} item(ns) com campos obrigatórios incompletos antes do envio.",
                "invalidos": invalidos[:20],
            },
        )

    uid = lote.user_id or current_user.id
    uconv = db.query(UserConvenio).filter(
        UserConvenio.user_id == uid,
        UserConvenio.id_convenio == 9,
    ).first()
    if not uconv or not uconv.login or not uconv.senha_criptografada:
        raise HTTPException(status_code=400, detail="Credenciais da AMIL não configuradas para este usuário.")

    cod_prestador = (lote.cod_prestador or uconv.cod_prestador or "").strip()
    p_dict = {
        "id_lote_interno": id_lote,
        "cod_prestador": cod_prestador,
        "codigoPrestador": cod_prestador,
        "prestador": cod_prestador,
        "login": uconv.login,
        "senha_criptografada": uconv.senha_criptografada,
        "strict_session_affinity": True,
        "enviar_observacao": bool(request.enviar_observacao),
        "observacao_texto": (request.observacao_texto or "").strip() or None,
        "webhook_url": os.getenv("MY_WEBHOOK_URL", "http://localhost:8000/api/jobs/webhook"),
        "itens": itens_payload,
    }

    from services.job_service import _send_jobs_to_worker
    _send_jobs_to_worker([{
        "carteirinha_id": None,
        "id_convenio": 9,
        "user_id": uid,
        "rotina": "op6_enviar_digitacao",
        "priority": 0,
        "params": p_dict,
        "max_attempts": 3,
    }], db=db)

    return {
        "status": "queued",
        "id_lote": id_lote,
        "aptos_count": len(itens_payload),
        "message": f"Job OP6 criado para enviar {len(itens_payload)} item(ns) ao portal AMIL.",
    }

"""
Serviço de consumo e preparação de faturamento da AMIL (convênio 9).

- OP5 (op5_importar_faturamento): upsert de guias NAO_DIGITADO/DIGITADO e
  detalhes SADT em public.faturamento_lotes vinculados a LoteConvenio por período,
  com auto-vínculo/criação de profissionais em public.corpo_clinico (codigo_amil).
"""
import json
from datetime import datetime, date, timezone
from typing import Optional

from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from models import (
    BaseGuia,
    CorpoClinico,
    CorpoClinicoConvenio,
    FaturamentoLote,
    LoteConvenio,
    Procedimento,
)

SITUACAO_PARA_CONFERENCIA = {
    "NAO_DIGITADO": ("P", 78),
    "DIGITADO": ("A", 67),
    "ENVIADO": ("A", 67),
    "CANCELADO": ("R", 82),
}


def _para_data(valor) -> Optional[date]:
    if valor is None or isinstance(valor, date):
        return valor
    try:
        return datetime.strptime(str(valor)[:10], "%Y-%m-%d").date()
    except ValueError:
        return None


def _parse_params(job) -> dict:
    params = job.params
    if isinstance(params, str):
        try:
            return json.loads(params)
        except Exception:
            return {}
    return params or {}


def _desempacotar_resultado(res_data):
    if isinstance(res_data, dict) and isinstance(res_data.get("data"), dict):
        inner = res_data["data"]
        if "itens" in inner or "id_lote_interno" in inner:
            return inner
    return res_data


def _garantir_vinculo_convenio_profissional(db: Session, corpo_clinico_id: int, id_convenio: int = 9) -> None:
    existe = db.query(CorpoClinicoConvenio.id).filter(
        CorpoClinicoConvenio.corpo_clinico_id == corpo_clinico_id,
        CorpoClinicoConvenio.id_convenio == id_convenio,
    ).first()
    if existe:
        return
    nested = db.begin_nested()
    try:
        db.add(CorpoClinicoConvenio(corpo_clinico_id=corpo_clinico_id, id_convenio=id_convenio))
        db.flush()
        nested.commit()
    except IntegrityError:
        nested.rollback()


def merge_codigo_por_cbo(mapa_atual, cbo, codigo_amil):
    """Mescla o par CBO→código AMIL no mapa JSONB (chaves TEXTO — CBO tem zero à esquerda)."""
    cbo_l = str(cbo or "").strip()
    cod_l = str(codigo_amil or "").strip()
    if not cbo_l or not cod_l:
        return dict(mapa_atual) if isinstance(mapa_atual, dict) else None
    mapa = dict(mapa_atual) if isinstance(mapa_atual, dict) else {}
    mapa[cbo_l] = cod_l
    return mapa


def codigo_amil_para_cbo(codigo_amil, por_cbo, cbo_item):
    """Código AMIL do profissional no contexto do CBO do item.

    Ordem: par exato CBO→código em codigo_amil_por_cbo (profissionais
    multi-CBO têm um código por CBO no portal) → fallback codigo_amil
    (código do CBO da linha / futuro código único pós-normalização AMIL).
    """
    mapa = por_cbo if isinstance(por_cbo, dict) else {}
    cbo_l = str(cbo_item or "").strip()
    if cbo_l:
        cod = str(mapa.get(cbo_l) or "").strip()
        if cod:
            return cod
    return codigo_amil


def resolver_ou_criar_profissional_amil(db: Session, prof_dict: Optional[dict], user_id: Optional[int]) -> Optional[CorpoClinico]:
    """Localiza ou cria profissional em public.corpo_clinico usando codigo_amil -> cpf -> conselho/registro."""
    if not isinstance(prof_dict, dict):
        return None
    nome = (prof_dict.get("nome") or "").strip()
    codigo_amil = str(prof_dict.get("codigo_amil") or "").strip() or None
    cpf = "".join(ch for ch in str(prof_dict.get("cpf") or "") if ch.isdigit()) or None
    conselho = (prof_dict.get("conselho") or "").strip() or None
    registro = (prof_dict.get("registro") or "").strip() or None
    uf = (prof_dict.get("uf") or "").strip() or None
    cbo = (prof_dict.get("cbo") or "").strip() or None

    if not any((codigo_amil, cpf, nome)):
        return None

    def _base_q():
        q = db.query(CorpoClinico)
        if user_id is not None:
            q = q.filter((CorpoClinico.user_id == user_id) | (CorpoClinico.user_id.is_(None)))
        return q

    prof = None
    if codigo_amil:
        prof = _base_q().filter(CorpoClinico.codigo_amil == codigo_amil).first()
    if not prof and codigo_amil and cbo:
        # Multi-CBO: o código veio do contexto de OUTRO CBO — casa pelo par
        # exato CBO→código guardado em codigo_amil_por_cbo (JSONB @>).
        prof = _base_q().filter(
            CorpoClinico.codigo_amil_por_cbo.contains({cbo: codigo_amil})
        ).first()
    if not prof and cpf:
        # Match por CPF ignorando pontuação no banco
        prof = _base_q().filter(
            func.regexp_replace(func.coalesce(CorpoClinico.cpf, ""), r"\D", "", "g") == cpf
        ).first()
    if not prof and conselho and registro:
        q_cons = _base_q().filter(
            func.upper(CorpoClinico.conselho) == conselho.upper(),
            CorpoClinico.registro == registro,
        )
        if uf:
            q_cons = q_cons.filter(func.upper(func.coalesce(CorpoClinico.UF, uf)) == uf.upper())
        prof = q_cons.first()

    if prof:
        if codigo_amil and not (prof.codigo_amil or "").strip():
            prof.codigo_amil = codigo_amil
        if codigo_amil and cbo:
            prof.codigo_amil_por_cbo = merge_codigo_por_cbo(prof.codigo_amil_por_cbo, cbo, codigo_amil)
        if cpf and not (prof.cpf or "").strip():
            prof.cpf = cpf
        if cbo and not (prof.CBO or "").strip():
            prof.CBO = cbo
        if conselho and not (prof.conselho or "").strip():
            prof.conselho = conselho
        if registro and not (prof.registro or "").strip():
            prof.registro = registro
        if uf and not (prof.UF or "").strip():
            prof.UF = uf
        _garantir_vinculo_convenio_profissional(db, prof.id, 9)
        return prof

    if not nome:
        return None

    nested = db.begin_nested()
    novo = CorpoClinico(
        user_id=user_id,
        nome=nome,
        cpf=cpf,
        conselho=conselho,
        registro=registro,
        UF=uf,
        CBO=cbo,
        codigo_amil=codigo_amil,
        codigo_amil_por_cbo=merge_codigo_por_cbo(None, cbo, codigo_amil),
        status="ativo",
        tipo_profissional="profissional",
    )
    db.add(novo)
    try:
        db.flush()
        nested.commit()
        _garantir_vinculo_convenio_profissional(db, novo.id, 9)
        return novo
    except IntegrityError:
        nested.rollback()
        return None


def _resolver_lote_amil(db: Session, job, res_data: dict, p_params: dict) -> LoteConvenio:
    id_lote = res_data.get("id_lote_interno") or p_params.get("id_lote_interno") or p_params.get("id_lote")
    lote = db.query(LoteConvenio).filter(LoteConvenio.id_lote == int(id_lote)).first() if id_lote else None
    if lote:
        return lote

    dt_ini = _para_data(res_data.get("data_ini") or p_params.get("data_ini") or p_params.get("dataDe"))
    dt_fim = _para_data(res_data.get("data_fim") or p_params.get("data_fim") or p_params.get("dataAte"))
    cod_prestador = str(res_data.get("cod_prestador") or p_params.get("cod_prestador") or "").strip()

    q = db.query(LoteConvenio).filter(
        LoteConvenio.id_convenio == 9,
        LoteConvenio.user_id == job.user_id,
        LoteConvenio.status != "Cancelado",
    )
    if dt_ini and dt_fim:
        lote = q.filter(LoteConvenio.data_inicio == dt_ini, LoteConvenio.data_fim == dt_fim).first()
    if lote:
        return lote

    lote = LoteConvenio(
        id_convenio=9,
        user_id=job.user_id,
        cod_prestador=cod_prestador or None,
        status="Aberto",
        data_inicio=dt_ini,
        data_fim=dt_fim,
    )
    db.add(lote)
    db.flush()
    return lote


def _fallback_codigo_faturamento(db: Session, guia: Optional[str], user_id: Optional[int]) -> Optional[str]:
    if not guia:
        return None
    q = db.query(BaseGuia.codigo_terapia).filter(
        BaseGuia.id_convenio == 9,
        BaseGuia.guia == str(guia).strip(),
    )
    if user_id is not None:
        q = q.filter(BaseGuia.user_id == user_id)
    row = q.first()
    if not row or not row[0]:
        return None
    proc = db.query(Procedimento.faturamento).filter(
        Procedimento.id_convenio == 9,
        Procedimento.codigo_procedimento == str(row[0]).strip(),
    ).first()
    return (proc[0] or "").strip() or None if proc else None


def _executar_upsert_itens_amil(db: Session, job, res_data: dict) -> tuple[int, int, int]:
    """Executa uma tentativa transacional de upsert da OP5 AMIL."""
    itens = res_data.get("itens") or []
    p_params = _parse_params(job)

    lote = _resolver_lote_amil(db, job, res_data, p_params)
    user_id = lote.user_id or job.user_id

    if not itens:
        db.commit()
        return 0, 0, lote.id_lote

    from services.guias_sync_service import _ensure_carteirinha_amil

    detalhe_ids = [int(i["detalhe_id"]) for i in itens if i.get("detalhe_id") is not None]
    existentes = {}
    for idx in range(0, len(detalhe_ids), 900):
        chunk = detalhe_ids[idx:idx + 900]
        for row in db.query(FaturamentoLote).filter(FaturamentoLote.detalheId.in_(chunk)).all():
            existentes[row.detalheId] = row

    now_utc = datetime.now(timezone.utc)
    inseridos = atualizados = 0

    for item in itens:
        det_id = item.get("detalhe_id")
        if det_id is None:
            continue
        det_id = int(det_id)

        # Garante carteirinha AMIL para exibir nome do beneficiário na tabela
        if item.get("codigo_beneficiario") or item.get("beneficiario"):
            _ensure_carteirinha_amil(
                db,
                {
                    "carteirinha": item.get("codigo_beneficiario"),
                    "codigo_beneficiario": item.get("codigo_beneficiario"),
                    "paciente": item.get("beneficiario"),
                },
                user_id,
            )

        prof_obj = resolver_ou_criar_profissional_amil(db, item.get("profissional"), user_id)
        prof_info = item.get("profissional") or {}
        prof_nome = prof_obj.nome if prof_obj else prof_info.get("nome")
        grau_part = prof_info.get("grau_participacao")

        situacao_portal = str(item.get("situacao_portal") or "NAO_DIGITADO").strip().upper()
        letra_conf, int_conf = SITUACAO_PARA_CONFERENCIA.get(situacao_portal, ("P", 78))

        cod_fat = item.get("cod_procedimento_fat") or _fallback_codigo_faturamento(db, item.get("guia"), user_id)
        data_real = _para_data(item.get("data_realizacao"))
        data_conf = _para_data(item.get("data_confirmacao"))
        portal_meta = dict(item.get("portal_meta") or {})
        if item.get("beneficiario"):
            portal_meta["beneficiario"] = item["beneficiario"]

        existente = existentes.get(det_id)
        if existente:
            meta_atual = dict(existente.portal_meta or {}) if isinstance(existente.portal_meta, dict) else {}
            editado_local = bool(meta_atual.get("editado_local")) and situacao_portal == "NAO_DIGITADO"

            if not editado_local:
                existente.dataRealizacao = data_real
                h_ini_portal = (item.get("hora_inicio") or "").strip()
                h_fim_portal = (item.get("hora_fim") or "").strip()
                portal_horario_invalido = bool(h_ini_portal and h_fim_portal and h_fim_portal <= h_ini_portal)
                local_horario_valido = bool(
                    existente.hora_inicio and existente.hora_fim and existente.hora_fim > existente.hora_inicio
                )
                if not (portal_horario_invalido and local_horario_valido):
                    existente.hora_inicio = h_ini_portal or existente.hora_inicio
                    existente.hora_fim = h_fim_portal or existente.hora_fim
                if cod_fat:
                    existente.cod_procedimento_fat = cod_fat
                if prof_obj:
                    existente.id_corpo_clinico = prof_obj.id
                if prof_nome:
                    existente.profissional_nome = prof_nome

            if editado_local or portal_meta.get("cbo") is None:
                portal_meta.pop("cbo", None)
            meta_atual.update(portal_meta)
            existente.portal_meta = meta_atual
            existente.id_lote = lote.id_lote
            existente.user_id = user_id
            existente.Guia = str(item.get("guia") or existente.Guia or "")
            existente.numero_guia_prestador = item.get("numero_guia_prestador") or existente.numero_guia_prestador
            existente.senha = item.get("senha") or existente.senha
            existente.CodigoBeneficiario = item.get("codigo_beneficiario") or existente.CodigoBeneficiario
            existente.data_confirmacao = data_conf or existente.data_confirmacao
            existente.situacao_portal = situacao_portal
            existente.status_conferencia = letra_conf
            existente.StatusConferencia = int_conf
            if item.get("valor") is not None:
                existente.ValorProcedimento = float(item["valor"])
            if grau_part is not None:
                existente.grau_participacao = int(grau_part)
            existente.updated_at = now_utc
            atualizados += 1
        else:
            novo = FaturamentoLote(
                detalheId=det_id,
                id_lote=lote.id_lote,
                user_id=user_id,
                CodigoBeneficiario=item.get("codigo_beneficiario") or "",
                Guia=str(item.get("guia") or ""),
                numero_guia_prestador=item.get("numero_guia_prestador"),
                senha=item.get("senha"),
                data_confirmacao=data_conf,
                dataRealizacao=data_real,
                hora_inicio=item.get("hora_inicio"),
                hora_fim=item.get("hora_fim"),
                cod_procedimento_fat=cod_fat,
                ValorProcedimento=float(item.get("valor") or 0.0),
                situacao_portal=situacao_portal,
                status_conferencia=letra_conf,
                StatusConferencia=int_conf,
                StatusConciliacao="pendente",
                id_corpo_clinico=prof_obj.id if prof_obj else None,
                profissional_nome=prof_nome,
                grau_participacao=int(grau_part) if grau_part is not None else None,
                portal_meta=portal_meta,
                updated_at=now_utc,
            )
            db.add(novo)
            existentes[det_id] = novo
            inseridos += 1

    db.commit()
    return inseridos, atualizados, lote.id_lote


def upsert_itens_faturamento_amil(db: Session, job, res_data: dict, synced_counts: dict) -> None:
    """Consome resultado da OP5 AMIL e popula public.faturamento_lotes (resiliente a corrida)."""
    if not isinstance(res_data, dict):
        return
    res_data = _desempacotar_resultado(res_data)

    from sqlalchemy.exc import IntegrityError
    for tentativa in range(2):
        try:
            inseridos, atualizados, lote_id = _executar_upsert_itens_amil(db, job, res_data)
            synced_counts["inserted"] = synced_counts.get("inserted", 0) + inseridos
            synced_counts["updated"] = synced_counts.get("updated", 0) + atualizados
            print(f"[SYNC] Job {job.id} AMIL OP5: {inseridos} inseridos, {atualizados} atualizados (lote {lote_id}).")
            return
        except IntegrityError:
            db.rollback()
            if tentativa == 1:
                raise


def consumir_envio_digitacao_amil(db: Session, job, res_data: dict, synced_counts: dict) -> None:
    """Consome resultado da OP6 (op6_enviar_digitacao): atualiza status e dados pós-PUT do portal."""
    if not isinstance(res_data, dict):
        return
    if isinstance(res_data.get("data"), dict) and "itens_sucesso" in res_data["data"]:
        res_data = res_data["data"]

    sucessos = res_data.get("itens_sucesso") or []
    if not sucessos:
        return

    now_utc = datetime.now(timezone.utc)
    ids = [int(s["id"]) for s in sucessos if s.get("id") is not None]
    det_ids = [int(s["detalhe_id"]) for s in sucessos if s.get("detalhe_id") is not None]

    por_id = {}
    if ids:
        for row in db.query(FaturamentoLote).filter(FaturamentoLote.id.in_(ids)).all():
            por_id[row.id] = row
    por_det = {}
    if det_ids:
        for row in db.query(FaturamentoLote).filter(FaturamentoLote.detalheId.in_(det_ids)).all():
            por_det[row.detalheId] = row

    atualizados = 0
    for s in sucessos:
        item = por_id.get(s.get("id")) or por_det.get(s.get("detalhe_id"))
        if not item:
            continue
        situacao = str(s.get("situacao_portal") or "DIGITADO").strip().upper()
        letra_conf, int_conf = SITUACAO_PARA_CONFERENCIA.get(situacao, ("A", 67))
        item.situacao_portal = situacao
        item.status_conferencia = letra_conf
        item.StatusConferencia = int_conf
        if s.get("valor") is not None:
            item.ValorProcedimento = float(s["valor"])
        data_real = _para_data(s.get("data_realizacao"))
        if data_real is not None:
            item.dataRealizacao = data_real
        if s.get("hora_inicio"):
            item.hora_inicio = str(s["hora_inicio"])[:5]
        if s.get("hora_fim"):
            item.hora_fim = str(s["hora_fim"])[:5]
        if s.get("cod_procedimento_fat"):
            item.cod_procedimento_fat = str(s["cod_procedimento_fat"]).strip()
        if isinstance(s.get("profissional"), dict):
            prof_obj = resolver_ou_criar_profissional_amil(db, s["profissional"], item.user_id or job.user_id)
            if prof_obj:
                item.id_corpo_clinico = prof_obj.id
                item.profissional_nome = prof_obj.nome
            elif s["profissional"].get("nome"):
                item.profissional_nome = s["profissional"]["nome"]
            if s["profissional"].get("grau_participacao") is not None:
                item.grau_participacao = int(s["profissional"]["grau_participacao"])
        if isinstance(s.get("portal_meta"), dict):
            meta_atual = dict(item.portal_meta or {}) if isinstance(item.portal_meta, dict) else {}
            meta_atual.update(s["portal_meta"])
            meta_atual.pop("editado_local", None)
            item.portal_meta = meta_atual
        item.updated_at = now_utc
        atualizados += 1

    db.commit()
    synced_counts["updated"] = synced_counts.get("updated", 0) + atualizados
    print(f"[SYNC] Job {job.id} AMIL OP6: {atualizados} item(ns) atualizados (pós-PUT).")

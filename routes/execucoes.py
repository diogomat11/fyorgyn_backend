"""
routes/execucoes.py — Listagem e exportação de Itens Executados (Faturamento → Execuções).

Representa a etapa EXECUCOES do pipeline canônico TISS (§0.2 do plano e BR-010..BR-013):
  - Cada linha corresponde a uma sessão realizada (`public.agendamentos` com Status
    Confirmado / Faturado / Faturamento Solicitado), mantendo rastreabilidade completa
    entre paciente, carteirinha, profissional executante, procedimento, autorização/guia
    (`base_guias` / `solicitacoes.origem`) e item apresentado em lote (`faturamento_lotes`
    / `lotes_convenio`).
  - Preparado para a fase futura `agendamento_itens` (§0.3): expõe `itens_procedimento`
    como lista estruturada além dos campos planos da linha.
"""
import io
from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from openpyxl import Workbook
from sqlalchemy import and_, case, exists, func, or_
from sqlalchemy.orm import Session

from database import get_db
from dependencies import get_allowed_convenio_ids, get_current_user, get_effective_user_id
from models import (
    Agendamento,
    BaseGuia,
    FaturamentoLote,
    LoteConvenio,
    Solicitacao,
    Unidade,
)

router = APIRouter(prefix="/execucoes", tags=["Execuções"])

_STATUS_EXECUTADOS = ("Confirmado", "Faturado", "Faturamento Solicitado")


def _build_execucoes_base_query(
    db: Session,
    current_user,
    id_convenio: Optional[int] = None,
    id_unidade: Optional[int] = None,
    paciente: Optional[str] = None,
    guia: Optional[str] = None,
    procedimento: Optional[str] = None,
    profissional: Optional[str] = None,
    data_inicio: Optional[date] = None,
    data_fim: Optional[date] = None,
):
    target_uid = get_effective_user_id(current_user)
    allowed_ids = get_allowed_convenio_ids(current_user)

    if id_convenio and allowed_ids and id_convenio not in allowed_ids:
        raise HTTPException(status_code=403, detail="Sem permissão para este convênio.")

    q = db.query(Agendamento).filter(Agendamento.Status.in_(_STATUS_EXECUTADOS))
    if not current_user.is_admin:
        q = q.filter(Agendamento.user_id == target_uid)

    if id_convenio:
        q = q.filter(Agendamento.id_convenio == id_convenio)
    elif allowed_ids:
        q = q.filter(Agendamento.id_convenio.in_(allowed_ids))

    if id_unidade:
        q = q.filter(Agendamento.id_unidade == id_unidade)
    if data_inicio:
        q = q.filter(Agendamento.data >= data_inicio)
    if data_fim:
        q = q.filter(Agendamento.data <= data_fim)

    if paciente and paciente.strip():
        termo = f"%{paciente.strip()}%"
        q = q.filter(
            or_(
                Agendamento.Nome_Paciente.ilike(termo),
                Agendamento.carteirinha.ilike(termo),
            )
        )

    if procedimento and procedimento.strip():
        termo = f"%{procedimento.strip()}%"
        q = q.filter(
            or_(
                Agendamento.nome_procedimento.ilike(termo),
                Agendamento.cod_procedimento_fat.ilike(termo),
                Agendamento.cod_procedimento_aut.ilike(termo),
            )
        )

    if profissional and profissional.strip():
        q = q.filter(Agendamento.Nome_profissional.ilike(f"%{profissional.strip()}%"))

    if guia and guia.strip():
        g_clean = guia.strip()
        termo = f"%{g_clean}%"
        by_bg_senha_or_prest = exists().where(
            and_(
                BaseGuia.guia == Agendamento.numero_guia,
                BaseGuia.id_convenio == Agendamento.id_convenio,
                or_(
                    BaseGuia.senha.ilike(termo),
                    BaseGuia.guia_prestador.ilike(termo),
                ),
            )
        )
        q = q.filter(
            or_(
                Agendamento.numero_guia.ilike(termo),
                by_bg_senha_or_prest,
            )
        )

    return q, target_uid


def _apply_situacao_filter(q, situacao_faturamento: Optional[str]):
    if not situacao_faturamento:
        return q
    sit = situacao_faturamento.strip().lower()
    has_fat_subq = exists().where(FaturamentoLote.agendamento_id == Agendamento.id_agendamento)
    has_guia_cond = and_(
        Agendamento.numero_guia.isnot(None),
        func.trim(Agendamento.numero_guia) != "",
    )
    is_faturado_cond = or_(
        has_fat_subq,
        Agendamento.Status.in_(("Faturado", "Faturamento Solicitado")),
    )

    if sit == "faturadas":
        return q.filter(is_faturado_cond)
    if sit == "aguardando_lote":
        return q.filter(has_guia_cond, ~is_faturado_cond)
    if sit == "sem_guia":
        return q.filter(~has_guia_cond)
    if sit == "com_guia":
        return q.filter(has_guia_cond)
    return q


def _enrich_execucoes_rows(db: Session, rows: list[Agendamento], current_user, target_uid: int) -> list[dict]:
    if not rows:
        return []

    ag_ids = [r.id_agendamento for r in rows]
    guia_nums = list({r.numero_guia for r in rows if r.numero_guia and r.numero_guia.strip()})
    unidade_ids = list({r.id_unidade for r in rows if r.id_unidade})

    unidades_map = {}
    if unidade_ids:
        for u in db.query(Unidade).filter(Unidade.id_unidade.in_(unidade_ids)).all():
            unidades_map[u.id_unidade] = u.nome

    # Enriquecimento de Autorização / Guia vinculada (sem fan-out)
    guia_map = {}
    origem_map = {}
    if guia_nums:
        bg_q = db.query(BaseGuia).filter(BaseGuia.guia.in_(guia_nums))
        if not current_user.is_admin:
            bg_q = bg_q.filter(or_(BaseGuia.user_id == target_uid, BaseGuia.user_id.is_(None)))
        for bg in bg_q.all():
            key = (bg.id_convenio, bg.guia)
            entry = guia_map.get(key)
            if entry is None:
                guia_map[key] = {
                    "base_guia_id": bg.id,
                    "guia": bg.guia,
                    "guia_prestador": bg.guia_prestador,
                    "senha": bg.senha,
                    "validade": bg.validade,
                    "data_autorizacao": bg.data_autorizacao,
                    "status_guia": bg.status_guia,
                    "saldo_guia": bg.saldo or 0,
                    "qtd_itens_guia": 1,
                }
            else:
                entry["qtd_itens_guia"] += 1
                entry["saldo_guia"] += bg.saldo or 0
                if not entry["senha"] and bg.senha:
                    entry["senha"] = bg.senha
                if not entry["guia_prestador"] and bg.guia_prestador:
                    entry["guia_prestador"] = bg.guia_prestador

        sol_rows = (
            db.query(Solicitacao.id_convenio, Solicitacao.guia, Solicitacao.origem)
            .filter(Solicitacao.guia.in_(guia_nums))
            .all()
        )
        for s_conv, s_guia, s_orig in sol_rows:
            k = (s_conv, s_guia)
            prev = origem_map.get(k)
            if not prev or s_orig == "PLATAFORMA":
                origem_map[k] = s_orig

    # Enriquecimento de Apresentação em Lote de Faturamento
    fat_map = {}
    if ag_ids:
        fat_rows = (
            db.query(FaturamentoLote, LoteConvenio.numero_lote, LoteConvenio.status.label("lote_status"))
            .outerjoin(LoteConvenio, FaturamentoLote.id_lote == LoteConvenio.id_lote)
            .filter(FaturamentoLote.agendamento_id.in_(ag_ids))
            .order_by(FaturamentoLote.id.desc())
            .all()
        )
        for fl, num_lote, lote_st in fat_rows:
            if fl.agendamento_id not in fat_map:
                fat_map[fl.agendamento_id] = {
                    "faturamento_item_id": fl.id,
                    "detalhe_id": fl.detalheId,
                    "id_lote": fl.id_lote,
                    "numero_lote": num_lote,
                    "lote_status": lote_st,
                    "status_conferencia": fl.status_conferencia,
                    "status_conciliacao": fl.StatusConciliacao,
                    "tem_anexo": bool(fl.tem_anexo),
                    "valor_faturado": fl.ValorProcedimento,
                }

    out = []
    for ag in rows:
        g_key = (ag.id_convenio, ag.numero_guia) if ag.numero_guia else None
        g_info = guia_map.get(g_key) if g_key else None
        f_info = fat_map.get(ag.id_agendamento)
        tem_guia = bool(ag.numero_guia and ag.numero_guia.strip())
        ja_faturado = bool(f_info) or ag.Status in ("Faturado", "Faturamento Solicitado")

        if ja_faturado:
            situacao_fat = "faturada"
        elif tem_guia:
            situacao_fat = "aguardando_lote"
        else:
            situacao_fat = "sem_guia"

        cod_proc = ag.cod_procedimento_fat or ag.cod_procedimento_aut or ""
        out.append({
            "id_agendamento": ag.id_agendamento,
            "data": ag.data,
            "hora_inicio": str(ag.hora_inicio)[:5] if ag.hora_inicio else None,
            "id_unidade": ag.id_unidade,
            "nome_unidade": unidades_map.get(ag.id_unidade) if ag.id_unidade else None,
            "sala": ag.sala,
            "id_paciente": ag.id_paciente,
            "id_carteirinha": ag.id_carteirinha,
            "carteirinha": ag.carteirinha,
            "nome_paciente": ag.Nome_Paciente,
            "id_convenio": ag.id_convenio,
            "nome_convenio": ag.nome_convenio,
            "cod_prestador": ag.cod_prestador,
            "id_profissional": ag.Id_profissional,
            "nome_profissional": ag.Nome_profissional,
            "tipo_atendimento": ag.Tipo_atendimento,
            "cod_procedimento_aut": ag.cod_procedimento_aut,
            "cod_procedimento_fat": ag.cod_procedimento_fat,
            "nome_procedimento": ag.nome_procedimento,
            "valor_procedimento": float(ag.valor_procedimento or 0.0),
            "status_execucao": ag.Status,
            "numero_guia": ag.numero_guia,
            "guia_prestador": g_info["guia_prestador"] if g_info else None,
            "senha": g_info["senha"] if g_info else None,
            "origem_guia": origem_map.get(g_key) if g_key else None,
            "saldo_guia": g_info["saldo_guia"] if g_info else None,
            "qtd_itens_guia": g_info["qtd_itens_guia"] if g_info else (1 if tem_guia else 0),
            "validade_guia": g_info["validade"] if g_info else None,
            "situacao_faturamento": situacao_fat,
            "faturamento": f_info,
            # Formato extensível compatível com §0.3 (agendamento_itens futuro)
            "itens_procedimento": [
                {
                    "codigo": cod_proc,
                    "codigo_aut": ag.cod_procedimento_aut,
                    "codigo_fat": ag.cod_procedimento_fat,
                    "nome": ag.nome_procedimento,
                    "quantidade": 1,
                    "valor": float(ag.valor_procedimento or 0.0),
                }
            ],
        })
    return out


@router.get("/")
def listar_execucoes(
    id_convenio: Optional[int] = None,
    id_unidade: Optional[int] = None,
    paciente: Optional[str] = None,
    guia: Optional[str] = None,
    procedimento: Optional[str] = None,
    profissional: Optional[str] = None,
    data_inicio: Optional[date] = None,
    data_fim: Optional[date] = None,
    situacao_faturamento: Optional[str] = None,
    limit: int = Query(25, ge=1, le=200),
    skip: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    base_q, target_uid = _build_execucoes_base_query(
        db=db,
        current_user=current_user,
        id_convenio=id_convenio,
        id_unidade=id_unidade,
        paciente=paciente,
        guia=guia,
        procedimento=procedimento,
        profissional=profissional,
        data_inicio=data_inicio,
        data_fim=data_fim,
    )

    has_fat_subq = exists().where(FaturamentoLote.agendamento_id == Agendamento.id_agendamento)
    has_guia_cond = and_(
        Agendamento.numero_guia.isnot(None),
        func.trim(Agendamento.numero_guia) != "",
    )
    is_faturado_cond = or_(
        has_fat_subq,
        Agendamento.Status.in_(("Faturado", "Faturamento Solicitado")),
    )

    kpi_q = db.query(
        func.count(Agendamento.id_agendamento).label("total_executadas"),
        func.coalesce(func.sum(Agendamento.valor_procedimento), 0.0).label("valor_total"),
        func.count(case((has_guia_cond, 1))).label("com_guia"),
        func.count(case((~has_guia_cond, 1))).label("sem_guia"),
        func.count(case((is_faturado_cond, 1))).label("faturadas"),
        func.count(case((and_(has_guia_cond, ~is_faturado_cond), 1))).label("aguardando_lote"),
    )
    if base_q.whereclause is not None:
        kpi_q = kpi_q.filter(base_q.whereclause)
    kpi_row = kpi_q.first()

    filtered_q = _apply_situacao_filter(base_q, situacao_faturamento)
    total = filtered_q.count() if situacao_faturamento else int(kpi_row.total_executadas or 0)

    rows = (
        filtered_q.order_by(
            Agendamento.data.desc().nulls_last(),
            Agendamento.hora_inicio.desc().nulls_last(),
            Agendamento.id_agendamento.desc(),
        )
        .offset(skip)
        .limit(limit)
        .all()
    )

    data = _enrich_execucoes_rows(db, rows, current_user, target_uid)
    return {
        "data": data,
        "total": total,
        "skip": skip,
        "limit": limit,
        "kpis": {
            "total_executadas": int(kpi_row.total_executadas or 0),
            "valor_total": round(float(kpi_row.valor_total or 0.0), 2),
            "com_guia": int(kpi_row.com_guia or 0),
            "sem_guia": int(kpi_row.sem_guia or 0),
            "faturadas": int(kpi_row.faturadas or 0),
            "aguardando_lote": int(kpi_row.aguardando_lote or 0),
        },
    }


@router.get("/export")
def exportar_execucoes(
    id_convenio: Optional[int] = None,
    id_unidade: Optional[int] = None,
    paciente: Optional[str] = None,
    guia: Optional[str] = None,
    procedimento: Optional[str] = None,
    profissional: Optional[str] = None,
    data_inicio: Optional[date] = None,
    data_fim: Optional[date] = None,
    situacao_faturamento: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    base_q, target_uid = _build_execucoes_base_query(
        db=db,
        current_user=current_user,
        id_convenio=id_convenio,
        id_unidade=id_unidade,
        paciente=paciente,
        guia=guia,
        procedimento=procedimento,
        profissional=profissional,
        data_inicio=data_inicio,
        data_fim=data_fim,
    )
    filtered_q = _apply_situacao_filter(base_q, situacao_faturamento)
    rows = (
        filtered_q.order_by(
            Agendamento.data.desc().nulls_last(),
            Agendamento.hora_inicio.desc().nulls_last(),
        )
        .limit(10000)
        .all()
    )
    enriched = _enrich_execucoes_rows(db, rows, current_user, target_uid)

    wb = Workbook(write_only=True)
    ws = wb.create_sheet("Execucoes")
    ws.append([
        "ID Execução",
        "Data",
        "Hora",
        "Paciente",
        "Carteirinha",
        "Convênio",
        "Unidade",
        "Profissional Executante",
        "Cód. Procedimento",
        "Procedimento",
        "Valor (R$)",
        "Nº Guia Operadora",
        "Nº Guia Prestador",
        "Senha",
        "Origem Guia",
        "Situação Faturamento",
        "Nº Lote",
        "Status Conferência",
    ])

    sit_labels = {
        "faturada": "Apresentada em Lote",
        "aguardando_lote": "Aguardando Lote",
        "sem_guia": "Sem Guia Vinculada",
    }
    for it in enriched:
        fat = it.get("faturamento") or {}
        dt_str = it["data"].strftime("%d/%m/%Y") if it.get("data") else ""
        ws.append([
            it["id_agendamento"],
            dt_str,
            it.get("hora_inicio") or "",
            it.get("nome_paciente") or "",
            it.get("carteirinha") or "",
            it.get("nome_convenio") or "",
            it.get("nome_unidade") or "",
            it.get("nome_profissional") or "",
            it.get("cod_procedimento_fat") or it.get("cod_procedimento_aut") or "",
            it.get("nome_procedimento") or "",
            it.get("valor_procedimento") or 0.0,
            it.get("numero_guia") or "",
            it.get("guia_prestador") or "",
            it.get("senha") or "",
            it.get("origem_guia") or "",
            sit_labels.get(it.get("situacao_faturamento"), it.get("situacao_faturamento") or ""),
            fat.get("numero_lote") or fat.get("id_lote") or "",
            fat.get("status_conferencia") or "",
        ])

    out = io.BytesIO()
    wb.save(out)
    out.seek(0)
    return StreamingResponse(
        out,
        headers={"Content-Disposition": 'attachment; filename="execucoes_exportadas.xlsx"'},
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )

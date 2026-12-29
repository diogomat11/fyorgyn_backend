from fastapi import APIRouter, Depends, HTTPException, Query, BackgroundTasks, Header, Response, Body
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session
from sqlalchemy import func
from database import get_db
from dependencies import get_current_user, get_effective_user_id
from models import BaseGuia, Carteirinha, Job, Procedimento, AreaAtuacao
from typing import Optional
from datetime import date, datetime, timedelta
from openpyxl import Workbook
import io
from timezone_utils import localize_datetime

router = APIRouter(
    prefix="/guias",
    tags=["Guias"]
)

# Apenas rotinas de solicitação de autorização devem aparecer na aba Solicitações
# quando ainda não possuem registro em public.solicitacoes. Jobs de outros tipos
# (importação, faturamento, elegibilidade, login, etc.) nunca devem listar lá.
_ROTINAS_SOLICITACAO = (
    "solicitar_autorizacao",
    "op1_autorizacao",
    "op1_autorizar_facplan",
    "op1_solicitar_autorizacao",
)


def _parse_iso_date(value):
    if not value:
        return None
    try:
        return datetime.strptime(str(value)[:10], '%Y-%m-%d').date()
    except ValueError:
        return None


def _solicitacao_status_conditions(status_param):
    """Condições SQL do filtro de status da aba Solicitações.

    Mapeia os valores canônicos do dropdown para padrões tolerantes ao texto
    cru vindo dos portais (acentos, ex.: 'Cancelado(Aguardando documentação)',
    'Em análise'/'Em analise'), espelhando os buckets do dashboard.
    """
    from models import Solicitacao
    col = Solicitacao.status_solicitacao
    s = (status_param or "").strip().lower()
    if "cancelad" in s:
        return col.ilike('%cancelad%')
    if "negad" in s:
        return col.ilike('%negad%')
    if "análise" in s or "analise" in s:
        from sqlalchemy import or_
        return or_(col.ilike('%análise%'), col.ilike('%analise%'))
    if "aguardando" in s:
        from sqlalchemy import and_
        # 'Cancelado(Aguardando documentação)' pertence ao filtro Cancelado
        return and_(col.ilike('%aguardando%'), ~col.ilike('%cancelad%'))
    if "pendente" in s:
        from sqlalchemy import and_, or_
        return and_(
            ~col.ilike('%negad%'),
            ~col.ilike('%cancelad%'),
            ~or_(col.ilike('%análise%'), col.ilike('%analise%'))
        )
    return col.ilike(f'%{status_param}%')


_SOLICITACAO_COL_KEYS = None


def _get_solicitacao_col_keys():
    global _SOLICITACAO_COL_KEYS
    if _SOLICITACAO_COL_KEYS is None:
        from sqlalchemy import inspect
        from models import Solicitacao
        _SOLICITACAO_COL_KEYS = [attr.key for attr in inspect(Solicitacao).column_attrs]
    return _SOLICITACAO_COL_KEYS


def _serialize_solicitacao_row(sol_obj, nome_paciente, carteirinha_numero):
    """Converte uma Solicitacao no dict consumido pela aba Solicitações.

    A data da solicitação é a data real registrada no portal (coluna vinda da
    OP11, campo DadosParaDtLiberacaoTela) — não a data de importação
    (created_at). Fallback para a criação apenas quando o portal não informou.
    """
    col_keys = _get_solicitacao_col_keys()
    s_dict = {key: getattr(sol_obj, key) for key in col_keys}
    s_dict['status_guia'] = s_dict['status_solicitacao']
    s_dict['nome_paciente'] = nome_paciente
    s_dict['carteirinha_numero'] = carteirinha_numero
    s_dict['sessoes_realizadas'] = 0
    s_dict['saldo'] = s_dict.get('sessoes_autorizadas', 0)

    # Localize datetimes
    s_dict['created_at'] = localize_datetime(s_dict.get('created_at'))
    s_dict['updated_at'] = localize_datetime(s_dict.get('updated_at'))
    if not s_dict.get('data_solicitacao'):
        s_dict['data_solicitacao'] = s_dict['created_at'].date() if s_dict['created_at'] else None
    return s_dict


def _group_solicitacoes_items(rows: list[dict]) -> list[dict]:
    """Agrupa linhas de solicitação por pedido/guia (1 linha por Solicitação),
    mantendo `itens` com os procedimentos individuais solicitados."""
    grouped = {}
    ordered_keys = []
    for r in rows:
        rid = str(r.get("id") or "")
        gnum = (r.get("guia") or "").strip()
        if rid.startswith("job-") or not gnum:
            key = f"single:{rid}"
        else:
            key = f"conv:{r.get('id_convenio')}|guia:{gnum}"

        item_entry = {
            "id": r.get("id"),
            "codigo_terapia": r.get("codigo_terapia"),
            "nome_terapia": r.get("nome_terapia"),
            "qtde_solicitada": int(r.get("qtde_solicitada") or 0),
            "sessoes_autorizadas": int(r.get("sessoes_autorizadas") or 0),
            "status_guia": r.get("status_guia"),
            "data_solicitacao": r.get("data_solicitacao"),
            "data_autorizacao": r.get("data_autorizacao"),
            "validade": r.get("validade"),
        }

        if key not in grouped:
            lead = dict(r)
            lead["qtd_itens"] = 1
            lead["qtde_solicitada"] = item_entry["qtde_solicitada"]
            lead["sessoes_autorizadas"] = item_entry["sessoes_autorizadas"]
            lead["itens"] = [item_entry]
            grouped[key] = lead
            ordered_keys.append(key)
        else:
            agg = grouped[key]
            agg["qtd_itens"] += 1
            agg["qtde_solicitada"] += item_entry["qtde_solicitada"]
            agg["sessoes_autorizadas"] += item_entry["sessoes_autorizadas"]
            agg["itens"].append(item_entry)
            if not agg.get("senha") and r.get("senha"):
                agg["senha"] = r.get("senha")
            if not agg.get("guia_prestador") and r.get("guia_prestador"):
                agg["guia_prestador"] = r.get("guia_prestador")
            if r.get("origem") == "PLATAFORMA":
                agg["origem"] = "PLATAFORMA"
            if r.get("created_at") and (not agg.get("created_at") or r["created_at"] > agg["created_at"]):
                agg["created_at"] = r["created_at"]
            # Se houver status distintos entre os itens, destaca no cabeçalho
            statuses = {str(it.get("status_guia") or "").strip() for it in agg["itens"] if it.get("status_guia")}
            if len(statuses) > 1:
                agg["status_guia"] = "Múltiplos status"

    return [grouped[k] for k in ordered_keys]


def _fetch_solicitacoes_data(
    db: Session, current_user,
    created_at_start=None, created_at_end=None, carteirinha_id=None,
    id_convenio=None, status=None, senha=None, codigo_terapia=None,
    data_solicitacao_start=None, data_solicitacao_end=None,
    guia=None, guia_prestador=None, origem=None, agrupar: bool = False,
    limit: Optional[int] = None, skip: int = 0, return_total: bool = False,
):
    """Fonte de dados da aba 'solicitacoes', compartilhada entre list_guias e
    /guias/export: jobs em andamento + solicitacoes ainda sem guia
    correspondente em base_guias (a aba NÃO lista registros de base_guias)."""
    from sqlalchemy import and_, or_, exists
    from models import Solicitacao
    from dependencies import get_allowed_convenio_ids

    allowed_ids = get_allowed_convenio_ids(current_user)

    has_solicitacao_subq = exists().where(Solicitacao.job_id == Job.id)

    jobs_data = []
    job_query = db.query(Job, Carteirinha.paciente.label('nome_paciente'), Carteirinha.carteirinha.label('carteirinha_numero'))\
        .outerjoin(Carteirinha, Job.carteirinha_id == Carteirinha.id)
    if not current_user.is_admin:
        job_query = job_query.filter(Job.user_id == get_effective_user_id(current_user))
    if id_convenio:
        job_query = job_query.filter(Job.id_convenio == id_convenio)
    elif allowed_ids:
        job_query = job_query.filter(Job.id_convenio.in_(allowed_ids))
    if carteirinha_id:
        job_query = job_query.filter(Job.carteirinha_id == carteirinha_id)
    # Apenas jobs de solicitação de autorização (e sem registro já criado em solicitacoes)
    job_query = job_query.filter(
        Job.rotina.in_(_ROTINAS_SOLICITACAO),
        ~has_solicitacao_subq,
    )
    if status:
        status_lower = status.lower()
        if "pendente" in status_lower:
            job_query = job_query.filter(Job.status.in_(["pending", "processing"]))
        elif "negad" in status_lower:
            job_query = job_query.filter(Job.status == "error")
        else:
            job_query = job_query.filter(Job.id == -1)
    else:
        job_query = job_query.filter(Job.status.in_(["pending", "processing", "error"]))
    if created_at_start:
        job_query = job_query.filter(Job.updated_at >= created_at_start)
    if created_at_end:
        end_dt = datetime.combine(created_at_end, datetime.min.time()) + timedelta(days=1)
        job_query = job_query.filter(Job.updated_at < end_dt)
    # Filtro por data da solicitação: para jobs em andamento, a data da
    # solicitação é a criação do job
    if data_solicitacao_start:
        job_query = job_query.filter(Job.created_at >= datetime.combine(data_solicitacao_start, datetime.min.time()))
    if data_solicitacao_end:
        end_dt = datetime.combine(data_solicitacao_end, datetime.min.time()) + timedelta(days=1)
        job_query = job_query.filter(Job.created_at < end_dt)
    if origem and origem.strip().upper() != "PLATAFORMA":
        db_jobs = []
    elif guia_prestador and guia_prestador.strip():
        db_jobs = []
    else:
        db_jobs = job_query.order_by(Job.created_at.desc()).all()

    for job_row in db_jobs:
        job_obj = job_row[0]
        nome_paciente = job_row[1]
        carteirinha_numero = job_row[2]

        params = job_obj.params or {}
        if isinstance(params, str):
            try:
                import json
                params = json.loads(params)
            except Exception:
                params = {}
        elif not isinstance(params, dict):
            params = {}

        cod_terapia_job = str(
            params.get("codigoProcedimento_aut")
            or params.get("codigo")
            or params.get("codigo_procedimento")
            or ""
        )
        if codigo_terapia and codigo_terapia.lower() not in cod_terapia_job.lower():
            continue

        status_desc = job_obj.status
        if job_obj.status == "error" and job_obj.error_message:
            status_desc = f"Erro: {job_obj.error_message}"
        elif job_obj.status == "pending":
            status_desc = "Pendente (Fila)"
        elif job_obj.status == "processing":
            status_desc = "Processando"

        try:
            qtde_job = int(float(params.get("qtde") or params.get("quantidade") or params.get("qtde_solicitada") or 1))
        except (TypeError, ValueError):
            qtde_job = 1

        guia_job_label = f"Solicitação #{job_obj.id}"
        if guia and guia.strip().lower() not in guia_job_label.lower():
            continue

        loc_created = localize_datetime(job_obj.created_at) if job_obj.created_at else None
        loc_updated = localize_datetime(job_obj.updated_at) if job_obj.updated_at else None
        jobs_data.append({
            "id": f"job-{job_obj.id}",
            "carteirinha_id": job_obj.carteirinha_id,
            "id_convenio": job_obj.id_convenio,
            "cod_prestador": params.get("codigo_prestador") or params.get("cod_prestador") or "",
            "codigo_beneficiario": params.get("carteira") or carteirinha_numero or "",
            "guia": guia_job_label,
            "guia_prestador": "",
            "origem": "PLATAFORMA",
            "data_solicitacao": loc_created.date() if loc_created else None,
            "data_autorizacao": None,
            "senha": "",
            "status_guia": status_desc,
            "validade": None,
            "codigo_terapia": cod_terapia_job,
            "nome_terapia": params.get("nome_terapia") or params.get("especialidade") or "Solicitação em andamento...",
            "qtde_solicitada": qtde_job,
            "sessoes_autorizadas": 0,
            "sessoes_realizadas": 0,
            "saldo": 0,
            "created_at": loc_created,
            "updated_at": loc_updated,
            "nome_paciente": nome_paciente or "Paciente",
            "carteirinha_numero": carteirinha_numero or params.get("carteira") or ""
        })

    sol_query = db.query(
        Solicitacao,
        Carteirinha.paciente.label('nome_paciente'),
        Carteirinha.carteirinha.label('carteirinha_numero')
    ).select_from(Solicitacao)\
     .outerjoin(Carteirinha, and_(
         Solicitacao.carteirinha_id == Carteirinha.id,
         or_(
             Solicitacao.user_id == Carteirinha.user_id,
             Carteirinha.user_id.is_(None),
             Solicitacao.user_id.is_(None)
         )
     ))

    if not current_user.is_admin:
        sol_query = sol_query.filter(Solicitacao.user_id == get_effective_user_id(current_user))

    # Excluir guias autorizadas/liberadas e solicitações que já possuem guias correspondentes na base_guias para evitar duplicação.
    # guia autorizada = virou guia: sai da aba Solicitações. O casamento aceita
    # base_guias com user_id NULL (imports de tenant diverso) — antes essas
    # linhas vazavam para a listagem como "solicitações".
    has_base_guia_subq = exists().where(
        and_(
            BaseGuia.guia == Solicitacao.guia,
            BaseGuia.id_convenio == Solicitacao.id_convenio,
            BaseGuia.codigo_terapia == Solicitacao.codigo_terapia,
            or_(
                BaseGuia.user_id == Solicitacao.user_id,
                BaseGuia.user_id.is_(None)
            )
        )
    )
    sol_query = sol_query.filter(
        and_(
            ~or_(
                Solicitacao.status_solicitacao.ilike('%autorizad%'),
                Solicitacao.status_solicitacao.ilike('%liberad%')
            ),
            Solicitacao.base_guia_id.is_(None),
            ~has_base_guia_subq
        )
    )

    if id_convenio:
        sol_query = sol_query.filter(Solicitacao.id_convenio == id_convenio)
    elif allowed_ids:
        sol_query = sol_query.filter(Solicitacao.id_convenio.in_(allowed_ids))

    if created_at_start:
        sol_query = sol_query.filter(Solicitacao.updated_at >= created_at_start)
    if created_at_end:
        end_dt = datetime.combine(created_at_end, datetime.min.time()) + timedelta(days=1)
        sol_query = sol_query.filter(Solicitacao.updated_at < end_dt)
    # Filtro por intervalo da data da solicitação (coluna vinda da OP11)
    if data_solicitacao_start:
        sol_query = sol_query.filter(Solicitacao.data_solicitacao >= data_solicitacao_start)
    if data_solicitacao_end:
        sol_query = sol_query.filter(Solicitacao.data_solicitacao <= data_solicitacao_end)
    if carteirinha_id:
        sol_query = sol_query.filter(Solicitacao.carteirinha_id == carteirinha_id)
    if status:
        sol_query = sol_query.filter(_solicitacao_status_conditions(status))
    if senha:
        sol_query = sol_query.filter(Solicitacao.senha.ilike(f'%{senha}%'))
    if codigo_terapia:
        termo_sol_proc = f"%{codigo_terapia.strip()}%"
        sol_query = sol_query.filter(
            or_(
                Solicitacao.codigo_terapia.ilike(termo_sol_proc),
                Solicitacao.nome_terapia.ilike(termo_sol_proc),
            )
        )
    if guia:
        sol_query = sol_query.filter(Solicitacao.guia.ilike(f'%{guia.strip()}%'))
    if guia_prestador:
        sol_query = sol_query.filter(Solicitacao.guia_prestador.ilike(f'%{guia_prestador.strip()}%'))
    if origem:
        sol_query = sol_query.filter(Solicitacao.origem == origem.strip().upper())

    if agrupar:
        db_sols = sol_query.order_by(Solicitacao.created_at.desc()).all()
        solicitacoes_data = [_serialize_solicitacao_row(row[0], row[1], row[2]) for row in db_sols]
        combined = jobs_data + solicitacoes_data
        combined.sort(key=lambda x: x.get("created_at") or datetime.min, reverse=True)
        grouped_list = _group_solicitacoes_items(combined)
        total_grouped = len(grouped_list)
        if limit is not None:
            sliced = grouped_list[skip : skip + limit]
            return (sliced, total_grouped) if return_total else sliced
        return (grouped_list, total_grouped) if return_total else grouped_list

    if limit is not None:
        sol_total = sol_query.count()
        total_combined = len(jobs_data) + sol_total
        ordered_sol_q = sol_query.order_by(Solicitacao.created_at.desc())
        if not jobs_data:
            db_sols = ordered_sol_q.limit(limit).offset(skip).all()
            solicitacoes_data = [_serialize_solicitacao_row(row[0], row[1], row[2]) for row in db_sols]
            return (solicitacoes_data, total_combined) if return_total else solicitacoes_data
        db_sols = ordered_sol_q.limit(skip + limit).all()
        solicitacoes_data = [_serialize_solicitacao_row(row[0], row[1], row[2]) for row in db_sols]
        combined = jobs_data + solicitacoes_data
        combined.sort(key=lambda x: x.get("created_at") or datetime.min, reverse=True)
        sliced = combined[skip : skip + limit]
        return (sliced, total_combined) if return_total else sliced

    db_sols = sol_query.order_by(Solicitacao.created_at.desc()).all()

    solicitacoes_data = [_serialize_solicitacao_row(row[0], row[1], row[2]) for row in db_sols]

    combined = jobs_data + solicitacoes_data
    combined.sort(key=lambda x: x.get("created_at") or datetime.min, reverse=True)
    return (combined, len(combined)) if return_total else combined

@router.get("/")
def list_guias(
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
    created_at_start: Optional[date] = None, 
    created_at_end: Optional[date] = None,
    data_solicitacao_start: Optional[date] = None,
    data_solicitacao_end: Optional[date] = None,
    data_autorizacao_start: Optional[date] = None,
    data_autorizacao_end: Optional[date] = None,
    guia: Optional[str] = None,
    guia_prestador: Optional[str] = None,
    origem: Optional[str] = None,
    carteirinha_id: Optional[int] = None,
    id_convenio: Optional[int] = None,
    aba: Optional[str] = None,
    status: Optional[str] = None,
    senha: Optional[str] = None,
    codigo_terapia: Optional[str] = None,
    agrupar: bool = False,
    limit: int = 25,
    skip: int = 0,
    db: Session = Depends(get_db),
    current_user = Depends(get_current_user),
    background_tasks: BackgroundTasks = None
):
    from sqlalchemy import func, case, and_, or_
    from models import Agendamento
    
    # Montar parâmetros da consulta para gerar chave de cache única
    cache_params = {
        "start_date": str(start_date) if start_date else None,
        "end_date": str(end_date) if end_date else None,
        "created_at_start": str(created_at_start) if created_at_start else None,
        "created_at_end": str(created_at_end) if created_at_end else None,
        "data_solicitacao_start": str(data_solicitacao_start) if data_solicitacao_start else None,
        "data_solicitacao_end": str(data_solicitacao_end) if data_solicitacao_end else None,
        "data_autorizacao_start": str(data_autorizacao_start) if data_autorizacao_start else None,
        "data_autorizacao_end": str(data_autorizacao_end) if data_autorizacao_end else None,
        "guia": guia,
        "guia_prestador": guia_prestador,
        "origem": origem,
        "carteirinha_id": carteirinha_id,
        "id_convenio": id_convenio,
        "aba": aba,
        "status": status,
        "senha": senha,
        "codigo_terapia": codigo_terapia,
        "agrupar": agrupar,
        "limit": limit,
        "skip": skip
    }
    
    from cache import cache
    cached_res = cache.get(current_user.id, "guias", cache_params)
    if cached_res:
        return cached_res

    # NOTA: a sincronizacao das guias do worker roda no loop periodico do main.py
    # (run_guias_sync_loop, a cada 5s). Antes era disparada tambem a cada request
    # aqui, o que saturava conexoes do pool do Supabase e causava lentidao.

    from dependencies import get_allowed_convenio_ids
    allowed_ids = get_allowed_convenio_ids(current_user)
    if id_convenio and allowed_ids and id_convenio not in allowed_ids:
        raise HTTPException(status_code=403, detail="Sem permissão para este convênio.")

    if aba == "solicitacoes":
        guias_data, total = _fetch_solicitacoes_data(
            db, current_user,
            created_at_start=created_at_start,
            created_at_end=created_at_end,
            carteirinha_id=carteirinha_id,
            id_convenio=id_convenio,
            status=status,
            senha=senha,
            codigo_terapia=codigo_terapia,
            data_solicitacao_start=data_solicitacao_start,
            data_solicitacao_end=data_solicitacao_end,
            guia=guia,
            guia_prestador=guia_prestador,
            origem=origem,
            agrupar=agrupar,
            limit=limit,
            skip=skip,
            return_total=True,
        )
        res_payload = {"data": guias_data, "total": total, "skip": skip, "limit": limit}
        cache.set(current_user.id, "guias", cache_params, res_payload, ttl=30)
        return res_payload

    query = db.query(
        BaseGuia,
        Carteirinha.paciente.label('nome_paciente'),
        Carteirinha.carteirinha.label('carteirinha_numero')
    ).select_from(BaseGuia)\
     .outerjoin(Carteirinha, and_(
         BaseGuia.carteirinha_id == Carteirinha.id,
         or_(
             BaseGuia.user_id == Carteirinha.user_id,
             Carteirinha.user_id.is_(None),
             BaseGuia.user_id.is_(None)
         )
     ))
    
    if not current_user.is_admin:
        query = query.filter(BaseGuia.user_id == get_effective_user_id(current_user))
    
    if id_convenio:
        query = query.filter(BaseGuia.id_convenio == id_convenio)
    elif allowed_ids:
        query = query.filter(BaseGuia.id_convenio.in_(allowed_ids))
    
    if created_at_start:
        query = query.filter(BaseGuia.updated_at >= created_at_start)
    if created_at_end:
        # Inclusive end date (until end of day)
        end_dt = datetime.combine(created_at_end, datetime.min.time()) + timedelta(days=1)
        query = query.filter(BaseGuia.updated_at < end_dt)
    if data_autorizacao_start:
        query = query.filter(BaseGuia.data_autorizacao >= data_autorizacao_start)
    if data_autorizacao_end:
        query = query.filter(BaseGuia.data_autorizacao <= data_autorizacao_end)
    if guia:
        query = query.filter(BaseGuia.guia.ilike(f'%{guia.strip()}%'))
    if guia_prestador:
        query = query.filter(BaseGuia.guia_prestador.ilike(f'%{guia_prestador.strip()}%'))
    if origem:
        from sqlalchemy import exists as sa_exists
        from models import Solicitacao
        origem_norm = origem.strip().upper()
        query = query.filter(
            sa_exists().where(
                and_(
                    Solicitacao.origem == origem_norm,
                    or_(
                        Solicitacao.base_guia_id == BaseGuia.id,
                        and_(
                            Solicitacao.guia == BaseGuia.guia,
                            Solicitacao.id_convenio == BaseGuia.id_convenio,
                            Solicitacao.codigo_terapia == BaseGuia.codigo_terapia,
                        ),
                    ),
                )
            )
        )
    if carteirinha_id:
        query = query.filter(BaseGuia.carteirinha_id == carteirinha_id)
    if status:
        query = query.filter(BaseGuia.status_guia.ilike(f'%{status}%'))
    if senha:
        query = query.filter(BaseGuia.senha.ilike(f'%{senha}%'))
    if codigo_terapia:
        termo_proc = f"%{codigo_terapia.strip()}%"
        query = query.filter(
            or_(
                BaseGuia.codigo_terapia.ilike(termo_proc),
                BaseGuia.nome_terapia.ilike(termo_proc),
            )
        )
        
    if aba == "autorizadas":
        query = query.filter(
            or_(
                BaseGuia.status_guia.ilike('%autorizad%'),
                BaseGuia.status_guia.ilike('%liberad%')
            )
        )



    from sqlalchemy import inspect, String, cast
    base_guia_mapper = inspect(BaseGuia)

    if agrupar:
        # Agrupa itens de base_guias por Autorização (Guia / Senha autorizada), tolerante a espaços
        group_expr = func.coalesce(
            func.nullif(func.trim(BaseGuia.guia), ''),
            func.nullif(func.trim(BaseGuia.senha), ''),
            cast(BaseGuia.id, String),
        )
        grp_sub = (
            db.query(
                BaseGuia.id_convenio.label('g_conv'),
                group_expr.label('g_key'),
                func.max(BaseGuia.created_at).label('max_created'),
            )
            .select_from(BaseGuia)
        )
        if query.whereclause is not None:
            grp_sub = grp_sub.filter(query.whereclause)
        grp_sub = grp_sub.group_by(BaseGuia.id_convenio, group_expr)
        total = grp_sub.count()
        page_groups = (
            grp_sub.order_by(func.max(BaseGuia.created_at).desc())
            .limit(limit)
            .offset(skip)
            .all()
        )
        if not page_groups:
            res_payload = {"data": [], "total": total, "skip": skip, "limit": limit}
            cache.set(current_user.id, "guias", cache_params, res_payload, ttl=30)
            return res_payload

        pair_conds = [
            and_(
                BaseGuia.id_convenio == pg.g_conv if pg.g_conv is not None else BaseGuia.id_convenio.is_(None),
                group_expr == pg.g_key,
            )
            for pg in page_groups
        ]
        # Busca TODOS os itens das guias selecionadas na página (mesmo quando filtrado por codigo_terapia)
        items_q = db.query(
            BaseGuia,
            Carteirinha.paciente.label('nome_paciente'),
            Carteirinha.carteirinha.label('carteirinha_numero'),
        ).select_from(BaseGuia).outerjoin(
            Carteirinha,
            and_(
                BaseGuia.carteirinha_id == Carteirinha.id,
                or_(
                    BaseGuia.user_id == Carteirinha.user_id,
                    Carteirinha.user_id.is_(None),
                    BaseGuia.user_id.is_(None),
                ),
            ),
        )
        if not current_user.is_admin:
            items_q = items_q.filter(BaseGuia.user_id == get_effective_user_id(current_user))
        if aba == "autorizadas":
            items_q = items_q.filter(
                or_(
                    BaseGuia.status_guia.ilike('%autorizad%'),
                    BaseGuia.status_guia.ilike('%liberad%'),
                )
            )
        results = (
            items_q.filter(or_(*pair_conds))
            .order_by(BaseGuia.created_at.desc(), BaseGuia.id.asc())
            .all()
        )
    else:
        results = query.order_by(BaseGuia.created_at.desc()).limit(limit).offset(skip).all()

    # Agrega agendamentos apenas para as guias da página atual (evita full-table scan em agendamentos)
    guia_nums = list({row[0].guia for row in results if row[0].guia})
    guia_item_count = {}
    for row in results:
        if row[0].guia:
            guia_item_count[row[0].guia] = guia_item_count.get(row[0].guia, 0) + 1

    ag_counts = {}
    ag_proc_counts = {}
    if guia_nums:
        ag_q = db.query(
            Agendamento.numero_guia,
            Agendamento.cod_procedimento_aut,
            Agendamento.cod_procedimento_fat,
            func.sum(case((Agendamento.Status.in_(('Confirmado', 'Faturado', 'Faturamento Solicitado')), 1), else_=0)).label('q_realizadas'),
            func.sum(case((Agendamento.Status == 'A Confirmar', 1), else_=0)).label('q_a_confirmar'),
        ).filter(Agendamento.numero_guia.in_(guia_nums))
        if not current_user.is_admin:
            ag_q = ag_q.filter(Agendamento.user_id == get_effective_user_id(current_user))
        for g_num, c_aut, c_fat, q_r, q_ac in ag_q.group_by(
            Agendamento.numero_guia,
            Agendamento.cod_procedimento_aut,
            Agendamento.cod_procedimento_fat,
        ).all():
            qr_i, qac_i = int(q_r or 0), int(q_ac or 0)
            prev_r, prev_ac = ag_counts.get(g_num, (0, 0))
            ag_counts[g_num] = (prev_r + qr_i, prev_ac + qac_i)
            for c_code in {c_aut, c_fat}:
                if c_code:
                    pr, pac = ag_proc_counts.get((g_num, c_code), (0, 0))
                    ag_proc_counts[(g_num, c_code)] = (pr + qr_i, pac + qac_i)

    # Enriquecimento TISS da página atual (≤ limit linhas, sem N+1 e sem fan-out):
    # origem da solicitação (0125) + identificadores do documento/autorização (0128).
    from models import Solicitacao, GuiaDocumento, AutorizacaoHeader
    bg_ids = [row[0].id for row in results]
    doc_ids = list({row[0].guia_documento_id for row in results if row[0].guia_documento_id})
    aut_ids = list({row[0].autorizacao_id for row in results if row[0].autorizacao_id})

    origem_by_bg_id = {}
    origem_by_key = {}
    if results:
        sol_conds = []
        if bg_ids:
            sol_conds.append(Solicitacao.base_guia_id.in_(bg_ids))
        if guia_nums:
            sol_conds.append(Solicitacao.guia.in_(guia_nums))
        if sol_conds:
            sol_rows = db.query(
                Solicitacao.base_guia_id,
                Solicitacao.guia,
                Solicitacao.id_convenio,
                Solicitacao.codigo_terapia,
                Solicitacao.origem,
                Solicitacao.status_solicitacao,
            ).filter(or_(*sol_conds)).all()
            for s_bg_id, s_guia, s_conv, s_cod, s_orig, s_st in sol_rows:
                info = (s_orig, s_st)
                if s_bg_id:
                    # Prioriza PLATAFORMA caso haja mais de uma referência
                    prev = origem_by_bg_id.get(s_bg_id)
                    if not prev or s_orig == "PLATAFORMA":
                        origem_by_bg_id[s_bg_id] = info
                key = (s_guia, s_conv, s_cod)
                prev_k = origem_by_key.get(key)
                if not prev_k or s_orig == "PLATAFORMA":
                    origem_by_key[key] = info

    doc_map = {}
    if doc_ids:
        for d_id, g_princ, g_prest in db.query(
            GuiaDocumento.id, GuiaDocumento.guia_principal, GuiaDocumento.guia_prestador
        ).filter(GuiaDocumento.id.in_(doc_ids)).all():
            doc_map[d_id] = (g_princ, g_prest)

    aut_map = {}
    if aut_ids:
        for a_id, a_status in db.query(
            AutorizacaoHeader.id, AutorizacaoHeader.status
        ).filter(AutorizacaoHeader.id.in_(aut_ids)).all():
            aut_map[a_id] = a_status

    guias_data = []
    for row in results:
        guia_obj = row[0]
        nome_paciente = row[1]
        carteirinha_numero = row[2]
        if guia_obj.guia and guia_item_count.get(guia_obj.guia, 1) > 1 and guia_obj.codigo_terapia:
            q_realizadas, q_a_confirmar = ag_proc_counts.get((guia_obj.guia, guia_obj.codigo_terapia), (0, 0))
        else:
            q_realizadas, q_a_confirmar = ag_counts.get(guia_obj.guia, (0, 0))
        
        g_dict = {attr.key: getattr(guia_obj, attr.key) for attr in base_guia_mapper.column_attrs}
        g_dict['sessoes_realizadas'] = q_realizadas
        g_dict['nome_paciente'] = nome_paciente
        g_dict['carteirinha_numero'] = carteirinha_numero

        orig_info = origem_by_bg_id.get(guia_obj.id) or origem_by_key.get(
            (guia_obj.guia, guia_obj.id_convenio, guia_obj.codigo_terapia)
        )
        g_dict['origem'] = orig_info[0] if orig_info else None
        g_dict['status_solicitacao_item'] = orig_info[1] if orig_info else None

        g_princ, g_prest_doc = doc_map.get(guia_obj.guia_documento_id, (None, None))
        g_dict['guia_principal'] = g_princ
        if not g_dict.get('guia_prestador') and g_prest_doc:
            g_dict['guia_prestador'] = g_prest_doc
        g_dict['autorizacao_status'] = aut_map.get(guia_obj.autorizacao_id)
        
        # Localize datetimes
        g_dict['created_at'] = localize_datetime(g_dict.get('created_at'))
        g_dict['updated_at'] = localize_datetime(g_dict.get('updated_at'))
        g_dict['data_autorizacao'] = localize_datetime(g_dict.get('data_autorizacao'))
        g_dict['validade'] = localize_datetime(g_dict.get('validade'))
        
        auth = g_dict.get('sessoes_autorizadas') or 0
        g_dict['saldo'] = auth - (q_realizadas + q_a_confirmar)
        guias_data.append(g_dict)

    if agrupar:
        # Consolida os itens em 1 registro por Autorização mantendo a ordem da página
        grouped_aut = {}
        for item_dict in guias_data:
            g_conv = item_dict.get("id_convenio")
            g_key = (item_dict.get("guia") or "").strip() or (item_dict.get("senha") or "").strip() or str(item_dict["id"])
            pair = (g_conv, g_key)
            sub_item = {
                "id": item_dict["id"],
                "codigo_terapia": item_dict.get("codigo_terapia"),
                "nome_terapia": item_dict.get("nome_terapia"),
                "qtde_solicitada": int(item_dict.get("qtde_solicitada") or 0),
                "sessoes_autorizadas": int(item_dict.get("sessoes_autorizadas") or 0),
                "sessoes_realizadas": int(item_dict.get("sessoes_realizadas") or 0),
                "saldo": int(item_dict.get("saldo") or 0),
                "status_guia": item_dict.get("status_guia"),
                "data_autorizacao": item_dict.get("data_autorizacao"),
                "validade": item_dict.get("validade"),
            }
            if pair not in grouped_aut:
                lead = dict(item_dict)
                lead["qtd_itens"] = 1
                lead["qtde_solicitada"] = sub_item["qtde_solicitada"]
                lead["sessoes_autorizadas"] = sub_item["sessoes_autorizadas"]
                lead["itens"] = [sub_item]
                grouped_aut[pair] = lead
            else:
                agg = grouped_aut[pair]
                agg["qtd_itens"] += 1
                agg["qtde_solicitada"] += sub_item["qtde_solicitada"]
                agg["sessoes_autorizadas"] += sub_item["sessoes_autorizadas"]
                # q_realizadas/q_a_confirmar são por numero_guia da autorização: recalcula saldo sobre a soma autorizada
                q_real, q_aconf = ag_counts.get(agg.get("guia"), (0, 0))
                agg["sessoes_realizadas"] = q_real
                agg["saldo"] = agg["sessoes_autorizadas"] - (q_real + q_aconf)
                agg["itens"].append(sub_item)
                if not agg.get("senha") and item_dict.get("senha"):
                    agg["senha"] = item_dict.get("senha")
                if not agg.get("guia_prestador") and item_dict.get("guia_prestador"):
                    agg["guia_prestador"] = item_dict.get("guia_prestador")
                if item_dict.get("origem") == "PLATAFORMA":
                    agg["origem"] = "PLATAFORMA"
                if agg["qtde_solicitada"] > 0 and 0 < agg["sessoes_autorizadas"] < agg["qtde_solicitada"]:
                    agg["autorizacao_status"] = "PARCIAL"

        ordered_out = []
        for pg in page_groups:
            pair = (pg.g_conv, pg.g_key)
            if pair in grouped_aut:
                ordered_out.append(grouped_aut[pair])
        res_payload = {"data": ordered_out, "total": total, "skip": skip, "limit": limit}
        cache.set(current_user.id, "guias", cache_params, res_payload, ttl=30)
        return res_payload

    total = query.count()
        
    res_payload = {"data": guias_data, "total": total, "skip": skip, "limit": limit}
    cache.set(current_user.id, "guias", cache_params, res_payload, ttl=30)
    return res_payload


@router.get("/detalhe")
def detalhe_solicitacao_ou_autorizacao(
    tipo: str = Query(..., description="'solicitacao' ou 'autorizacao'"),
    id_convenio: Optional[int] = None,
    guia: Optional[str] = None,
    senha: Optional[str] = None,
    id_registro: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    """Retorna o cabeçalho completo e a lista de itens individuais de uma
    Solicitação (SOLICITACAO_ITENS) ou Autorização/Guia (AUTORIZACAO_ITENS +
    sessões executadas vinculadas)."""
    from sqlalchemy import and_, or_, case
    from dependencies import get_allowed_convenio_ids
    from models import (
        Agendamento,
        AutorizacaoHeader,
        Convenio,
        FaturamentoLote,
        GuiaDocumento,
        LoteConvenio,
        Solicitacao,
    )

    tipo_norm = (tipo or "").strip().lower()
    if tipo_norm not in ("solicitacao", "autorizacao"):
        raise HTTPException(status_code=400, detail="Parâmetro 'tipo' deve ser 'solicitacao' ou 'autorizacao'.")

    allowed_ids = get_allowed_convenio_ids(current_user)
    if id_convenio and allowed_ids and id_convenio not in allowed_ids:
        raise HTTPException(status_code=403, detail="Sem permissão para este convênio.")
    target_uid = get_effective_user_id(current_user)

    # Caso especial: job na fila ainda sem registro em public.solicitacoes
    if tipo_norm == "solicitacao" and id_registro and str(id_registro).startswith("job-"):
        try:
            jid = int(str(id_registro).replace("job-", ""))
        except ValueError:
            raise HTTPException(status_code=400, detail="id_registro de job inválido.")
        jq = db.query(Job).filter(Job.id == jid)
        if not current_user.is_admin:
            jq = jq.filter(Job.user_id == target_uid)
        job_obj = jq.first()
        if not job_obj:
            raise HTTPException(status_code=404, detail="Job de solicitação não encontrado.")

        import json as _json
        params = job_obj.params or {}
        if isinstance(params, str):
            try:
                params = _json.loads(params)
            except Exception:
                params = {}
        elif not isinstance(params, dict):
            params = {}

        cart = db.query(Carteirinha).filter(Carteirinha.id == job_obj.carteirinha_id).first() if job_obj.carteirinha_id else None
        conv = db.query(Convenio).filter(Convenio.id_convenio == job_obj.id_convenio).first() if job_obj.id_convenio else None
        cod_t = str(params.get("codigoProcedimento_aut") or params.get("codigo") or params.get("codigo_procedimento") or "")
        try:
            qt_j = int(float(params.get("qtde") or params.get("quantidade") or params.get("qtde_solicitada") or 1))
        except (TypeError, ValueError):
            qt_j = 1
        st_j = (
            f"Erro: {job_obj.error_message}" if (job_obj.status == "error" and job_obj.error_message)
            else "Pendente (Fila)" if job_obj.status == "pending"
            else "Processando" if job_obj.status == "processing"
            else job_obj.status
        )
        dt_sol = localize_datetime(job_obj.created_at).date() if job_obj.created_at else None
        return {
            "tipo": "solicitacao",
            "cabecalho": {
                "id_convenio": job_obj.id_convenio,
                "nome_convenio": conv.nome if conv else None,
                "registro_ans": conv.registro_ans if conv else None,
                "guia": f"Solicitação #{job_obj.id}",
                "guia_prestador": None,
                "guia_principal": None,
                "senha": None,
                "origem": "PLATAFORMA",
                "status": st_j,
                "data_solicitacao": dt_sol,
                "data_autorizacao": None,
                "validade": None,
                "cod_prestador": params.get("codigo_prestador") or params.get("cod_prestador"),
                "paciente": cart.paciente if cart else "Paciente",
                "carteirinha": (cart.carteirinha if cart else None) or params.get("carteira"),
                "cns": cart.cns if cart else None,
                "codigo_beneficiario": cart.codigo_beneficiario if cart else None,
                "cid": params.get("cid") or (cart.cid if cart else None),
                "observacao": params.get("observacao") or params.get("justificativa"),
                "job_id": job_obj.id,
                "qtd_itens": 1,
                "total_solicitado": qt_j,
                "total_autorizado": 0,
                "total_executado": 0,
                "saldo_total": 0,
            },
            "itens": [
                {
                    "id": f"job-{job_obj.id}",
                    "codigo_terapia": cod_t,
                    "nome_terapia": params.get("nome_terapia") or params.get("especialidade") or "Solicitação em fila",
                    "qtde_solicitada": qt_j,
                    "sessoes_autorizadas": 0,
                    "sessoes_realizadas": 0,
                    "sessoes_a_confirmar": 0,
                    "saldo": 0,
                    "status": st_j,
                    "data_solicitacao": dt_sol,
                    "data_autorizacao": None,
                    "validade": None,
                    "fonte": "job",
                }
            ],
            "execucoes": [],
            "total_execucoes": 0,
        }

    # Resolve Solicitação ou Autorização no banco
    raw_guia = (guia or "").strip()
    guia_clean = raw_guia if raw_guia and raw_guia not in ("—", "-") else None
    raw_senha = (senha or "").strip()
    senha_clean = raw_senha if raw_senha and raw_senha not in ("—", "-") else None
    rec_id_int = int(id_registro) if (id_registro and str(id_registro).isdigit()) else None

    def _apply_sol_tenant(q_sol):
        if not current_user.is_admin:
            q_sol = q_sol.filter(or_(Solicitacao.user_id == target_uid, Solicitacao.user_id.is_(None)))
        if id_convenio:
            q_sol = q_sol.filter(Solicitacao.id_convenio == id_convenio)
        elif allowed_ids:
            q_sol = q_sol.filter(Solicitacao.id_convenio.in_(allowed_ids))
        return q_sol

    def _apply_bg_tenant(q_bg):
        if not current_user.is_admin:
            q_bg = q_bg.filter(or_(BaseGuia.user_id == target_uid, BaseGuia.user_id.is_(None)))
        if id_convenio:
            q_bg = q_bg.filter(BaseGuia.id_convenio == id_convenio)
        elif allowed_ids:
            q_bg = q_bg.filter(BaseGuia.id_convenio.in_(allowed_ids))
        return q_bg

    sol_rows = []
    bg_rows = []

    if tipo_norm == "solicitacao":
        if guia_clean:
            sol_rows = (
                _apply_sol_tenant(db.query(Solicitacao))
                .filter(func.trim(Solicitacao.guia) == guia_clean)
                .order_by(Solicitacao.id.asc())
                .all()
            )
        if not sol_rows and rec_id_int:
            anchor = _apply_sol_tenant(db.query(Solicitacao)).filter(Solicitacao.id == rec_id_int).first()
            if anchor:
                if anchor.guia and anchor.guia.strip():
                    guia_clean = anchor.guia.strip()
                    id_convenio = id_convenio or anchor.id_convenio
                    sol_rows = (
                        _apply_sol_tenant(db.query(Solicitacao))
                        .filter(func.trim(Solicitacao.guia) == guia_clean)
                        .order_by(Solicitacao.id.asc())
                        .all()
                    )
                else:
                    sol_rows = [anchor]
        if not guia_clean and not rec_id_int and not senha_clean:
            raise HTTPException(status_code=400, detail="Informe 'guia', 'senha' ou 'id_registro'.")
        if not sol_rows and senha_clean:
            sol_rows = (
                _apply_sol_tenant(db.query(Solicitacao))
                .filter(func.trim(Solicitacao.senha) == senha_clean)
                .order_by(Solicitacao.id.asc())
                .all()
            )
            if sol_rows and not guia_clean and sol_rows[0].guia:
                guia_clean = sol_rows[0].guia.strip()

        # Inclui também itens dessa mesma guia que já tenham sido autorizados em base_guias (autorização parcial/promovida)
        if guia_clean:
            bg_rows = (
                _apply_bg_tenant(db.query(BaseGuia))
                .filter(func.trim(BaseGuia.guia) == guia_clean)
                .order_by(BaseGuia.id.asc())
                .all()
            )
    else:
        if guia_clean:
            bg_rows = (
                _apply_bg_tenant(db.query(BaseGuia))
                .filter(func.trim(BaseGuia.guia) == guia_clean)
                .order_by(BaseGuia.id.asc())
                .all()
            )
        if not bg_rows and senha_clean:
            bg_rows = (
                _apply_bg_tenant(db.query(BaseGuia))
                .filter(func.trim(BaseGuia.senha) == senha_clean)
                .order_by(BaseGuia.id.asc())
                .all()
            )
        if not bg_rows and rec_id_int:
            anchor = _apply_bg_tenant(db.query(BaseGuia)).filter(BaseGuia.id == rec_id_int).first()
            if anchor:
                id_convenio = id_convenio or anchor.id_convenio
                if anchor.guia and anchor.guia.strip():
                    guia_clean = anchor.guia.strip()
                    bg_rows = (
                        _apply_bg_tenant(db.query(BaseGuia))
                        .filter(func.trim(BaseGuia.guia) == guia_clean)
                        .order_by(BaseGuia.id.asc())
                        .all()
                    )
                elif anchor.senha and anchor.senha.strip():
                    senha_clean = anchor.senha.strip()
                    bg_rows = (
                        _apply_bg_tenant(db.query(BaseGuia))
                        .filter(func.trim(BaseGuia.senha) == senha_clean)
                        .order_by(BaseGuia.id.asc())
                        .all()
                    )
                else:
                    bg_rows = [anchor]
        if not guia_clean and not senha_clean and not rec_id_int:
            raise HTTPException(status_code=400, detail="Informe 'guia', 'senha' ou 'id_registro'.")

        if not guia_clean and bg_rows and bg_rows[0].guia:
            guia_clean = bg_rows[0].guia.strip()
        if guia_clean:
            sol_rows = (
                _apply_sol_tenant(db.query(Solicitacao))
                .filter(func.trim(Solicitacao.guia) == guia_clean)
                .order_by(Solicitacao.id.asc())
                .all()
            )

    # Fallback para guias históricas presentes apenas em agendamentos (ex.: 279 guias órfãs do F0)
    if not sol_rows and not bg_rows and guia_clean:
        ag_orf_q = db.query(Agendamento).filter(func.trim(Agendamento.numero_guia) == guia_clean)
        if id_convenio:
            ag_orf_q = ag_orf_q.filter(Agendamento.id_convenio == id_convenio)
        elif allowed_ids:
            ag_orf_q = ag_orf_q.filter(Agendamento.id_convenio.in_(allowed_ids))
        if not current_user.is_admin:
            ag_orf_q = ag_orf_q.filter(Agendamento.user_id == target_uid)
        orf_rows = (
            ag_orf_q.order_by(Agendamento.data.desc().nulls_last(), Agendamento.id_agendamento.desc())
            .limit(50)
            .all()
        )
        if orf_rows:
            lead_ag = orf_rows[0]
            conv_orf = db.query(Convenio).filter(Convenio.id_convenio == lead_ag.id_convenio).first() if lead_ag.id_convenio else None
            proc_agg = {}
            exec_orf = []
            for a in orf_rows:
                is_exec = a.Status in ("Confirmado", "Faturado", "Faturamento Solicitado")
                cod_p = a.cod_procedimento_fat or a.cod_procedimento_aut or "—"
                entry = proc_agg.setdefault(
                    cod_p,
                    {
                        "id": f"ag-proc-{cod_p}",
                        "codigo_terapia": cod_p,
                        "nome_terapia": a.nome_procedimento or "Procedimento executado",
                        "qtde_solicitada": 0,
                        "sessoes_autorizadas": 0,
                        "sessoes_realizadas": 0,
                        "sessoes_a_confirmar": 0,
                        "saldo": 0,
                        "status": "Histórico (sem cadastro em base_guias)",
                        "data_solicitacao": None,
                        "data_autorizacao": None,
                        "validade": None,
                        "fonte": "agendamentos",
                    },
                )
                if is_exec:
                    entry["sessoes_realizadas"] += 1
                    exec_orf.append({
                        "id_agendamento": a.id_agendamento,
                        "data": a.data,
                        "hora_inicio": str(a.hora_inicio)[:5] if a.hora_inicio else None,
                        "nome_profissional": a.Nome_profissional,
                        "codigo_procedimento": cod_p,
                        "nome_procedimento": a.nome_procedimento,
                        "valor": float(a.valor_procedimento or 0.0),
                        "status": a.Status,
                        "faturamento": None,
                    })
                elif a.Status == "A Confirmar":
                    entry["sessoes_a_confirmar"] += 1
            itens_orf = list(proc_agg.values())
            tot_exec_orf = sum(it["sessoes_realizadas"] for it in itens_orf)
            return {
                "tipo": tipo_norm,
                "cabecalho": {
                    "id_convenio": lead_ag.id_convenio,
                    "nome_convenio": (conv_orf.nome if conv_orf else None) or lead_ag.nome_convenio,
                    "registro_ans": conv_orf.registro_ans if conv_orf else None,
                    "guia": guia_clean,
                    "guia_prestador": None,
                    "guia_principal": None,
                    "senha": senha_clean,
                    "origem": None,
                    "status": "Guia histórica (sem registro em base_guias)",
                    "data_solicitacao": None,
                    "data_autorizacao": None,
                    "validade": None,
                    "cod_prestador": lead_ag.cod_prestador,
                    "paciente": lead_ag.Nome_Paciente,
                    "carteirinha": lead_ag.carteirinha,
                    "cns": None,
                    "codigo_beneficiario": lead_ag.carteirinha,
                    "cid": None,
                    "observacao": "Guia referenciada nos agendamentos sem linha correspondente em base_guias.",
                    "job_id": None,
                    "qtd_itens": len(itens_orf),
                    "total_solicitado": 0,
                    "total_autorizado": 0,
                    "total_executado": tot_exec_orf,
                    "saldo_total": 0,
                },
                "itens": itens_orf,
                "execucoes": exec_orf,
                "total_execucoes": len(exec_orf),
            }

    if not sol_rows and not bg_rows:
        raise HTTPException(status_code=404, detail="Registro não encontrado.")

    lead = bg_rows[0] if (tipo_norm == "autorizacao" and bg_rows) else (sol_rows[0] if sol_rows else bg_rows[0])
    conv_id = lead.id_convenio
    conv = db.query(Convenio).filter(Convenio.id_convenio == conv_id).first() if conv_id else None
    cart = db.query(Carteirinha).filter(Carteirinha.id == lead.carteirinha_id).first() if lead.carteirinha_id else None

    doc = None
    aut_hdr = None
    for b in bg_rows:
        if b.guia_documento_id and not doc:
            doc = db.query(GuiaDocumento).filter(GuiaDocumento.id == b.guia_documento_id).first()
        if b.autorizacao_id and not aut_hdr:
            aut_hdr = db.query(AutorizacaoHeader).filter(AutorizacaoHeader.id == b.autorizacao_id).first()

    # Contagem de execuções por procedimento e lista de sessões executadas vinculadas à guia
    execucoes_list = []
    total_execucoes = 0
    exec_by_proc = {}
    q_real_total = 0
    q_aconf_total = 0

    if guia_clean:
        ag_base = db.query(Agendamento).filter(Agendamento.numero_guia == guia_clean)
        if conv_id:
            ag_base = ag_base.filter(Agendamento.id_convenio == conv_id)
        if not current_user.is_admin:
            ag_base = ag_base.filter(Agendamento.user_id == target_uid)

        for st_val, cod_aut, cod_fat, cnt in (
            db.query(
                Agendamento.Status,
                Agendamento.cod_procedimento_aut,
                Agendamento.cod_procedimento_fat,
                func.count(Agendamento.id_agendamento),
            )
            .filter(
                Agendamento.numero_guia == guia_clean,
                *( [Agendamento.id_convenio == conv_id] if conv_id else [] ),
                *( [Agendamento.user_id == target_uid] if not current_user.is_admin else [] ),
            )
            .group_by(Agendamento.Status, Agendamento.cod_procedimento_aut, Agendamento.cod_procedimento_fat)
            .all()
        ):
            is_exec = st_val in ("Confirmado", "Faturado", "Faturamento Solicitado")
            is_aconf = st_val == "A Confirmar"
            if is_exec:
                q_real_total += int(cnt)
            elif is_aconf:
                q_aconf_total += int(cnt)
            for c_code in {cod_aut, cod_fat}:
                if c_code:
                    cur_r, cur_a = exec_by_proc.get(c_code, (0, 0))
                    exec_by_proc[c_code] = (
                        cur_r + (int(cnt) if is_exec else 0),
                        cur_a + (int(cnt) if is_aconf else 0),
                    )

        exec_q = ag_base.filter(Agendamento.Status.in_(("Confirmado", "Faturado", "Faturamento Solicitado")))
        total_execucoes = exec_q.count()
        recent_ags = (
            exec_q.order_by(Agendamento.data.desc().nulls_last(), Agendamento.hora_inicio.desc().nulls_last())
            .limit(50)
            .all()
        )
        ag_ids = [a.id_agendamento for a in recent_ags]
        fat_by_ag = {}
        if ag_ids:
            for fl, num_lote in (
                db.query(FaturamentoLote, LoteConvenio.numero_lote)
                .outerjoin(LoteConvenio, FaturamentoLote.id_lote == LoteConvenio.id_lote)
                .filter(FaturamentoLote.agendamento_id.in_(ag_ids))
                .all()
            ):
                fat_by_ag[fl.agendamento_id] = {
                    "id_lote": fl.id_lote,
                    "numero_lote": num_lote,
                    "status_conferencia": fl.status_conferencia,
                }
        for a in recent_ags:
            execucoes_list.append({
                "id_agendamento": a.id_agendamento,
                "data": a.data,
                "hora_inicio": str(a.hora_inicio)[:5] if a.hora_inicio else None,
                "nome_profissional": a.Nome_profissional,
                "codigo_procedimento": a.cod_procedimento_fat or a.cod_procedimento_aut,
                "nome_procedimento": a.nome_procedimento,
                "valor": float(a.valor_procedimento or 0.0),
                "status": a.Status,
                "faturamento": fat_by_ag.get(a.id_agendamento),
            })

    # Monta os itens sem duplicar procedimentos quando coexiste solicitacoes + base_guias
    itens_out = []
    seen_codes = set()
    if tipo_norm == "autorizacao":
        for b in bg_rows:
            cod = b.codigo_terapia or ""
            seen_codes.add(cod)
            r_proc, a_proc = exec_by_proc.get(cod, (0, 0))
            if len(bg_rows) == 1 and r_proc == 0 and q_real_total > 0:
                r_proc, a_proc = q_real_total, q_aconf_total
            qt_aut = int(b.sessoes_autorizadas or 0)
            itens_out.append({
                "id": b.id,
                "codigo_terapia": b.codigo_terapia,
                "nome_terapia": b.nome_terapia,
                "qtde_solicitada": int(b.qtde_solicitada or 0),
                "sessoes_autorizadas": qt_aut,
                "sessoes_realizadas": r_proc,
                "sessoes_a_confirmar": a_proc,
                "saldo": qt_aut - (r_proc + a_proc),
                "status": b.status_guia or "Autorizado",
                "data_solicitacao": b.data_solicitacao,
                "data_autorizacao": b.data_autorizacao,
                "validade": b.validade,
                "fonte": "base_guias",
            })
        # Se a solicitação original tinha outros itens que foram negados/pendentes, anexa para visão integral
        for s in sol_rows:
            if (s.codigo_terapia or "") not in seen_codes:
                itens_out.append({
                    "id": f"sol-{s.id}",
                    "codigo_terapia": s.codigo_terapia,
                    "nome_terapia": s.nome_terapia,
                    "qtde_solicitada": int(s.qtde_solicitada or 0),
                    "sessoes_autorizadas": int(s.sessoes_autorizadas or 0),
                    "sessoes_realizadas": 0,
                    "sessoes_a_confirmar": 0,
                    "saldo": 0,
                    "status": s.status_solicitacao or "Pendente",
                    "data_solicitacao": s.data_solicitacao,
                    "data_autorizacao": s.data_autorizacao,
                    "validade": s.validade,
                    "fonte": "solicitacoes",
                })
    else:
        bg_by_cod = {(b.codigo_terapia or ""): b for b in bg_rows}
        for s in sol_rows:
            cod = s.codigo_terapia or ""
            seen_codes.add(cod)
            b_match = bg_by_cod.get(cod)
            qt_aut = int((b_match.sessoes_autorizadas if b_match else s.sessoes_autorizadas) or 0)
            r_proc, a_proc = exec_by_proc.get(cod, (0, 0)) if b_match else (0, 0)
            itens_out.append({
                "id": s.id,
                "codigo_terapia": s.codigo_terapia,
                "nome_terapia": s.nome_terapia or (b_match.nome_terapia if b_match else None),
                "qtde_solicitada": int(s.qtde_solicitada or (b_match.qtde_solicitada if b_match else 0) or 0),
                "sessoes_autorizadas": qt_aut,
                "sessoes_realizadas": r_proc,
                "sessoes_a_confirmar": a_proc,
                "saldo": (qt_aut - (r_proc + a_proc)) if b_match else qt_aut,
                "status": (b_match.status_guia if b_match else s.status_solicitacao) or "Pendente",
                "data_solicitacao": s.data_solicitacao or (b_match.data_solicitacao if b_match else None),
                "data_autorizacao": (b_match.data_autorizacao if b_match else s.data_autorizacao),
                "validade": (b_match.validade if b_match else s.validade),
                "fonte": "base_guias" if b_match else "solicitacoes",
            })
        for b in bg_rows:
            if (b.codigo_terapia or "") not in seen_codes:
                r_proc, a_proc = exec_by_proc.get(b.codigo_terapia or "", (0, 0))
                qt_aut = int(b.sessoes_autorizadas or 0)
                itens_out.append({
                    "id": f"bg-{b.id}",
                    "codigo_terapia": b.codigo_terapia,
                    "nome_terapia": b.nome_terapia,
                    "qtde_solicitada": int(b.qtde_solicitada or 0),
                    "sessoes_autorizadas": qt_aut,
                    "sessoes_realizadas": r_proc,
                    "sessoes_a_confirmar": a_proc,
                    "saldo": qt_aut - (r_proc + a_proc),
                    "status": b.status_guia or "Autorizado",
                    "data_solicitacao": b.data_solicitacao,
                    "data_autorizacao": b.data_autorizacao,
                    "validade": b.validade,
                    "fonte": "base_guias",
                })

    origem_resolved = None
    for s in sol_rows:
        if s.origem == "PLATAFORMA":
            origem_resolved = "PLATAFORMA"
            break
        if not origem_resolved and s.origem:
            origem_resolved = s.origem

    sol_ref = sol_rows[0] if sol_rows else None
    bg_ref = bg_rows[0] if bg_rows else None

    total_sol = sum(it["qtde_solicitada"] for it in itens_out)
    total_aut = sum(it["sessoes_autorizadas"] for it in itens_out)
    saldo_total = total_aut - (q_real_total + q_aconf_total) if bg_rows else total_aut

    status_cab = (
        (aut_hdr.status if aut_hdr else None)
        or (bg_ref.status_guia if (tipo_norm == "autorizacao" and bg_ref) else None)
        or (sol_ref.status_solicitacao if sol_ref else None)
        or "Autorizado"
    )

    return {
        "tipo": tipo_norm,
        "cabecalho": {
            "id_convenio": conv_id,
            "nome_convenio": conv.nome if conv else None,
            "registro_ans": conv.registro_ans if conv else None,
            "guia": guia_clean or (bg_ref.guia if bg_ref else None) or (sol_ref.guia if sol_ref else None),
            "guia_prestador": (
                (bg_ref.guia_prestador if bg_ref else None)
                or (doc.guia_prestador if doc else None)
                or (sol_ref.guia_prestador if sol_ref else None)
            ),
            "guia_principal": doc.guia_principal if doc else None,
            "senha": (bg_ref.senha if bg_ref else None) or (sol_ref.senha if sol_ref else None),
            "origem": origem_resolved,
            "status": status_cab,
            "data_solicitacao": (sol_ref.data_solicitacao if sol_ref else None) or (bg_ref.data_solicitacao if bg_ref else None),
            "data_autorizacao": (bg_ref.data_autorizacao if bg_ref else None) or (sol_ref.data_autorizacao if sol_ref else None),
            "validade": (bg_ref.validade if bg_ref else None) or (sol_ref.validade if sol_ref else None),
            "cod_prestador": bg_ref.cod_prestador if bg_ref else None,
            "paciente": cart.paciente if cart else None,
            "carteirinha": cart.carteirinha if cart else None,
            "cns": cart.cns if cart else None,
            "codigo_beneficiario": (cart.codigo_beneficiario if cart else None) or (bg_ref.codigo_beneficiario if bg_ref else None),
            "cid": (sol_ref.paciente_CID if sol_ref else None) or (cart.cid if cart else None),
            "observacao": sol_ref.observacao if sol_ref else None,
            "job_id": sol_ref.job_id if sol_ref else None,
            "qtd_itens": len(itens_out),
            "total_solicitado": total_sol,
            "total_autorizado": total_aut,
            "total_executado": q_real_total,
            "saldo_total": saldo_total,
        },
        "itens": itens_out,
        "execucoes": execucoes_list,
        "total_execucoes": total_execucoes,
    }


@router.get("/anexos/view")
def view_guia_anexo(
    storage_key: str = Query(..., description="Chave do anexo no storage (ex.: ipasgo_guias/27741200/arquivo.pdf)"),
    nome: Optional[str] = Query(None),
    download: bool = Query(False),
    token: Optional[str] = Query(None),
    authorization: Optional[str] = Header(None),
    db: Session = Depends(get_db),
):
    """Stream autenticado de anexo de guia do IPASGO armazenado no Storage/local."""
    import os
    from routes.docs_rm import resolve_user_for_view
    from services import storage_service
    from media_utils import infer_media_type

    resolve_user_for_view(token, authorization, db)

    clean_key = (storage_key or "").strip().lstrip("/")
    if not clean_key.startswith("ipasgo_guias/") or ".." in clean_key:
        raise HTTPException(status_code=400, detail="Chave de anexo inválida.")

    content = None
    if storage_service.is_enabled():
        try:
            content = storage_service.get_object_bytes(storage_service.BUCKET_ANEXOS, clean_key)
        except Exception:
            content = None

    if content is None:
        local_path = os.path.join("uploads", "anexos", *clean_key.split("/"))
        if os.path.isfile(local_path):
            with open(local_path, "rb") as f:
                content = f.read()

    if content is None:
        nome_obj = os.path.basename(clean_key)
        if nome_obj.startswith("guia_") and nome_obj.endswith(".pdf"):
            # PDF oficial da guia (OP12): ausente até a importação/atualização da guia
            raise HTTPException(
                status_code=404,
                detail=(
                    "PDF da guia ainda não armazenado. Importe ou atualize a guia: "
                    "a OP12 baixa o PDF oficial do portal e o disponibiliza aqui."
                ),
            )
        raise HTTPException(status_code=404, detail="Anexo ainda não sincronizado no storage. Atualize a guia para baixar.")

    filename = os.path.basename(nome or clean_key).replace('"', "")
    disposition = "attachment" if download else "inline"
    return Response(
        content=content,
        media_type=infer_media_type(filename),
        headers={"Content-Disposition": f'{disposition}; filename="{filename}"'},
    )

@router.get("/export")
def export_guias(
    created_at_start: Optional[str] = Query(None, description="Start Date (YYYY-MM-DD)"),
    created_at_end: Optional[str] = Query(None, description="End Date (YYYY-MM-DD)"),
    data_solicitacao_start: Optional[str] = Query(None, description="Data Solicitação início (YYYY-MM-DD)"),
    data_solicitacao_end: Optional[str] = Query(None, description="Data Solicitação fim (YYYY-MM-DD)"),
    data_autorizacao_start: Optional[str] = Query(None, description="Data Autorização início (YYYY-MM-DD)"),
    data_autorizacao_end: Optional[str] = Query(None, description="Data Autorização fim (YYYY-MM-DD)"),
    guia: Optional[str] = Query(None, description="Filter by Guia"),
    guia_prestador: Optional[str] = Query(None, description="Filter by Guia Prestador"),
    origem: Optional[str] = Query(None, description="Filter by Origem TISS"),
    carteirinha_id: Optional[int] = Query(None, description="Filter by Carteirinha ID"),
    id_convenio: Optional[int] = Query(None, description="Filter by Convenio ID"),
    aba: Optional[str] = Query(None, description="Filter by ABA (autorizadas/solicitacoes)"),
    status: Optional[str] = Query(None, description="Filter by status"),
    senha: Optional[str] = Query(None, description="Filter by senha"),
    codigo_terapia: Optional[str] = Query(None, description="Filter by codigo terapia"),
    db: Session = Depends(get_db),
    current_user = Depends(get_current_user)
):
    # Optimized Excel Generation
    try:
        wb = Workbook(write_only=True)
        ws = wb.create_sheet("Guias")
        
        headers = ["Carteirinha", "Paciente", "Guia", "Senha", "Status", "Data Solicitacao", 
                   "Data Autorizacao", "Codigo", "Qtde Solicit", "Qtde Aut", "Validade", "abrev_area", "Data Importacao"]
        ws.append(headers)
        
        # Helper to format date
        def fmt_date(d):
            return d.strftime("%d/%m/%Y") if d else ""

        
        print("DEBUG: Executing Query with raw tuples...")
        # Use yield_per to reduce memory overhead and tuple selection to avoid N+1 and lazy loading issues
        from sqlalchemy import and_ as and_exp

        # Join com procedimentos deduplicado: (codigo_procedimento, id_convenio)
        # NÃO tem constraint única — cadastros repetidos (ex.: ids 5/153, 7/154,
        # 8/155 do convênio 6) multiplicavam cada guia correspondente no Excel
        # (fan-out do outerjoin, sem DISTINCT). A subquery agrega uma linha por
        # código+convênio; o join com areas_atuacao segue por PK (1:1).
        proc_area_sub = db.query(
            Procedimento.codigo_procedimento.label("codigo_procedimento"),
            Procedimento.id_convenio.label("id_convenio"),
            func.min(Procedimento.id_area).label("id_area"),
        ).group_by(
            Procedimento.codigo_procedimento,
            Procedimento.id_convenio
        ).subquery()

        query = db.query(
            Carteirinha.carteirinha,         # 0
            Carteirinha.paciente,            # 1
            BaseGuia.guia,                   # 2
            BaseGuia.data_autorizacao,       # 3
            BaseGuia.senha,                  # 4
            BaseGuia.validade,               # 5
            BaseGuia.codigo_terapia,         # 6
            BaseGuia.qtde_solicitada,        # 7
            BaseGuia.sessoes_autorizadas,    # 8
            BaseGuia.created_at,             # 9
            BaseGuia.codigo_beneficiario,    # 10
            BaseGuia.status_guia,            # 11
            BaseGuia.data_solicitacao,       # 12
            AreaAtuacao.abrev                # 13
        ).select_from(BaseGuia)\
         .outerjoin(Carteirinha, BaseGuia.carteirinha_id == Carteirinha.id)\
         .outerjoin(proc_area_sub, and_exp(
             BaseGuia.codigo_terapia == proc_area_sub.c.codigo_procedimento,
             BaseGuia.id_convenio == proc_area_sub.c.id_convenio
         ))\
         .outerjoin(AreaAtuacao, proc_area_sub.c.id_area == AreaAtuacao.id_area)\
         .distinct()\
         .order_by(BaseGuia.guia, BaseGuia.codigo_terapia)

        # Isolation: if user has a convenio, only show guias from that convenio
        from dependencies import get_allowed_convenio_ids
        allowed_ids = get_allowed_convenio_ids(current_user)
        
        if not current_user.is_admin:
            query = query.filter(BaseGuia.user_id == get_effective_user_id(current_user))
        
        if id_convenio:
            if allowed_ids and id_convenio not in allowed_ids:
                 raise HTTPException(status_code=403, detail="Sem permissão para este convênio.")
            query = query.filter(BaseGuia.id_convenio == id_convenio)
        elif allowed_ids:
            query = query.filter(BaseGuia.id_convenio.in_(allowed_ids))

        if created_at_start:
            dt_ini = _parse_iso_date(created_at_start)
            if dt_ini:
                query = query.filter(BaseGuia.updated_at >= dt_ini)
        if created_at_end:
            dt_fim = _parse_iso_date(created_at_end)
            if dt_fim:
                end_dt = datetime.combine(dt_fim, datetime.min.time()) + timedelta(days=1)
                query = query.filter(BaseGuia.updated_at < end_dt)
        if data_autorizacao_start:
            dt_aut_ini = _parse_iso_date(data_autorizacao_start)
            if dt_aut_ini:
                query = query.filter(BaseGuia.data_autorizacao >= dt_aut_ini)
        if data_autorizacao_end:
            dt_aut_fim = _parse_iso_date(data_autorizacao_end)
            if dt_aut_fim:
                query = query.filter(BaseGuia.data_autorizacao <= dt_aut_fim)
        if guia:
            query = query.filter(BaseGuia.guia.ilike(f'%{guia.strip()}%'))
        if guia_prestador:
            query = query.filter(BaseGuia.guia_prestador.ilike(f'%{guia_prestador.strip()}%'))
        if origem:
            from sqlalchemy import exists as sa_exists, or_ as or_exp
            from models import Solicitacao
            origem_norm = origem.strip().upper()
            query = query.filter(
                sa_exists().where(
                    and_exp(
                        Solicitacao.origem == origem_norm,
                        or_exp(
                            Solicitacao.base_guia_id == BaseGuia.id,
                            and_exp(
                                Solicitacao.guia == BaseGuia.guia,
                                Solicitacao.id_convenio == BaseGuia.id_convenio,
                                Solicitacao.codigo_terapia == BaseGuia.codigo_terapia,
                            ),
                        ),
                    )
                )
            )
        if carteirinha_id:
            query = query.filter(BaseGuia.carteirinha_id == carteirinha_id)
        if status:
            query = query.filter(BaseGuia.status_guia.ilike(f'%{status}%'))
        if senha:
            query = query.filter(BaseGuia.senha.ilike(f'%{senha}%'))
        if codigo_terapia:
            query = query.filter(BaseGuia.codigo_terapia.ilike(f'%{codigo_terapia}%'))
            
        if aba == "autorizadas":
            from sqlalchemy import or_
            query = query.filter(
                or_(
                    BaseGuia.status_guia.ilike('%autorizad%'),
                    BaseGuia.status_guia.ilike('%liberad%')
                )
            )

        count = 0
        if aba == "solicitacoes":
            # Mesma fonte da listagem (jobs + solicitacoes); consultar apenas
            # base_guias aqui gerava o Excel só com a linha de cabeçalho.
            for row in _fetch_solicitacoes_data(
                db, current_user,
                created_at_start=_parse_iso_date(created_at_start),
                created_at_end=_parse_iso_date(created_at_end),
                carteirinha_id=carteirinha_id,
                id_convenio=id_convenio,
                status=status,
                senha=senha,
                codigo_terapia=codigo_terapia,
                data_solicitacao_start=_parse_iso_date(data_solicitacao_start),
                data_solicitacao_end=_parse_iso_date(data_solicitacao_end),
                guia=guia,
                guia_prestador=guia_prestador,
                origem=origem,
            ):
                count += 1
                ws.append([
                    row.get("carteirinha_numero") or row.get("codigo_beneficiario") or "",
                    row.get("nome_paciente") or "",
                    row.get("guia") or "",
                    row.get("senha") or "",
                    row.get("status_guia") or "",
                    fmt_date(row.get("data_solicitacao")),
                    fmt_date(row.get("data_autorizacao")),
                    row.get("codigo_terapia") or "",
                    row.get("qtde_solicitada") or 0,
                    row.get("sessoes_autorizadas") or 0,
                    fmt_date(row.get("validade")),
                    "",
                    row.get("created_at").strftime("%d/%m/%Y %H:%M:%S") if row.get("created_at") else "",
                ])
        else:
            results = query.yield_per(1000)

            for row in results:
                count += 1
                ws.append([
                    row.carteirinha or row.codigo_beneficiario or "",
                    row.paciente or "",
                    row.guia,
                    row.senha,
                    row.status_guia,
                    fmt_date(row.data_solicitacao),
                    fmt_date(row.data_autorizacao),
                    row.codigo_terapia,
                    row.qtde_solicitada,
                    row.sessoes_autorizadas,
                    fmt_date(row.validade),
                    row.abrev or "",
                    row.created_at.strftime("%d/%m/%Y %H:%M:%S") if row.created_at else ""
                ])

        print(f"DEBUG: Processed {count} rows. Saving Workbook...")
        output = io.BytesIO()
        wb.save(output)
        output.seek(0)
        
        headers = {
            'Content-Disposition': 'attachment; filename="guias_exportadas.xlsx"'
        }
        return StreamingResponse(output, headers=headers, media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    except Exception as e:
        print(f"Export Error: {e}")
        # Return the actual error details for debugging instead of generic 500
        # In production this might be bad, but for debugging now it's essential
        raise HTTPException(status_code=500, detail=f"Erro ao gerar arquivo: {str(e)}")

@router.get("/relatorios")
def list_relatorios(
    id_paciente: Optional[str] = None,
    nome_paciente: Optional[str] = None,
    tipo_relatorio: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user = Depends(get_current_user)
):
    from models import RelatorioClinico, Carteirinha
    query = db.query(RelatorioClinico)
    
    # Se não for admin, filtra pelo user_id logado (tenant)
    if not current_user.is_admin:
        query = query.filter(RelatorioClinico.user_id == current_user.id)
        
    if id_paciente:
        id_pac_str = str(id_paciente).strip()
        # 1. Tentar match direto pelo id_paciente
        direct_exists = db.query(RelatorioClinico.id).filter(
            RelatorioClinico.id_paciente == id_pac_str,
            RelatorioClinico.user_id == current_user.id if not current_user.is_admin else True
        ).first()
        
        if direct_exists:
            query = query.filter(RelatorioClinico.id_paciente == id_pac_str)
        else:
            # 2. Buscar na tabela carteirinhas para obter paciente por id_paciente ou por id numérico
            cart = db.query(Carteirinha).filter(
                (Carteirinha.id_paciente == id_pac_str) | 
                (Carteirinha.id == int(id_pac_str) if id_pac_str.isdigit() else False),
                Carteirinha.user_id == current_user.id if not current_user.is_admin else True
            ).first()
            if cart and cart.paciente:
                # Buscar relatórios pelo nome do paciente ou UUID da carteirinha
                query = query.filter(
                    (RelatorioClinico.id_paciente == cart.id_paciente) |
                    (RelatorioClinico.nome_paciente.ilike(f"%{cart.paciente.strip()}%"))
                )
            else:
                query = query.filter(RelatorioClinico.id_paciente == id_pac_str)
    elif nome_paciente:
        query = query.filter(RelatorioClinico.nome_paciente.ilike(f"%{nome_paciente.strip()}%"))
        
    if tipo_relatorio:
        query = query.filter(RelatorioClinico.tipo_relatorio == tipo_relatorio)
        
    relatorios = query.order_by(RelatorioClinico.data.desc(), RelatorioClinico.id.desc()).all()
    return relatorios


@router.post("/solicitacoes/cancelar")
def cancelar_solicitacoes(payload: dict = Body(...), db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    """Cria jobs OP24 (cancelar guia no portal IPASGO) para as solicitações selecionadas.

    Body: {"ids": [<solicitacoes.id>, ...]} — máx. 100 por chamada. Por
    solicitação do tenant no convenio 6: status já contém 'Cancelad' →
    ignorada; com job OP24 pendente/em execução para a mesma guia → ignorada
    (sem duplicar na fila); senão cria 1 job rotina '24' com confirmar=True
    (o cancelamento real é feito pelo worker no portal, com o idempotente
    'ja_cancelada' e a confirmação por re-consulta). O status do hub vira
    'Cancelado' quando a OP11 encadeada reimporta a solicitação.
    """
    import json as _json
    from dependencies import get_effective_user_id
    from models import Solicitacao

    uid = get_effective_user_id(current_user)
    try:
        ids = [int(x) for x in (payload.get("ids") or []) if str(x).strip()]
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="'ids' deve ser uma lista de ids de solicitações.")
    if not ids:
        raise HTTPException(status_code=400, detail="Informe 'ids' (ids das solicitações a cancelar).")
    if len(ids) > 100:
        raise HTTPException(status_code=400, detail="Máximo de 100 solicitações por chamada.")

    rows = db.query(Solicitacao).filter(
        Solicitacao.id.in_(ids), Solicitacao.user_id == uid, Solicitacao.id_convenio == 6
    ).all()
    por_id = {r.id: r for r in rows}
    ignoradas = [{"id": i, "motivo": "não encontrada ou fora do convenio IPASGO"} for i in ids if i not in por_id]

    guias_alvo = {str(r.guia) for r in rows if r.guia}
    fila = set()
    if guias_alvo:
        for j in db.query(Job).filter(
                Job.user_id == uid, Job.id_convenio == 6,
                Job.rotina.in_(["24", "op24_cancelar_guia"]),
                Job.status.in_(["pending", "processing"])).all():
            try:
                g = (_json.loads(j.params) or {}).get("guia") if isinstance(j.params, (str, dict)) else None
                if isinstance(j.params, dict):
                    g = j.params.get("guia")
            except Exception:
                g = None
            if g:
                fila.add(str(g))

    job_ids, criados, ja_canceladas, ja_na_fila = [], 0, 0, 0
    for r in rows:
        status = (r.status_solicitacao or "").lower()
        if "cancelad" in status:
            ja_canceladas += 1
            ignoradas.append({"id": r.id, "motivo": f"já está '{r.status_solicitacao}'"})
            continue
        if str(r.guia) in fila:
            ja_na_fila += 1
            ignoradas.append({"id": r.id, "motivo": "cancelamento já está na fila"})
            continue
        job = Job(
            id_convenio=6, rotina="24", status="pending", user_id=uid,
            params=_json.dumps({
                "guia": str(r.guia or ""),
                "guia_prestador": (str(r.guia_prestador) if r.guia_prestador else None),
                "confirmar": True,
                "solicitacao_id": r.id,
            }),
        )
        db.add(job)
        db.flush()
        job_ids.append(job.id)
        criados += 1

    db.commit()
    try:
        from cache import cache
        cache.invalidate_tenant(uid)
    except Exception:
        pass
    return {"criados": criados, "ja_canceladas": ja_canceladas, "ja_na_fila": ja_na_fila,
            "job_ids": job_ids, "ignoradas": ignoradas}


@router.post("/autorizadas/cancelar")
def cancelar_guias_autorizadas(payload: dict = Body(...), db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    """Cria jobs OP24 (cancelar guia no portal IPASGO) para guias da aba Autorizadas.

    Body: {"ids": [<base_guias.id>, ...]} — máx. 100. RESTRIÇÃO do produto: só
    guias que JÁ POSSUEM alguma execução (agendamento Confirmado/Faturado/
    'Faturamento Solicitado' vinculado pelo numero_guia — o mesmo critério da
    coluna 'Realizadas' da aba). Sem execução → ignorada. Status já 'Cancelad'
    → ignorada; com job OP24 pendente/em execução para a mesma guia →
    ignorada. O portal pode recusar (ex.: guia em lote faturado) — o job fica
    com erro e a guia segue intacta.
    """
    import json as _json
    from dependencies import get_effective_user_id
    from models import BaseGuia, Agendamento

    uid = get_effective_user_id(current_user)
    try:
        ids = [int(x) for x in (payload.get("ids") or []) if str(x).strip()]
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="'ids' deve ser uma lista de ids de base_guias.")
    if not ids:
        raise HTTPException(status_code=400, detail="Informe 'ids' (ids das guias a cancelar).")
    if len(ids) > 100:
        raise HTTPException(status_code=400, detail="Máximo de 100 guias por chamada.")

    rows = db.query(BaseGuia).filter(
        BaseGuia.id.in_(ids), BaseGuia.user_id == uid, BaseGuia.id_convenio == 6
    ).all()
    por_id = {r.id: r for r in rows}
    ignoradas = [{"id": i, "motivo": "não encontrada ou fora do convenio IPASGO"} for i in ids if i not in por_id]

    guias_alvo = {str(r.guia) for r in rows if r.guia}
    fila = set()
    if guias_alvo:
        for j in db.query(Job).filter(
                Job.user_id == uid, Job.id_convenio == 6,
                Job.rotina.in_(["24", "op24_cancelar_guia"]),
                Job.status.in_(["pending", "processing"])).all():
            try:
                g = j.params.get("guia") if isinstance(j.params, dict) else (_json.loads(j.params) or {}).get("guia")
            except Exception:
                g = None
            if g:
                fila.add(str(g))

    job_ids, criados, ja_canceladas, ja_na_fila, sem_execucao = [], 0, 0, 0, 0
    for r in rows:
        status = (r.status_guia or "").lower()
        if "cancelad" in status:
            ja_canceladas += 1
            ignoradas.append({"id": r.id, "motivo": f"já está '{r.status_guia}'"})
            continue
        if str(r.guia) in fila:
            ja_na_fila += 1
            ignoradas.append({"id": r.id, "motivo": "cancelamento já está na fila"})
            continue
        q_exec = db.query(func.count(Agendamento.id)).filter(
            Agendamento.user_id == uid,
            Agendamento.numero_guia == str(r.guia),
            Agendamento.Status.in_(("Confirmado", "Faturado", "Faturamento Solicitado")),
        ).scalar()
        if not q_exec:
            sem_execucao += 1
            ignoradas.append({"id": r.id, "motivo": "sem execução (regra: só guia com execução é cancelável aqui)"})
            continue
        job = Job(
            id_convenio=6, rotina="24", status="pending", user_id=uid,
            params=_json.dumps({
                "guia": str(r.guia or ""),
                "guia_prestador": (str(r.guia_prestador) if r.guia_prestador else None),
                "confirmar": True,
                "base_guia_id": r.id,
            }),
        )
        db.add(job)
        db.flush()
        job_ids.append(job.id)
        criados += 1

    db.commit()
    try:
        from cache import cache
        cache.invalidate_tenant(uid)
    except Exception:
        pass
    return {"criados": criados, "ja_canceladas": ja_canceladas, "ja_na_fila": ja_na_fila,
            "sem_execucao": sem_execucao, "job_ids": job_ids, "ignoradas": ignoradas}

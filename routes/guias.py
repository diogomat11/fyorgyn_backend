from fastapi import APIRouter, Depends, HTTPException, Query, BackgroundTasks, Header, Response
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


def _fetch_solicitacoes_data(
    db: Session, current_user,
    created_at_start=None, created_at_end=None, carteirinha_id=None,
    id_convenio=None, status=None, senha=None, codigo_terapia=None,
    data_solicitacao_start=None, data_solicitacao_end=None,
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

        loc_created = localize_datetime(job_obj.created_at) if job_obj.created_at else None
        loc_updated = localize_datetime(job_obj.updated_at) if job_obj.updated_at else None
        jobs_data.append({
            "id": f"job-{job_obj.id}",
            "carteirinha_id": job_obj.carteirinha_id,
            "id_convenio": job_obj.id_convenio,
            "cod_prestador": params.get("codigo_prestador") or params.get("cod_prestador") or "",
            "codigo_beneficiario": params.get("carteira") or carteirinha_numero or "",
            "guia": f"Solicitação #{job_obj.id}",
            "guia_prestador": "",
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
        sol_query = sol_query.filter(Solicitacao.codigo_terapia.ilike(f'%{codigo_terapia}%'))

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
    carteirinha_id: Optional[int] = None,
    id_convenio: Optional[int] = None,
    aba: Optional[str] = None,
    status: Optional[str] = None,
    senha: Optional[str] = None,
    codigo_terapia: Optional[str] = None,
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
        "carteirinha_id": carteirinha_id,
        "id_convenio": id_convenio,
        "aba": aba,
        "status": status,
        "senha": senha,
        "codigo_terapia": codigo_terapia,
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
    if carteirinha_id:
        query = query.filter(BaseGuia.carteirinha_id == carteirinha_id)
    if status:
        query = query.filter(BaseGuia.status_guia.ilike(f'%{status}%'))
    if senha:
        query = query.filter(BaseGuia.senha.ilike(f'%{senha}%'))
    if codigo_terapia:
        query = query.filter(BaseGuia.codigo_terapia.ilike(f'%{codigo_terapia}%'))
        
    if aba == "autorizadas":
        query = query.filter(
            or_(
                BaseGuia.status_guia.ilike('%autorizad%'),
                BaseGuia.status_guia.ilike('%liberad%')
            )
        )



    from sqlalchemy import inspect
    base_guia_mapper = inspect(BaseGuia)
    results = query.order_by(BaseGuia.created_at.desc()).limit(limit).offset(skip).all()

    # Agrega agendamentos apenas para as guias da página atual (evita full-table scan em agendamentos)
    guia_nums = list({row[0].guia for row in results if row[0].guia})
    ag_counts = {}
    if guia_nums:
        ag_q = db.query(
            Agendamento.numero_guia,
            func.sum(case((Agendamento.Status == 'Confirmado', 1), else_=0)).label('q_realizadas'),
            func.sum(case((Agendamento.Status == 'A Confirmar', 1), else_=0)).label('q_a_confirmar'),
        ).filter(Agendamento.numero_guia.in_(guia_nums))
        if not current_user.is_admin:
            ag_q = ag_q.filter(Agendamento.user_id == get_effective_user_id(current_user))
        for ag_row in ag_q.group_by(Agendamento.numero_guia).all():
            ag_counts[ag_row[0]] = (int(ag_row[1] or 0), int(ag_row[2] or 0))

    guias_data = []
    for row in results:
        guia_obj = row[0]
        nome_paciente = row[1]
        carteirinha_numero = row[2]
        q_realizadas, q_a_confirmar = ag_counts.get(guia_obj.guia, (0, 0))
        
        g_dict = {attr.key: getattr(guia_obj, attr.key) for attr in base_guia_mapper.column_attrs}
        g_dict['sessoes_realizadas'] = q_realizadas
        g_dict['nome_paciente'] = nome_paciente
        g_dict['carteirinha_numero'] = carteirinha_numero
        
        # Localize datetimes
        g_dict['created_at'] = localize_datetime(g_dict.get('created_at'))
        g_dict['updated_at'] = localize_datetime(g_dict.get('updated_at'))
        g_dict['data_autorizacao'] = localize_datetime(g_dict.get('data_autorizacao'))
        g_dict['validade'] = localize_datetime(g_dict.get('validade'))
        
        auth = g_dict.get('sessoes_autorizadas') or 0
        g_dict['saldo'] = auth - (q_realizadas + q_a_confirmar)
        guias_data.append(g_dict)
        
    total = query.count()
        
    res_payload = {"data": guias_data, "total": total, "skip": skip, "limit": limit}
    cache.set(current_user.id, "guias", cache_params, res_payload, ttl=30)
    return res_payload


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

from fastapi import APIRouter, Depends, BackgroundTasks
from sqlalchemy.orm import Session
from database import get_db
from models import Job, Carteirinha, BaseGuia
from sqlalchemy import func, case, and_, or_, exists

router = APIRouter(
    prefix="/dashboard",
    tags=["Dashboard"]
)

from dependencies import get_current_user, get_effective_user_id

from typing import Optional
from datetime import date, datetime, timedelta

@router.get("/stats")
def get_dashboard_stats(
    background_tasks: BackgroundTasks,
    id_convenio: Optional[int] = None,
    carteirinha_id: Optional[int] = None,
    senha: Optional[str] = None,
    codigo_terapia: Optional[str] = None,
    guia: Optional[str] = None,
    created_at_start: Optional[date] = None,
    created_at_end: Optional[date] = None,
    data_solicitacao_start: Optional[date] = None,
    data_solicitacao_end: Optional[date] = None,
    data_autorizacao_start: Optional[date] = None,
    data_autorizacao_end: Optional[date] = None,
    db: Session = Depends(get_db),
    current_user = Depends(get_current_user)
):
    # Multitenancy: dados sempre do tenant do usuário logado (sub-usuário vê os
    # dados do gestor/parent, mesmo padrão das listas de guias/agendamentos)
    uid = get_effective_user_id(current_user)

    cache_params = {
        "id_convenio": id_convenio,
        "carteirinha_id": carteirinha_id,
        "senha": senha,
        "codigo_terapia": codigo_terapia,
        "guia": guia,
        "created_at_start": str(created_at_start) if created_at_start else None,
        "created_at_end": str(created_at_end) if created_at_end else None,
        "data_solicitacao_start": str(data_solicitacao_start) if data_solicitacao_start else None,
        "data_solicitacao_end": str(data_solicitacao_end) if data_solicitacao_end else None,
        "data_autorizacao_start": str(data_autorizacao_start) if data_autorizacao_start else None,
        "data_autorizacao_end": str(data_autorizacao_end) if data_autorizacao_end else None,
    }
    
    # Auto-sincronizar antes do dashboard em background para não travar
    try:
        from services.guias_sync_service import sync_completed_worker_jobs_bg
        background_tasks.add_task(sync_completed_worker_jobs_bg)
    except Exception as e:
        print(f"Error scheduling completed jobs during dashboard load: {e}")
        
    from cache import cache
    cached_res = cache.get(uid, "dashboard", cache_params)
    if cached_res:
        return cached_res

    # Isolation: sempre escopado ao tenant do usuário logado (admin incluso)
    cart_query = db.query(Carteirinha).filter(Carteirinha.user_id == uid)
    guia_query = db.query(BaseGuia).filter(BaseGuia.user_id == uid)
    job_query = db.query(
        func.count(Job.id).label("total"),
        func.sum(case((Job.status == 'success', 1), else_=0)).label("success"),
        func.sum(case((Job.status == 'error', 1), else_=0)).label("error"),
        func.sum(case((Job.status.in_(['pending', 'processing']), 1), else_=0)).label("pending")
    ).filter(Job.user_id == uid)
    
    from dependencies import get_allowed_convenio_ids
    from fastapi import HTTPException
    
    allowed_ids = get_allowed_convenio_ids(current_user)
    
    if id_convenio:
        if allowed_ids and id_convenio not in allowed_ids:
             raise HTTPException(status_code=403, detail="Sem permissão para este convênio.")
        cart_query = cart_query.filter(Carteirinha.id_convenio == id_convenio)
        guia_query = guia_query.filter(BaseGuia.id_convenio == id_convenio)
        job_query = job_query.filter(Job.id_convenio == id_convenio)
    elif allowed_ids:
        cart_query = cart_query.filter(Carteirinha.id_convenio.in_(allowed_ids))
        guia_query = guia_query.filter(BaseGuia.id_convenio.in_(allowed_ids))
        job_query = job_query.filter(Job.id_convenio.in_(allowed_ids))

    guia_query = guia_query.filter(
        or_(
            BaseGuia.status_guia.ilike('%autorizad%'),
            BaseGuia.status_guia.ilike('%liberad%')
        )
    )
    if carteirinha_id:
        cart_query = cart_query.filter(Carteirinha.id == carteirinha_id)
        guia_query = guia_query.filter(BaseGuia.carteirinha_id == carteirinha_id)
    if senha:
        guia_query = guia_query.filter(BaseGuia.senha.ilike(f'%{senha}%'))
    if codigo_terapia:
        guia_query = guia_query.filter(BaseGuia.codigo_terapia.ilike(f'%{codigo_terapia}%'))
    if guia:
        guia_query = guia_query.filter(BaseGuia.guia.ilike(f'%{guia.strip()}%'))
    if created_at_start:
        guia_query = guia_query.filter(BaseGuia.updated_at >= created_at_start)
    if created_at_end:
        end_dt = datetime.combine(created_at_end, datetime.min.time()) + timedelta(days=1)
        guia_query = guia_query.filter(BaseGuia.updated_at < end_dt)
    if data_autorizacao_start:
        guia_query = guia_query.filter(BaseGuia.data_autorizacao >= data_autorizacao_start)
    if data_autorizacao_end:
        guia_query = guia_query.filter(BaseGuia.data_autorizacao <= data_autorizacao_end)
    
    total_carteirinhas = cart_query.count()
    total_guias = guia_query.count()
    job_stats = job_query.first()

    total_jobs = job_stats.total or 0
    jobs_success = job_stats.success or 0
    jobs_error = job_stats.error or 0
    jobs_pending = job_stats.pending or 0
    
    # Obter contagens de solicitações por status
    from models import Solicitacao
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
    sol_query = db.query(Solicitacao).filter(
        Solicitacao.user_id == uid,
        Solicitacao.base_guia_id.is_(None),
        ~has_base_guia_subq
    )

    if id_convenio:
        sol_query = sol_query.filter(Solicitacao.id_convenio == id_convenio)
    elif allowed_ids:
        sol_query = sol_query.filter(Solicitacao.id_convenio.in_(allowed_ids))

    if carteirinha_id:
        sol_query = sol_query.filter(Solicitacao.carteirinha_id == carteirinha_id)
    if senha:
        sol_query = sol_query.filter(Solicitacao.senha.ilike(f'%{senha}%'))
    if codigo_terapia:
        sol_query = sol_query.filter(Solicitacao.codigo_terapia.ilike(f'%{codigo_terapia}%'))
    if guia:
        sol_query = sol_query.filter(Solicitacao.guia.ilike(f'%{guia.strip()}%'))
    if created_at_start:
        sol_query = sol_query.filter(Solicitacao.updated_at >= created_at_start)
    if created_at_end:
        end_dt = datetime.combine(created_at_end, datetime.min.time()) + timedelta(days=1)
        sol_query = sol_query.filter(Solicitacao.updated_at < end_dt)
    if data_solicitacao_start:
        sol_query = sol_query.filter(Solicitacao.data_solicitacao >= data_solicitacao_start)
    if data_solicitacao_end:
        sol_query = sol_query.filter(Solicitacao.data_solicitacao <= data_solicitacao_end)
        
    sol_status_counts = sol_query.group_by(Solicitacao.status_solicitacao).with_entities(
        Solicitacao.status_solicitacao, func.count(Solicitacao.id)
    ).all()
    
    sol_counts = {"Pendente": 0, "Em análise": 0, "Negada": 0, "Cancelada": 0}
    for status_name, count_val in sol_status_counts:
        status_clean = str(status_name).strip().lower()
        if "autorizad" in status_clean or "liberad" in status_clean:
            continue
        elif "cancelad" in status_clean:
            sol_counts["Cancelada"] += count_val
        elif "negad" in status_clean:
            sol_counts["Negada"] += count_val
        elif "anális" in status_clean or "analise" in status_clean:
            sol_counts["Em análise"] += count_val
        else:
            # pendente, em estudo, fila, solicitado, aguardando etc.
            sol_counts["Pendente"] += count_val
            
    total_autorizadas = total_guias
    total_all = total_autorizadas + sum(sol_counts.values())
    
    res_payload = {
        "overview": {
            "total_carteirinhas": total_carteirinhas,
            "total_guias": total_guias,
            "total_jobs": total_jobs,
            "guias_status": {
                "total": total_all,
                "autorizadas": total_autorizadas,
                "pendentes": sol_counts["Pendente"],
                "em_analise": sol_counts["Em análise"],
                "negadas": sol_counts["Negada"],
                "canceladas": sol_counts["Cancelada"]
            }
        },
        "jobs_status": {
            "success": jobs_success,
            "error": jobs_error,
            "pending": jobs_pending
        }
    }
    
    cache.set(uid, "dashboard", cache_params, res_payload, ttl=10)
    return res_payload

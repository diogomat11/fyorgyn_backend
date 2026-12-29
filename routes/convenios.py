from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session
from database import get_db
from models import Convenio, UserConvenio, User
from pydantic import BaseModel, Field
from typing import List, Optional
from dependencies import get_current_user
from security_utils import encrypt_password

router = APIRouter(
    prefix="/convenios",
    tags=["convenios"]
)

class ConvenioBase(BaseModel):
    nome: str
    digitos_carteirinha: Optional[int] = None
    id_integrador: Optional[int] = None
    operacoes_habilitadas: Optional[List[str]] = []
    timeout_captura: Optional[bool] = False

class ConvenioCreate(ConvenioBase):
    pass

class ConvenioUpdate(BaseModel):
    nome: Optional[str] = None
    registro_ans: Optional[str] = None
    digitos_carteirinha: Optional[int] = None
    id_integrador: Optional[int] = None
    operacoes_habilitadas: Optional[List[str]] = None
    timeout_captura: Optional[bool] = None
    prazo_pei_dias: Optional[int] = Field(default=None, ge=30, le=365)
    guias_multiprestador: Optional[bool] = None
    # Período do lote (plano lote_strategy): 'mensal_fixo' | 'livre' | None (legado)
    lote_periodo_tipo: Optional[str] = None
    lote_dia_inicio: Optional[int] = Field(default=None, ge=1, le=31)
    lote_dia_fim: Optional[int] = Field(default=None, ge=1, le=31)

class ConvenioOperacaoResponse(BaseModel):
    id: int
    descricao: str
    valor: str
    
    class Config:
        from_attributes = True

class ConvenioResponse(ConvenioBase):
    id_convenio: int
    registro_ans: Optional[str] = None
    digitos_carteirinha: Optional[int] = None
    id_integrador: Optional[int] = None
    operacoes_habilitadas: Optional[List[str]] = []
    prazo_pei_dias: Optional[int] = 180
    pei_automatico: Optional[bool] = False
    guias_multiprestador: Optional[bool] = False
    lote_periodo_tipo: Optional[str] = None
    lote_dia_inicio: Optional[int] = None
    lote_dia_fim: Optional[int] = None
    operacoes: List[ConvenioOperacaoResponse] = Field(default=[], validation_alias="operacoes_rel")
    
    class Config:
        from_attributes = True
        populate_by_name = True

class ConvenioIntegradorMappingUpdate(BaseModel):
    id_integrador: Optional[int] = None
    operacoes_habilitadas: List[str] = []

@router.get("/active-in-range")
def list_convenios_active_in_range(
    data_inicio: Optional[str] = None,
    data_fim: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user = Depends(get_current_user)
):
    """
    Retorna apenas os convênios que possuem agendamentos no período de datas selecionado.
    """
    from models import Agendamento, Convenio
    from datetime import datetime

    query = db.query(Agendamento.id_convenio, Agendamento.nome_convenio).distinct()
    if not current_user.is_admin:
        query = query.filter(Agendamento.user_id == current_user.id)

    if data_inicio:
        try:
            d_ini = datetime.strptime(data_inicio[:10], "%Y-%m-%d").date()
            query = query.filter(Agendamento.data >= d_ini)
        except Exception: pass

    if data_fim:
        try:
            d_fim = datetime.strptime(data_fim[:10], "%Y-%m-%d").date()
            query = query.filter(Agendamento.data <= d_fim)
        except Exception: pass

    results = query.all()
    # Dedupe por id_convenio (E-60/G-5b): o mesmo convênio aparece com grafias
    # diferentes nas linhas (ex.: 'IPASGO' e 'Ipasgo' vindas de syncs distintos) —
    # fica a grafia mais frequente no período.
    from collections import Counter
    por_conv = {}
    for cid, cnome in results:
        if cid is None:
            continue  # linhas sem convênio não alimentam o filtro (pendentes no de-para)
        por_conv.setdefault(cid, Counter())[cnome or f"Convênio #{cid}"] += 1
    convs = [{"id_convenio": cid, "nome": nomes.most_common(1)[0][0]}
             for cid, nomes in sorted(por_conv.items())]
    if not convs:
        all_c = db.query(Convenio).all()
        return [{"id_convenio": c.id_convenio, "nome": c.nome} for c in all_c]
    return convs

class CredentialCreateRequest(BaseModel):
    user_id: int
    id_convenio: int
    login: Optional[str] = None
    senha: Optional[str] = None
    cod_prestador: Optional[str] = None
    login_fat: Optional[str] = None
    senha_fat: Optional[str] = None
    url_portal_fat: Optional[str] = None
    # Campos TISS do prestador executante (migration 0087 / D2 plano TISS)
    cnes: Optional[str] = None
    nome_profissional_exec: Optional[str] = None
    conselho_exec: Optional[str] = None
    numero_conselho_exec: Optional[str] = None
    uf_exec: Optional[str] = None
    cbo_exec: Optional[str] = None

class CredentialUpdateRequest(BaseModel):
    login: Optional[str] = None
    senha: Optional[str] = None
    cod_prestador: Optional[str] = None
    login_fat: Optional[str] = None
    senha_fat: Optional[str] = None
    url_portal_fat: Optional[str] = None
    # Campos TISS do prestador executante (migration 0087 / D2 plano TISS)
    cnes: Optional[str] = None
    nome_profissional_exec: Optional[str] = None
    conselho_exec: Optional[str] = None
    numero_conselho_exec: Optional[str] = None
    uf_exec: Optional[str] = None
    cbo_exec: Optional[str] = None

@router.get("/credentials")
def list_credentials(db: Session = Depends(get_db), current_user = Depends(get_current_user)):
    from dependencies import get_effective_user_id
    if current_user.is_admin:
        uconvs = db.query(UserConvenio).all()
    else:
        target_uid = get_effective_user_id(current_user)
        uconvs = db.query(UserConvenio).filter(UserConvenio.user_id == target_uid).all()
    
    # Resolve usernames and convenio names
    users = {u.id: u.username for u in db.query(User).all()}
    convs = {c.id_convenio: c.nome for c in db.query(Convenio).all()}
    
    res = []
    for uc in uconvs:
        res.append({
            "id": uc.id,
            "user_id": uc.user_id,
            "username": users.get(uc.user_id, "Desconhecido"),
            "id_convenio": uc.id_convenio,
            "nome_convenio": convs.get(uc.id_convenio, "Desconhecido"),
            "login": uc.login,
            "has_senha": bool(uc.senha_criptografada),
            "cod_prestador": uc.cod_prestador,
            "login_fat": uc.login_fat,
            "has_senha_fat": bool(uc.senha_fat_criptografada),
            "url_portal_fat": uc.url_portal_fat,
            "cnes": uc.cnes,
            "nome_profissional_exec": uc.nome_profissional_exec,
            "conselho_exec": uc.conselho_exec,
            "numero_conselho_exec": uc.numero_conselho_exec,
            "uf_exec": uc.uf_exec,
            "cbo_exec": uc.cbo_exec,
        })
    return res

@router.post("/credentials")
def create_credential(request: CredentialCreateRequest, db: Session = Depends(get_db), current_user = Depends(get_current_user)):
    user_perfil = getattr(current_user, "perfil", "gestor") or "gestor"
    if not current_user.is_admin and user_perfil != "gestor":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Acesso negado. Apenas gestores podem gerenciar credenciais."
        )
    
    target_uid = current_user.id if not current_user.is_admin else request.user_id

    # Encrypt passwords if provided
    senha_enc = encrypt_password(request.senha) if request.senha else None
    senha_fat_enc = encrypt_password(request.senha_fat) if request.senha_fat else None
    
    new_uc = UserConvenio(
        user_id=target_uid,
        id_convenio=request.id_convenio,
        login=request.login,
        senha_criptografada=senha_enc,
        cod_prestador=request.cod_prestador,
        login_fat=request.login_fat,
        senha_fat_criptografada=senha_fat_enc,
        url_portal_fat=request.url_portal_fat,
        cnes=(request.cnes or "").strip() or None,
        nome_profissional_exec=(request.nome_profissional_exec or "").strip() or None,
        conselho_exec=(request.conselho_exec or "").strip() or None,
        numero_conselho_exec=(request.numero_conselho_exec or "").strip() or None,
        uf_exec=(request.uf_exec or "").strip().upper() or None,
        cbo_exec=(request.cbo_exec or "").strip() or None,
    )
    db.add(new_uc)
    db.commit()
    db.refresh(new_uc)
    return {"message": "Credenciais criadas com sucesso.", "id": new_uc.id}

@router.put("/credentials/{id}")
def update_credential(id: int, request: CredentialUpdateRequest, db: Session = Depends(get_db), current_user = Depends(get_current_user)):
    user_perfil = getattr(current_user, "perfil", "gestor") or "gestor"
    if not current_user.is_admin and user_perfil != "gestor":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Acesso negado. Apenas gestores podem gerenciar credenciais."
        )
    
    uc = db.query(UserConvenio).filter(UserConvenio.id == id).first()
    if not uc:
        raise HTTPException(status_code=404, detail="Credenciais não encontradas.")
    
    if not current_user.is_admin and uc.user_id != current_user.id and uc.user_id != current_user.parent_user_id:
        raise HTTPException(status_code=403, detail="Você não tem permissão para editar estas credenciais.")

    if request.login is not None:
        uc.login = request.login
    if request.senha: # Only update if not empty
        uc.senha_criptografada = encrypt_password(request.senha)
    if request.cod_prestador is not None:
        uc.cod_prestador = request.cod_prestador
    if request.login_fat is not None:
        uc.login_fat = request.login_fat
    if request.senha_fat: # Only update if not empty
        uc.senha_fat_criptografada = encrypt_password(request.senha_fat)
    if request.url_portal_fat is not None:
        uc.url_portal_fat = request.url_portal_fat
    if request.cnes is not None:
        uc.cnes = request.cnes.strip() or None
    if request.nome_profissional_exec is not None:
        uc.nome_profissional_exec = request.nome_profissional_exec.strip() or None
    if request.conselho_exec is not None:
        uc.conselho_exec = request.conselho_exec.strip() or None
    if request.numero_conselho_exec is not None:
        uc.numero_conselho_exec = request.numero_conselho_exec.strip() or None
    if request.uf_exec is not None:
        uc.uf_exec = request.uf_exec.strip().upper() or None
    if request.cbo_exec is not None:
        uc.cbo_exec = request.cbo_exec.strip() or None
        
    db.commit()
    return {"message": "Credenciais atualizadas com sucesso."}

@router.delete("/credentials/{id}")
def delete_credential(id: int, db: Session = Depends(get_db), current_user = Depends(get_current_user)):
    if not current_user.is_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Acesso negado. Apenas administradores podem gerenciar credenciais."
        )
    
    uc = db.query(UserConvenio).filter(UserConvenio.id == id).first()
    if not uc:
        raise HTTPException(status_code=404, detail="Credenciais não encontradas.")
        
    db.delete(uc)
    db.commit()
    return {"message": "Credenciais removidas com sucesso."}


@router.get("", response_model=List[ConvenioResponse])
@router.get("/", response_model=List[ConvenioResponse])
def list_convenios(db: Session = Depends(get_db), current_user = Depends(get_current_user)):
    from sqlalchemy.orm import joinedload
    # Se o usuário tiver vínculos específicos na tabela user_convenios, retorna apenas esses
    if current_user.convenio_rel:
        allowed_ids = [c.id_convenio for c in current_user.convenio_rel]
        return db.query(Convenio).options(joinedload(Convenio.operacoes_rel)).filter(Convenio.id_convenio.in_(allowed_ids)).all()
    # Fallback legacy: se tiver um id_convenio setado diretamente, retorna só ele
    if current_user.id_convenio:
        return db.query(Convenio).options(joinedload(Convenio.operacoes_rel)).filter(Convenio.id_convenio == current_user.id_convenio).all()
    # Se não tiver nada (Admin), retorna todos
    return db.query(Convenio).options(joinedload(Convenio.operacoes_rel)).all()

@router.post("/", response_model=ConvenioResponse)
def create_convenio(conv: ConvenioCreate, db: Session = Depends(get_db)):
    new_conv = Convenio(
        nome=conv.nome,
        id_integrador=conv.id_integrador,
        operacoes_habilitadas=conv.operacoes_habilitadas or [],
        digitos_carteirinha=conv.digitos_carteirinha,
        timeout_captura=conv.timeout_captura or False
    )
    db.add(new_conv)
    db.commit()
    db.refresh(new_conv)
    return new_conv

@router.patch("/{id_convenio}", response_model=ConvenioResponse)
@router.put("/{id_convenio}", response_model=ConvenioResponse)
def update_convenio(id_convenio: int, conv: ConvenioUpdate, db: Session = Depends(get_db)):
    db_conv = db.query(Convenio).filter(Convenio.id_convenio == id_convenio).first()
    if not db_conv:
        raise HTTPException(status_code=404, detail="Convenio not found")
    
    if conv.nome: db_conv.nome = conv.nome
    if conv.registro_ans is not None: db_conv.registro_ans = conv.registro_ans
    if conv.digitos_carteirinha is not None: db_conv.digitos_carteirinha = conv.digitos_carteirinha
    if conv.id_integrador is not None: db_conv.id_integrador = conv.id_integrador
    if conv.operacoes_habilitadas is not None: db_conv.operacoes_habilitadas = conv.operacoes_habilitadas
    if conv.timeout_captura is not None: db_conv.timeout_captura = conv.timeout_captura
    if conv.prazo_pei_dias is not None: db_conv.prazo_pei_dias = conv.prazo_pei_dias
    if conv.guias_multiprestador is not None: db_conv.guias_multiprestador = conv.guias_multiprestador

    # Período do lote (plano lote_strategy)
    if conv.lote_periodo_tipo is not None:
        if conv.lote_periodo_tipo not in ("mensal_fixo", "livre"):
            raise HTTPException(status_code=400, detail="lote_periodo_tipo deve ser 'mensal_fixo' ou 'livre'.")
        if conv.lote_periodo_tipo == "mensal_fixo" and not (conv.lote_dia_inicio and conv.lote_dia_fim):
            raise HTTPException(status_code=400, detail="Período mensal fixo exige lote_dia_inicio e lote_dia_fim (1-31).")
        db_conv.lote_periodo_tipo = conv.lote_periodo_tipo
    if conv.lote_dia_inicio is not None: db_conv.lote_dia_inicio = conv.lote_dia_inicio
    if conv.lote_dia_fim is not None: db_conv.lote_dia_fim = conv.lote_dia_fim

    db.commit()
    db.refresh(db_conv)
    return db_conv

@router.get("/integrador-mapping")
def list_convenios_integrador_mapping(db: Session = Depends(get_db), current_user = Depends(get_current_user)):
    """Retorna listagem de todos os convênios com o integrador e operações associadas."""
    from models import WorkerIntegrador, WorkerIntegradorOperacao
    
    convs = db.query(Convenio).order_by(Convenio.nome.asc()).all()
    integradores = {i.id_integrador: i for i in db.query(WorkerIntegrador).all()}
    operacoes = db.query(WorkerIntegradorOperacao).all()
    
    # Agrupar operações por integrador
    ops_by_integrador = {}
    for op in operacoes:
        ops_by_integrador.setdefault(op.id_integrador, []).append({
            "id": op.id,
            "rotina": op.rotina,
            "descricao": op.descricao,
            "tipo_processamento": op.tipo_processamento,
            "ativo": op.ativo
        })
        
    result = []
    for c in convs:
        linked_ing = integradores.get(c.id_integrador)
        available_ops = ops_by_integrador.get(c.id_integrador, []) if c.id_integrador else []
        result.append({
            "id_convenio": c.id_convenio,
            "nome": c.nome,
            "registro_ans": c.registro_ans,
            "id_integrador": c.id_integrador,
            "nome_integrador": linked_ing.nome if linked_ing else None,
            "integrador_timeout_captura": getattr(linked_ing, 'timeout_captura', False) if linked_ing else False,
            "pei_automatico": bool(c.pei_automatico),
            "prazo_pei_dias": c.prazo_pei_dias or 180,
            "guias_multiprestador": bool(c.guias_multiprestador),
            "lote_periodo_tipo": c.lote_periodo_tipo,
            "lote_dia_inicio": c.lote_dia_inicio,
            "lote_dia_fim": c.lote_dia_fim,
            "operacoes_habilitadas": c.operacoes_habilitadas or [],
            "operacoes_disponiveis": available_ops
        })
        
    return {
        "convenios": result,
        "integradores": [
            {
                "id_integrador": i.id_integrador,
                "nome": i.nome,
                "sigla": i.sigla,
                "ativo": i.ativo,
                "timeout_captura": getattr(i, 'timeout_captura', False) or False,
                "operacoes": ops_by_integrador.get(i.id_integrador, [])
            }
            for i in sorted(integradores.values(), key=lambda x: x.nome)
        ]
    }

@router.put("/{id_convenio}/integrador-mapping")
def update_convenio_integrador_mapping(
    id_convenio: int,
    data: ConvenioIntegradorMappingUpdate,
    db: Session = Depends(get_db),
    current_user = Depends(get_current_user)
):
    """Atualiza a vinculação do convênio com o integrador e as operações ativas."""
    if not getattr(current_user, 'is_admin', False):
        raise HTTPException(status_code=403, detail="Apenas administradores podem alterar mapeamentos.")
        
    conv = db.query(Convenio).filter(Convenio.id_convenio == id_convenio).first()
    if not conv:
        raise HTTPException(status_code=404, detail="Convênio não encontrado")
        
    conv.id_integrador = data.id_integrador
    conv.operacoes_habilitadas = data.operacoes_habilitadas or []
    
    db.commit()
    db.refresh(conv)
    return {
        "status": "success",
        "id_convenio": conv.id_convenio,
        "id_integrador": conv.id_integrador,
        "operacoes_habilitadas": conv.operacoes_habilitadas
    }


@router.get("/{id_convenio}/procedimentos")
def list_procedimentos_by_convenio(id_convenio: int, db: Session = Depends(get_db)):
    """Retorna procedimentos de autorização do convênio para selects pesquisáveis."""
    from models import Procedimento
    procs = db.query(Procedimento).filter(
        Procedimento.id_convenio == id_convenio,
        Procedimento.status == "ativo"
    ).order_by(Procedimento.nome).all()
    return [
        {
            "id": p.id_procedimento,
            "codigo": p.codigo_procedimento,
            "nome": p.nome,
            "faturamento": p.faturamento
        }
        for p in procs
    ]





@router.get("/all", response_model=List[ConvenioResponse])
def list_all_convenios(db: Session = Depends(get_db), current_user = Depends(get_current_user)):
    """Retorna todos os convênios cadastrados no sistema (sem filtro por usuário)."""
    from sqlalchemy.orm import joinedload
    return db.query(Convenio).options(joinedload(Convenio.operacoes_rel)).all()


@router.get("/worker-convenios")
def list_worker_convenios(db: Session = Depends(get_db), current_user = Depends(get_current_user)):
    """Lista integradores do schema worker (resposta mantém chave id_convenio por compat de API)."""
    from models import WorkerIntegrador
    w_convs = db.query(WorkerIntegrador).filter(WorkerIntegrador.ativo == True).all()
    return [
        {
            "id_convenio": c.id_integrador,
            "nome": c.nome,
            "sigla": c.sigla,
            "ativo": c.ativo
        }
        for c in w_convs
    ]


class UserConvenioAssignRequest(BaseModel):
    user_id: int
    id_convenio: int
    worker_id_convenio: Optional[int] = None
    auto_confirmar: Optional[bool] = False
    auto_executar: Optional[bool] = False
    auto_faturar: Optional[bool] = False


@router.get("/user-assignments")
def list_user_assignments(db: Session = Depends(get_db), current_user = Depends(get_current_user)):
    if not current_user.is_admin:
        raise HTTPException(status_code=403, detail="Acesso negado.")
    
    uconvs = db.query(UserConvenio).all()
    users = {u.id: u.username for u in db.query(User).all()}
    convs = {c.id_convenio: c.nome for c in db.query(Convenio).all()}
    
    from models import WorkerIntegrador
    w_convs = {c.id_integrador: c.nome for c in db.query(WorkerIntegrador).all()}
    
    res = []
    for uc in uconvs:
        # Resolve worker_id_convenio automatically if match exists in worker schema
        effective_worker_id = uc.worker_id_convenio or (uc.id_convenio if uc.id_convenio in w_convs else None)
        worker_nome = w_convs.get(effective_worker_id)
        
        res.append({
            "id": uc.id,
            "user_id": uc.user_id,
            "username": users.get(uc.user_id, "Desconhecido"),
            "id_convenio": uc.id_convenio,
            "nome_convenio": convs.get(uc.id_convenio, "Desconhecido"),
            "worker_id_convenio": effective_worker_id,
            "nome_worker_convenio": worker_nome,
            "has_automacao": bool(worker_nome),
            "auto_confirmar": bool(uc.auto_confirmar),
            "auto_executar": bool(uc.auto_executar),
            "auto_faturar": bool(uc.auto_faturar)
        })
    return res


@router.post("/user-assignments")
def create_user_assignment(req: UserConvenioAssignRequest, db: Session = Depends(get_db), current_user = Depends(get_current_user)):
    if not current_user.is_admin:
        raise HTTPException(status_code=403, detail="Acesso negado.")
    
    existing = db.query(UserConvenio).filter(
        UserConvenio.user_id == req.user_id,
        UserConvenio.id_convenio == req.id_convenio
    ).first()
    
    if existing:
        if req.worker_id_convenio is not None:
            existing.worker_id_convenio = req.worker_id_convenio
        if req.auto_confirmar is not None:
            existing.auto_confirmar = req.auto_confirmar
        if req.auto_executar is not None:
            existing.auto_executar = req.auto_executar
        if req.auto_faturar is not None:
            existing.auto_faturar = req.auto_faturar
        db.commit()
        return {"message": "Atribuição e workflow atualizados com sucesso.", "id": existing.id}
    
    new_uc = UserConvenio(
        user_id=req.user_id,
        id_convenio=req.id_convenio,
        worker_id_convenio=req.worker_id_convenio,
        auto_confirmar=req.auto_confirmar or False,
        auto_executar=req.auto_executar or False,
        auto_faturar=req.auto_faturar or False
    )
    db.add(new_uc)
    db.commit()
    db.refresh(new_uc)
    return {"message": "Convênio atribuído ao usuário com sucesso.", "id": new_uc.id}


@router.delete("/user-assignments/{id}")
def delete_user_assignment(id: int, db: Session = Depends(get_db), current_user = Depends(get_current_user)):
    if not current_user.is_admin:
        raise HTTPException(status_code=403, detail="Acesso negado.")
    
    uc = db.query(UserConvenio).filter(UserConvenio.id == id).first()
    if not uc:
        raise HTTPException(status_code=404, detail="Atribuição não encontrada.")
    
    db.delete(uc)
    db.commit()
    return {"message": "Atribuição removida com sucesso."}


class UpdateWorkflowPipelineRequest(BaseModel):
    auto_confirmar: Optional[bool] = None
    auto_executar: Optional[bool] = None
    auto_faturar: Optional[bool] = None

@router.put("/user-assignments/{id}/workflow")
def update_user_assignment_workflow(id: int, req: UpdateWorkflowPipelineRequest, db: Session = Depends(get_db), current_user = Depends(get_current_user)):
    if not current_user.is_admin:
        raise HTTPException(status_code=403, detail="Acesso negado.")
    
    uc = db.query(UserConvenio).filter(UserConvenio.id == id).first()
    if not uc:
        raise HTTPException(status_code=404, detail="Atribuição de convênio não encontrada.")
    
    if req.auto_confirmar is not None:
        uc.auto_confirmar = req.auto_confirmar
    if req.auto_executar is not None:
        uc.auto_executar = req.auto_executar
    if req.auto_faturar is not None:
        uc.auto_faturar = req.auto_faturar
        
    db.commit()
    return {"message": "Configurações de automação do workflow atualizadas.", "id": uc.id}


@router.get("/worker-operacoes")
def list_worker_operacoes(id_convenio: Optional[int] = None, db: Session = Depends(get_db), current_user = Depends(get_current_user)):
    """Lista rotinas/operações de workflow do worker, opcionalmente filtradas estritamente por convênio."""
    if not current_user.is_admin:
        raise HTTPException(status_code=403, detail="Acesso negado.")
    
    from models import WorkerIntegradorOperacao, WorkerIntegrador
    query = db.query(WorkerIntegradorOperacao)
    if id_convenio is not None:
        query = query.filter(WorkerIntegradorOperacao.id_integrador == id_convenio)

    ops = query.all()
    convs = {c.id_integrador: c.nome for c in db.query(WorkerIntegrador).all()}
    
    return [
        {
            "id": op.id,
            "id_convenio": op.id_integrador,
            "nome_convenio": convs.get(op.id_integrador, f"Integrador {op.id_integrador}"),
            "rotina": op.rotina,
            "descricao": op.descricao,
            "ativo": op.ativo,
            "modo_execucao": op.modo_execucao or "automatico"
        }
        for op in ops
    ]


class UpdateOperacaoRequest(BaseModel):
    ativo: Optional[bool] = None
    modo_execucao: Optional[str] = None

@router.put("/worker-operacoes/{id}")
def update_worker_operacao(id: int, req: UpdateOperacaoRequest, db: Session = Depends(get_db), current_user = Depends(get_current_user)):
    """Atualiza status (ativo/inativo) e modo de execução (automático/manual) de uma rotina no worker."""
    if not current_user.is_admin:
        raise HTTPException(status_code=403, detail="Acesso negado.")
    
    from models import WorkerIntegradorOperacao
    op = db.query(WorkerIntegradorOperacao).filter(WorkerIntegradorOperacao.id == id).first()
    if not op:
        raise HTTPException(status_code=404, detail="Operação não encontrada.")
    
    if req.ativo is not None:
        op.ativo = req.ativo
    if req.modo_execucao is not None:
        op.modo_execucao = req.modo_execucao
        
    db.commit()
    return {
        "message": "Operação de workflow atualizada com sucesso.", 
        "id": op.id, 
        "ativo": op.ativo,
        "modo_execucao": op.modo_execucao
    }




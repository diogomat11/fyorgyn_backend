"""Rotas admin da fila de de-para (integracao_mapeamentos) — Gestão Mapeamentos.

Plano: docs/plano_estrategia_mapeamento_integracoes.md (DEV-05). Padrão da casa:
Pydantic schemas no topo, `_require_admin`, HTTPException PT-BR, service em services/.
"""
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from database import get_db
from dependencies import check_integrador_habilitado, get_current_user
from services import mapeamento_service

router = APIRouter(prefix="/mapeamentos", tags=["mapeamentos"])


class VincularRequest(BaseModel):
    id_canonico: int
    observacao: Optional[str] = None


class CriarVincularRequest(BaseModel):
    nome: str
    registro_ans: Optional[str] = None
    abrev: Optional[str] = None
    cbo: Optional[str] = None
    codigo_tiss: Optional[str] = None
    id_convenio: Optional[int] = None
    area: Optional[str] = None
    observacao: Optional[str] = None


class IgnorarRequest(BaseModel):
    observacao: Optional[str] = None


class ReconciliarRequest(BaseModel):
    user_id: Optional[int] = None
    id_integrador: Optional[int] = None
    entidade: Optional[str] = None


class ImportarCatalogoRequest(BaseModel):
    user_id: Optional[int] = None
    dias_passados: int = 90
    dias_futuros: int = 90


def _require_admin(current_user):
    if not current_user.is_admin:
        raise HTTPException(status_code=403, detail="Acesso restrito a administradores.")


def _serializar(m) -> dict:
    return {
        "id": m.id,
        "user_id": m.user_id,
        "id_integrador": m.id_integrador,
        "entidade": m.entidade,
        "id_externo": m.id_externo,
        "nome_externo": m.nome_externo,
        "status": m.status,
        "metodo": m.metodo,
        "observacao": m.observacao,
        "payload_externo": m.payload_externo,
        "criado_em": m.criado_em.isoformat() if m.criado_em else None,
        "vinculado_em": m.vinculado_em.isoformat() if m.vinculado_em else None,
    }


@router.get("")
@router.get("/")
def listar_mapeamentos(
    user_id: Optional[int] = None,
    id_integrador: Optional[int] = None,
    entidade: Optional[str] = None,
    apenas_abertos: bool = True,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    """Lista bindings do de-para (fila de revisão por default)."""
    _require_admin(current_user)
    rows = mapeamento_service.listar_pendentes(db, user_id=user_id,
                                               id_integrador=id_integrador,
                                               entidade=entidade,
                                               apenas_abertos=apenas_abertos)
    return {"mapeamentos": [_serializar(m) for m in rows]}


@router.get("/pendentes")
def listar_pendentes(
    user_id: Optional[int] = None,
    id_integrador: Optional[int] = None,
    entidade: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    """Fila de revisão: bindings pendentes/conflitos."""
    _require_admin(current_user)
    rows = mapeamento_service.listar_pendentes(db, user_id=user_id,
                                               id_integrador=id_integrador,
                                               entidade=entidade, apenas_abertos=True)
    return {"mapeamentos": [_serializar(m) for m in rows]}


@router.get("/resumo")
def resumo(db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    """Contagem pendentes/conflitos/ativos por (integrador, entidade)."""
    _require_admin(current_user)
    from models import IntegracaoMapeamento, WorkerIntegrador
    from sqlalchemy import func as sa_func

    nomes = {i.id_integrador: i.nome for i in db.query(WorkerIntegrador).all()}
    rows = db.query(
        IntegracaoMapeamento.id_integrador,
        IntegracaoMapeamento.entidade,
        sa_func.count(sa_func.filter(IntegracaoMapeamento.status == "pendente")),
        sa_func.count(sa_func.filter(IntegracaoMapeamento.status == "conflito")),
        sa_func.count(sa_func.filter(IntegracaoMapeamento.status == "ativo")),
    ).group_by(IntegracaoMapeamento.id_integrador, IntegracaoMapeamento.entidade).all()
    return {
        "resumo": [
            {
                "id_integrador": r[0],
                "nome_integrador": nomes.get(r[0], f"Integrador {r[0]}"),
                "entidade": r[1],
                "pendentes": int(r[2]),
                "conflitos": int(r[3]),
                "ativos": int(r[4]),
            } for r in rows
        ]
    }


@router.get("/{mapeamento_id}/sugestoes")
def get_sugestoes(mapeamento_id: int, db: Session = Depends(get_db),
                  current_user=Depends(get_current_user)):
    """Candidatos para vincular (exato normalizado + trigram — sugestão nunca auto-bind)."""
    _require_admin(current_user)
    from models import IntegracaoMapeamento
    m = db.query(IntegracaoMapeamento).filter(IntegracaoMapeamento.id == mapeamento_id).first()
    if not m:
        raise HTTPException(status_code=404, detail="Mapeamento não encontrado.")
    return {"sugestoes": mapeamento_service.sugestoes(db, m)}


@router.post("/{mapeamento_id}/vincular")
def vincular(mapeamento_id: int, req: VincularRequest, db: Session = Depends(get_db),
             current_user=Depends(get_current_user)):
    """Vincula a entidade canônica existente (ação da fila de revisão)."""
    _require_admin(current_user)
    row = mapeamento_service.vincular(db, mapeamento_id, req.id_canonico, metodo="manual",
                                      observacao=req.observacao)
    return {"status": "success", "mapeamento": _serializar(row)}


@router.post("/{mapeamento_id}/criar-e-vincular")
def criar_e_vincular(mapeamento_id: int, req: CriarVincularRequest,
                     db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    """Cria a entidade canônica a partir dos dados do portal e vincula."""
    _require_admin(current_user)
    row = mapeamento_service.criar_e_vincular(
        db, mapeamento_id, req.nome,
        extra={"registro_ans": req.registro_ans, "abrev": req.abrev, "cbo": req.cbo,
               "codigo_tiss": req.codigo_tiss, "id_convenio": req.id_convenio,
               "area": req.area, "observacao": req.observacao},
    )
    return {"status": "success", "id_canonico": row.id_canonico, "mapeamento": _serializar(row)}


@router.post("/{mapeamento_id}/ignorar")
def ignorar(mapeamento_id: int, req: IgnorarRequest, db: Session = Depends(get_db),
            current_user=Depends(get_current_user)):
    """Marca o binding como inativo (fora da fila)."""
    _require_admin(current_user)
    row = mapeamento_service.ignorar(db, mapeamento_id, observacao=req.observacao)
    return {"status": "success", "mapeamento": _serializar(row)}


@router.post("/reconciliar")
def reconciliar(req: ReconciliarRequest, db: Session = Depends(get_db),
                current_user=Depends(get_current_user)):
    """Reprocessa placeholders de agendamentos com bindings agora ativos (§5.4.3)."""
    _require_admin(current_user)
    resumo = mapeamento_service.reconciliar(db, user_id=req.user_id,
                                            id_integrador=req.id_integrador,
                                            entidade=req.entidade)
    return {"status": "success", **resumo}


@router.post("/importar-catalogo/{id_integrador}")
def importar_catalogo(id_integrador: int, req: ImportarCatalogoRequest,
                      db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    """Cria o job de importação do catálogo do portal (estágio 1 do pipeline, D5)."""
    _require_admin(current_user)
    from services.integrador_strategy.registry import get_strategy

    user_id = req.user_id or current_user.id
    check_integrador_habilitado(db, current_user, id_integrador)
    strategy = get_strategy(db, id_integrador)
    if "importar_catalogo" not in (strategy.capabilities() or set()):
        raise HTTPException(status_code=403,
                            detail="Operação não suportada pelo integrador.")
    job = strategy.importar_catalogo(user_id, dias_passados=req.dias_passados,
                                     dias_futuros=req.dias_futuros)
    return {"status": "success", "job_id": job.id, "rotina": job.rotina, "user_id": user_id}

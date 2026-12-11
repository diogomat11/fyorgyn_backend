import os
import jwt
from fastapi import Depends, HTTPException, status, Header
from fastapi.concurrency import run_in_threadpool
from sqlalchemy.orm import Session
from sqlalchemy.exc import OperationalError
from database import get_db
from models import User
from datetime import datetime, timedelta

JWT_SECRET = os.getenv("JWT_SECRET", "fyorgyn_jwt_secret_2025_secure_key")
JWT_ALGORITHM = "HS256"


def _query_user_resiliente(db: Session, filtro):
    """Executa lookup de User com 1 retry após queda transiente de SSL do pooler.
    Em indisponibilidade de rede/pool (OSError ou falha persistente), falha rápido
    com HTTP 503 sem vazar sessão ou bloquear o event loop."""
    for tentativa in range(2):
        try:
            return db.query(User).filter(filtro).first()
        except OperationalError:
            try:
                db.rollback()
                db.invalidate()
            except Exception:
                pass
            if tentativa == 1:
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="Banco de dados temporariamente indisponível. Tente novamente em instantes."
                )
        except OSError:
            try:
                db.rollback()
                db.invalidate()
            except Exception:
                pass
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Banco de dados temporariamente indisponível. Tente novamente em instantes."
            )

def get_current_user(authorization: str = Header(None), db: Session = Depends(get_db)):
    if not authorization:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token de autenticação ausente."
        )
    
    if not authorization.startswith("Bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Formato de token inválido. Use 'Bearer <token>'."
        )
    
    token = authorization.split(" ")[1]
    
    # Tentar JWT primeiro
    try:
        payload = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGORITHM])
        user_id = int(payload.get("sub"))
        user = _query_user_resiliente(db, User.id == user_id)
        if user:
            if user.status != "Ativo":
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Usuário inativo."
                )
            if user.validade and user.validade < datetime.now().date():
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Chave de acesso vencida."
                )
            return user
    except (jwt.PyJWTError, ValueError, TypeError):
        pass
        
    # Fallback: API Key
    user = _query_user_resiliente(db, User.api_key == token)
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token inválido ou usuário não encontrado."
        )
        
    if user.status != "Ativo":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Usuário inativo."
        )
        
    if user.validade and user.validade < datetime.now().date():
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Chave de acesso vencida."
        )
        
    return user

def get_allowed_convenio_ids(user: User):
    """Retorna a lista de IDs de convênio permitidos para este usuário."""
    if user.convenio_rel:
        return [c.id_convenio for c in user.convenio_rel]
    if user.id_convenio: # Fallback legado
        return [user.id_convenio]
    return [] # Se vazio, assumimos Admin para rotas que verificam 'if allowed_ids'

def get_protocolo_user(authorization: str = Header(None), db: Session = Depends(get_db)):
    user = get_current_user(authorization, db)
    if not user.permitir_protocolo:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Acesso não autorizado ao módulo de protocolo."
        )
    return user

def get_current_worker_key(authorization: str = Header(None)) -> str:
    """Extrai o worker_key do payload JWT se presente."""
    if not authorization or not authorization.startswith("Bearer "):
        return None
    token = authorization.split(" ")[1]
    try:
        payload = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGORITHM])
        return payload.get("worker_key")
    except Exception:
        return None

def require_perfil(*perfis: str):
    """Dependency factory que valida se o usuário possui um dos perfis exigidos."""
    async def _dependency(user: User = Depends(get_current_user)):
        if user.is_admin:
            return user
        user_perfil = getattr(user, "perfil", "gestor") or "gestor"
        if user_perfil in perfis or user_perfil == "gestor":
            return user
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Acesso negado. Perfil '{user_perfil}' não tem permissão para esta operação."
        )
    return _dependency


def get_effective_user_id(user: User) -> int:
    """Retorna o ID do Gestor (parent_user_id) caso o usuário seja um sub-usuário, garantindo multi-tenancy correto."""
    if user.is_admin:
        return user.id
    return user.parent_user_id if user.parent_user_id else user.id


def check_module_permission(user: User, modulo: str, acao: str = "visualizar") -> bool:
    """Valida se o usuário possui a permissão no módulo e ação especificados."""
    if user.is_admin or (getattr(user, "perfil", "") == "gestor"):
        return True

    perm = getattr(user, "permissoes", {}) or {}
    if not perm:
        # Se não houver permissão customizada, usa default por perfil
        perfil = getattr(user, "perfil", "agendamento")
        if perfil == "agendamento":
            if modulo == "agendamentos":
                return True
            if modulo == "workflow_faturamento":
                return acao in ["visualizar", "filtrar", "sincronizar"]
            return acao == "visualizar"
        elif perfil == "faturamento":
            return True
        elif perfil == "supervisor":
            return True
        return False

    mod_perm = perm.get(modulo, {})
    if isinstance(mod_perm, bool):
        return mod_perm
    if isinstance(mod_perm, dict):
        return bool(mod_perm.get(acao, False))
    return False


# ── Vínculo User↔Integrador (plano docs/plano_integradores_agendamento.md, D3) ──

def get_integradores_agendamento_usuario(db, user: User) -> list:
    """Ids (espaço W) dos integradores tipo 'agendamento' habilitados para o tenant.

    - Admin: todos os integradores de agendamento ativos no worker.
    - Gestor: vínculos ativos em user_integradores (interseção com integradores ativos).
    - Sub-usuário: vínculos do gestor (via get_effective_user_id).
    """
    from models import UserIntegrador, WorkerIntegrador
    ativos = {
        r[0] for r in db.query(WorkerIntegrador.id_integrador).filter(
            WorkerIntegrador.tipo_operacao == "agendamento",
            WorkerIntegrador.ativo == True  # noqa: E712
        ).all()
    }
    if user.is_admin:
        return sorted(ativos)
    vinculados = {
        v[0] for v in db.query(UserIntegrador.id_integrador).filter(
            UserIntegrador.user_id == get_effective_user_id(user),
            UserIntegrador.ativo == True  # noqa: E712
        ).all()
    }
    return sorted(vinculados & ativos)


def check_integrador_habilitado(db, user: User, id_integrador: int, nome_integrador: str = None) -> None:
    """Levanta 403 se o tenant não tiver o integrador (espaço W) habilitado."""
    if user.is_admin:
        return
    if id_integrador not in get_integradores_agendamento_usuario(db, user):
        from models import WorkerIntegrador
        ing = db.query(WorkerIntegrador).filter(
            WorkerIntegrador.id_integrador == id_integrador
        ).first()
        nome = nome_integrador or (ing.nome if ing else str(id_integrador))
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Integrador {nome} não habilitado para este usuário."
        )


def require_integrador_agendamento():
    """Dependency factory: exige que o tenant tenha ao menos um integrador de
    agendamento vinculado (rotas de OPs de portal)."""
    async def _dependency(
        user: User = Depends(get_current_user),
        db: Session = Depends(get_db)
    ):
        if not user.is_admin:
            habilitados = await run_in_threadpool(get_integradores_agendamento_usuario, db, user)
            if not habilitados:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Nenhum integrador de agendamento habilitado para este usuário."
                )
        return user
    return _dependency



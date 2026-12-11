import os
import requests
import json
import random
from typing import List, Optional
from sqlalchemy.orm import Session
from fastapi import HTTPException
from models import Carteirinha, Convenio, UserConvenio, Job, Procedimento

BACKEND_WORKER_URL = os.getenv("BACKEND_WORKER_URL", "http://localhost:8001")
BPO_API_KEY = os.getenv("BPO_API_KEY", "bpo_secret_api_key_2026")
MY_WEBHOOK_URL = os.getenv("MY_WEBHOOK_URL", "http://localhost:8000/api/jobs/webhook")


def _get_procedimentos_habilitados(db: Session, id_convenio: int) -> List[str]:
    """
    Retorna a lista de codigos_procedimento ativos para o convenio informado.

    Usado para injetar `procedimentos_habilitados` nos params do job quando o
    convenio requer validacao de prestador (ex.: Unimed Goiania, id_convenio=3).
    O worker usa essa lista para marcar guias cujo procedimento esta habilitado.

    Retorna lista vazia se nada for encontrado (compativel com worker que trata
    ausencia da lista como "nao filtrar").
    """
    try:
        rows = db.query(Procedimento.codigo_procedimento).filter(
            Procedimento.id_convenio == id_convenio,
            Procedimento.status == "ativo"
        ).all()
        return [r[0] for r in rows if r[0]]
    except Exception:
        return []


def _enrich_params_with_convenio_config(db: Session, id_convenio: Optional[int], p_dict: dict, cache: Optional[dict] = None) -> dict:
    """
    Enriquece p_dict com a configuracao do convenio:
    - prazo_pei_dias: prazo do PEI (validade no hub + cutoff de paginacao no scraper op1)
    - guias_multiprestador: regra de captura/saldo no scraper (op2)
    - procedimentos_habilitados: codigos ativos do convenio (Unimed Goiania, id_convenio=3),
      conforme especificacao valida_prestador_replication_prompt.yaml.

    Idempotente: nao sobrescreve chave ja presente no payload.
    `cache` (opcional) evita N queries do convenio em loops com muitas carteirinhas.
    """
    if id_convenio is None:
        return p_dict

    # Lookup do convenio (com cache opcional para loops grandes; miss cacheado = None)
    _cache_key = ("convenio", id_convenio)
    if cache is not None and _cache_key in cache:
        convenio = cache[_cache_key]
    else:
        convenio = db.query(Convenio).filter(Convenio.id_convenio == id_convenio).first()
        if cache is not None:
            cache[_cache_key] = convenio

    if convenio is None:
        return p_dict

    if "prazo_pei_dias" not in p_dict and convenio.prazo_pei_dias:
        p_dict["prazo_pei_dias"] = convenio.prazo_pei_dias
    if "guias_multiprestador" not in p_dict:
        p_dict["guias_multiprestador"] = bool(convenio.guias_multiprestador)

    if id_convenio == 3 and "procedimentos_habilitados" not in p_dict:
        _procs_key = ("procs", id_convenio)
        if cache is not None and _procs_key in cache:
            procs = cache[_procs_key]
        else:
            procs = _get_procedimentos_habilitados(db, id_convenio) or None
            if cache is not None:
                cache[_procs_key] = procs
        if procs:
            p_dict["procedimentos_habilitados"] = procs
    return p_dict

def _stamp_id_integrador(jobs_payload: List[dict], db: Session) -> None:
    """
    Envelope do hub: carimba params['id_integrador'] em cada job a partir de
    convenios.id_integrador. É o hub quem ENVELOPA o integrador do job; a ponte
    (backend_worker) garante o carimbo em paths diretos e o Local_worker o
    consome para despachar o pacote do integrador (ex.: 102-caesan).
    """
    cache = {}
    for job in jobs_payload:
        p = job.get("params")
        if not isinstance(p, dict) or p.get("id_integrador") or not job.get("id_convenio"):
            continue
        conv_id = job["id_convenio"]
        if conv_id not in cache:
            row = db.query(Convenio.id_integrador).filter(Convenio.id_convenio == conv_id).first()
            cache[conv_id] = row[0] if row and row[0] else None
        if cache[conv_id]:
            p["id_integrador"] = cache[conv_id]


def _send_jobs_to_worker_with_ids(jobs_payload: List[dict], db: Optional[Session] = None) -> List[int]:
    if not jobs_payload:
        return []

    # Envelope: todo job sai do hub já identificado com o seu integrador
    if db is not None:
        _stamp_id_integrador(jobs_payload, db)
    else:
        try:
            from database import SessionLocal
            _s = SessionLocal()
            try:
                _stamp_id_integrador(jobs_payload, _s)
            finally:
                _s.close()
        except Exception as stamp_err:
            # A ponte (backend_worker._create_job_db) completa o carimbo se ausente
            print(f"[job_service] Aviso: id_integrador não carimbado no hub ({stamp_err}); ponte garantirá.")

    headers = {
        "Authorization": f"Bearer {BPO_API_KEY}",
        "Content-Type": "application/json"
    }
    url = f"{BACKEND_WORKER_URL}/api/v1/jobs/batch"
    try:
        # Timeout proporcional ao lote: lotes grandes (ex.: 1.4k guias do Fature)
        # levam bem mais que 20s para serem gravados pela ponte — timeout fixo
        # devolvia 502 ao frontend com os jobs sendo criados (incidente do PO).
        batch_timeout = min(20 + len(jobs_payload), 300)
        response = requests.post(url, json={"jobs": jobs_payload}, headers=headers, timeout=batch_timeout)
        if response.status_code == 201:
            created = response.json()
            if isinstance(created, list):
                return [item["id"] for item in created if isinstance(item, dict) and item.get("id") is not None]
            return []
        else:
            raise HTTPException(status_code=502, detail=f"Erro ao enviar jobs ao backend_worker: {response.text}")
    except Exception as e:
        if isinstance(e, HTTPException):
            raise e
        raise HTTPException(status_code=502, detail=f"Falha de conexão com backend_worker: {str(e)}")


def _send_jobs_to_worker(jobs_payload: List[dict], db: Optional[Session] = None) -> int:
    return len(_send_jobs_to_worker_with_ids(jobs_payload, db=db))

def create_jobs_bulk(db: Session, carteirinha_ids: List[int], id_convenio: Optional[int] = None, rotina: Optional[str] = None, params: Optional[str] = None, user_id: Optional[int] = None) -> int:
    """
    Creates multiple jobs for existing carteirinhas and sends them to backend_worker.
    """
    if not carteirinha_ids:
        return 0
        
    q_carts = db.query(Carteirinha).filter(Carteirinha.id.in_(carteirinha_ids))
    if user_id is not None:
        q_carts = q_carts.filter(Carteirinha.user_id == user_id)
    carteirinhas = q_carts.all()
    if not carteirinhas:
        return 0

    base_p_dict = json.loads(params) if params else {}
    jobs_payload = []
    _conv_cache = {}  # cache de config de convenio (evita N queries em loops grandes)

    for cart in carteirinhas:
        p_dict = base_p_dict.copy()
        
        # Injetar dados do paciente
        p_dict["Paciente"] = p_dict.get("Paciente") or cart.paciente or ""
        p_dict["Carteira"] = p_dict.get("Carteira") or cart.carteirinha or ""
        p_dict["TarjaMagnetica"] = p_dict.get("TarjaMagnetica") or getattr(cart, "tarja_magnetica", "") or ""
        # Evoluir: UUID do paciente no portal — ops por paciente (ex.: op8 relatórios médicos)
        if getattr(cart, "id_paciente", None):
            p_dict["id_paciente"] = p_dict.get("id_paciente") or str(cart.id_paciente).strip()
        
        # Enriquecer credenciais do convênio
        target_conv_id = id_convenio or cart.id_convenio
        if target_conv_id and user_id:
            uconv = db.query(UserConvenio).filter(
                UserConvenio.user_id == user_id,
                UserConvenio.id_convenio == target_conv_id
            ).first()
            if uconv:
                p_dict["login"] = p_dict.get("login") or uconv.login
                p_dict["senha_criptografada"] = p_dict.get("senha_criptografada") or uconv.senha_criptografada
                
                req_prestador = (
                    (p_dict.get("cod_prestador") if isinstance(p_dict.get("cod_prestador"), str) and p_dict.get("cod_prestador").strip() else None) or
                    (p_dict.get("codigoPrestador") if isinstance(p_dict.get("codigoPrestador"), str) and p_dict.get("codigoPrestador").strip() else None) or
                    (p_dict.get("prestador") if isinstance(p_dict.get("prestador"), str) and p_dict.get("prestador").strip() else None)
                )
                final_prestador = req_prestador or uconv.cod_prestador or ""
                p_dict["cod_prestador"] = final_prestador
                p_dict["codigoPrestador"] = final_prestador

                p_dict["login_fat"] = p_dict.get("login_fat") or uconv.login_fat
                p_dict["senha_fat_criptografada"] = p_dict.get("senha_fat_criptografada") or uconv.senha_fat_criptografada
                
        # Injetar webhook_url
        p_dict["webhook_url"] = MY_WEBHOOK_URL

        # Enriquecer com config do convenio (prazo PEI, multiprestador, procedimentos)
        p_dict = _enrich_params_with_convenio_config(db, target_conv_id, p_dict, _conv_cache)

        job_data = {
            "carteirinha_id": cart.id,
            "id_convenio": target_conv_id,
            "user_id": user_id,
            "rotina": rotina,
            "priority": 0,
            "params": p_dict,
            "max_attempts": 3
        }
        jobs_payload.append(job_data)

    return _send_jobs_to_worker(jobs_payload)

def create_all_jobs(db: Session, id_convenio: Optional[int] = None, rotina: Optional[str] = None, params: Optional[str] = None, user_id: Optional[int] = None) -> int:
    """
    Creates jobs for ALL non-temporary carteirinhas and sends them to backend_worker.
    """
    query = db.query(Carteirinha).filter(Carteirinha.is_temporary == False)
    if id_convenio is not None:
        query = query.filter(Carteirinha.id_convenio == id_convenio)
    
    all_carteirinhas = query.all()
    if not all_carteirinhas:
        return 0
        
    base_p_dict = json.loads(params) if params else {}
    jobs_payload = []
    _conv_cache = {}  # cache de config de convenio (evita N queries em loops grandes)

    for cart in all_carteirinhas:
        p_dict = base_p_dict.copy()
        
        p_dict["Paciente"] = p_dict.get("Paciente") or cart.paciente or ""
        p_dict["Carteira"] = p_dict.get("Carteira") or cart.carteirinha or ""
        p_dict["TarjaMagnetica"] = p_dict.get("TarjaMagnetica") or getattr(cart, "tarja_magnetica", "") or ""
        
        target_conv_id = id_convenio or cart.id_convenio
        if target_conv_id and user_id:
            uconv = db.query(UserConvenio).filter(
                UserConvenio.user_id == user_id,
                UserConvenio.id_convenio == target_conv_id
            ).first()
            if uconv:
                p_dict["login"] = p_dict.get("login") or uconv.login
                p_dict["senha_criptografada"] = p_dict.get("senha_criptografada") or uconv.senha_criptografada
                
                req_prestador = (
                    (p_dict.get("cod_prestador") if isinstance(p_dict.get("cod_prestador"), str) and p_dict.get("cod_prestador").strip() else None) or
                    (p_dict.get("codigoPrestador") if isinstance(p_dict.get("codigoPrestador"), str) and p_dict.get("codigoPrestador").strip() else None) or
                    (p_dict.get("prestador") if isinstance(p_dict.get("prestador"), str) and p_dict.get("prestador").strip() else None)
                )
                final_prestador = req_prestador or uconv.cod_prestador or ""
                p_dict["cod_prestador"] = final_prestador
                p_dict["codigoPrestador"] = final_prestador

                p_dict["login_fat"] = p_dict.get("login_fat") or uconv.login_fat
                p_dict["senha_fat_criptografada"] = p_dict.get("senha_fat_criptografada") or uconv.senha_fat_criptografada
                
        p_dict["webhook_url"] = MY_WEBHOOK_URL

        # Enriquecer com config do convenio (prazo PEI, multiprestador, procedimentos)
        p_dict = _enrich_params_with_convenio_config(db, target_conv_id, p_dict, _conv_cache)

        job_data = {
            "carteirinha_id": cart.id,
            "id_convenio": target_conv_id,
            "user_id": user_id,
            "rotina": rotina,
            "priority": 0,
            "params": p_dict,
            "max_attempts": 3
        }
        jobs_payload.append(job_data)

    return _send_jobs_to_worker(jobs_payload)

def create_temp_job(db: Session, carteirinha: str, paciente: str, id_convenio: Optional[int] = None, rotina: Optional[str] = None, params: Optional[str] = None, user_id: Optional[int] = None) -> int:
    """
    Creates a temporary patient and job, then sends it to backend_worker.
    """
    query = db.query(Carteirinha).filter(Carteirinha.carteirinha == carteirinha)
    if user_id is not None:
        query = query.filter(Carteirinha.user_id == user_id)
    existing = query.first()
    cart_id = None
    
    if existing:
        if existing.is_temporary:
            existing.expires_at = datetime.utcnow() + timedelta(hours=1)
            existing.paciente = paciente
        cart_id = existing.id
    else:
        fake_id_paciente = random.randint(900000, 999999) 
        new_cart = Carteirinha(
            carteirinha=carteirinha,
            paciente=paciente,
            id_paciente=fake_id_paciente,
            is_temporary=True,
            expires_at=datetime.utcnow() + timedelta(hours=1),
            user_id=user_id
        )
        db.add(new_cart)
        db.flush()
        cart_id = new_cart.id
    
    if not rotina:
        rotina = "consulta_guias" if id_convenio == 3 or id_convenio == 2 else None
        
    p_dict = json.loads(params) if params else {}
    p_dict["Paciente"] = p_dict.get("Paciente") or paciente
    p_dict["Carteira"] = p_dict.get("Carteira") or carteirinha
    
    if id_convenio and user_id:
        uconv = db.query(UserConvenio).filter(
            UserConvenio.user_id == user_id,
            UserConvenio.id_convenio == id_convenio
        ).first()
        if uconv:
            p_dict["login"] = p_dict.get("login") or uconv.login
            p_dict["senha_criptografada"] = p_dict.get("senha_criptografada") or uconv.senha_criptografada
            
            req_prestador = (
                (p_dict.get("cod_prestador") if isinstance(p_dict.get("cod_prestador"), str) and p_dict.get("cod_prestador").strip() else None) or
                (p_dict.get("codigoPrestador") if isinstance(p_dict.get("codigoPrestador"), str) and p_dict.get("codigoPrestador").strip() else None) or
                (p_dict.get("prestador") if isinstance(p_dict.get("prestador"), str) and p_dict.get("prestador").strip() else None)
            )
            final_prestador = req_prestador or uconv.cod_prestador or ""
            p_dict["cod_prestador"] = final_prestador
            p_dict["codigoPrestador"] = final_prestador

            p_dict["login_fat"] = p_dict.get("login_fat") or uconv.login_fat
            p_dict["senha_fat_criptografada"] = p_dict.get("senha_fat_criptografada") or uconv.senha_fat_criptografada
            
    p_dict["webhook_url"] = MY_WEBHOOK_URL

    # Enriquecer com config do convenio (prazo PEI, multiprestador, procedimentos)
    p_dict = _enrich_params_with_convenio_config(db, id_convenio, p_dict)

    job_data = {
        "carteirinha_id": cart_id,
        "id_convenio": id_convenio,
        "user_id": user_id,
        "rotina": rotina,
        "priority": 0,
        "params": p_dict,
        "max_attempts": 3
    }

    _send_jobs_to_worker([job_data])
    return 1



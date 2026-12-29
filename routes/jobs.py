from fastapi import APIRouter, Depends, HTTPException, Body, Query, UploadFile, File, Form, BackgroundTasks, Request
from fastapi.responses import StreamingResponse, JSONResponse
from dependencies import get_current_user
from sqlalchemy.orm import Session, defer
from database import get_db
from models import Job, Carteirinha, Convenio, UserConvenio, CorpoClinico, BaseGuia, Log
from typing import List, Optional
from pydantic import BaseModel
from datetime import date, datetime, timedelta, timezone
import pandas as pd
import json
from io import BytesIO
import os
import requests
import re
import urllib.parse
from security_utils import decrypt_password
from timezone_utils import localize_datetime
from services import storage_service
from services.webhook_security import verificar_hmac_hub

router = APIRouter(
    prefix="/jobs",
    tags=["Jobs"]
)

_ROTINAS_SYNC_GRUPOS = (
    {"5", "op5", "op5_faturamento", "op5_importar_faturamento"},
    {"17", "op17_importar_conferencia"},
    {"4", "op4", "op4_lote", "op4_importar_faturamento"},
)


def _verificar_job_sync_lote_ativo(
    db: Session,
    user_id: int,
    id_convenio: int,
    rotina: Optional[str],
    params_raw,
) -> None:
    """Bloqueia novo job de sincronização se o mesmo lote já tiver job ativo ou com < 3 tentativas."""
    rotina_norm = str(rotina or "").strip().lower()
    rotinas_grupo = next((g for g in _ROTINAS_SYNC_GRUPOS if rotina_norm in g), None)
    if not rotinas_grupo:
        return

    try:
        p_req = json.loads(params_raw) if isinstance(params_raw, str) else (params_raw or {})
    except Exception:
        return
    if not isinstance(p_req, dict):
        return

    lote_id = p_req.get("id_lote_interno") or p_req.get("id_lote")
    numero_lote = p_req.get("numero_lote")
    if lote_id is None and numero_lote is None:
        return

    from sqlalchemy import and_, func, or_
    candidatos = db.query(Job).filter(
        Job.user_id == user_id,
        Job.id_convenio == id_convenio,
        Job.rotina.in_(list(rotinas_grupo)),
        or_(
            Job.status.in_(["pending", "processing", "running"]),
            and_(Job.status == "error", func.coalesce(Job.attempts, 0) < 3),
        ),
    ).all()

    for cand in candidatos:
        try:
            p_cand = json.loads(cand.params) if isinstance(cand.params, str) else (cand.params or {})
        except Exception:
            continue
        if not isinstance(p_cand, dict):
            continue
        cand_lote_id = p_cand.get("id_lote_interno") or p_cand.get("id_lote")
        mesmo_lote = (
            lote_id is not None and cand_lote_id is not None and str(cand_lote_id) == str(lote_id)
        ) or (
            lote_id is None and numero_lote is not None and str(p_cand.get("numero_lote") or "") == str(numero_lote)
        )
        if mesmo_lote:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"Já existe uma sincronização em andamento ou aguardando retentativa para este lote "
                    f"(Job #{cand.id}, status={cand.status}, tentativas={cand.attempts or 0}/3)."
                ),
            )

def get_evoluir_session(db: Session, user_id: int) -> requests.Session:
    uconv = db.query(UserConvenio).filter(
        UserConvenio.user_id == user_id,
        UserConvenio.id_convenio == 100 # Evoluir
    ).first()
    if not uconv or not uconv.login or not uconv.senha_criptografada:
        raise ValueError("Credenciais do Evoluir não encontradas para este usuário.")
        
    username = uconv.login
    password = decrypt_password(uconv.senha_criptografada)
    
    session = requests.Session()
    session.headers.update({
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    })
    
    login_url = "https://sistemaevoluir.com.br/login"
    try:
        r_get = session.get(login_url, timeout=10)
    except Exception as e:
        raise ConnectionError(f"Erro de timeout ou conexão ao acessar Evoluir: {str(e)}")
        
    if r_get.status_code != 200:
        raise ConnectionError(f"Erro ao acessar página de login da Evoluir: {r_get.status_code}")
        
    html = r_get.text
    token_match = re.search(r'name="_token"\s+value="([^"]+)"', html)
    if not token_match:
        token_match = re.search(r'csrf-token"\s+content="([^"]+)"', html)
        
    if not token_match:
        raise ValueError("Token CSRF não encontrado na página de login da Evoluir.")
        
    csrf_token = token_match.group(1)
    
    # Do login POST
    login_data = {
        "_token": csrf_token,
        "user": username,
        "password": password
    }
    
    try:
        r_post = session.post(login_url, data=login_data, allow_redirects=True, timeout=10)
    except Exception as e:
        raise ConnectionError(f"Erro de timeout ou conexão ao autenticar na Evoluir: {str(e)}")
        
    if r_post.status_code != 200 or "login" in r_post.url.lower():
        raise ConnectionError("Falha na autenticação do portal Evoluir via API.")
        
    return session


def download_evoluir_pdf_auth(db: Session, user_id: int, evoluir_url: str, base_url: str, session: Optional[requests.Session] = None) -> str:
    # 1. GET the PDF content
    parsed_url = urllib.parse.urlparse(evoluir_url)
    encoded_path = urllib.parse.quote(parsed_url.path)
    encoded_query = urllib.parse.quote(parsed_url.query, safe="=&")
    
    url_to_fetch = urllib.parse.urlunparse((
        parsed_url.scheme,
        parsed_url.netloc,
        encoded_path,
        parsed_url.params,
        encoded_query,
        parsed_url.fragment
    ))

    # If session is not provided, create one and login
    if not session:
        session = get_evoluir_session(db, user_id)

    try:
        r_pdf = session.get(url_to_fetch, timeout=15)
    except Exception as e:
        raise ConnectionError(f"Erro de timeout ou conexão ao baixar anexo da Evoluir: {str(e)}")
        
    if r_pdf.status_code != 200:
        raise ConnectionError(f"Erro ao baixar PDF do Evoluir ({r_pdf.status_code}): {r_pdf.text[:200]}")
        
    # Define o nome do arquivo (com sufixo conforme o tipo de URL do Evoluir)
    original_basename = os.path.basename(parsed_url.path)
    base_name, ext = os.path.splitext(original_basename)
    if not ext:
        ext = ".pdf"

    if "/pdf/ii/" in evoluir_url:
        filename = f"{base_name}-ANEXOII{ext}"
    elif "/pdf/" in evoluir_url:
        filename = f"{base_name}-PTS{ext}"
    else:
        if not original_basename.lower().endswith(".pdf"):
            filename = f"{original_basename}.pdf"
        else:
            filename = original_basename

    # Persiste no Supabase Storage (bucket 'anexos') com fallback local.
    anexo_url = storage_service.save_anexo(filename, r_pdf.content, content_type="application/pdf")
    # Garante URL absoluta (o worker consome o anexo por essa URL).
    if anexo_url.startswith("/"):
        anexo_url = f"{base_url.rstrip('/')}{anexo_url}"
    return anexo_url


@router.post("/upload-anexo")
def upload_anexo(
    file: UploadFile = File(...),
    current_user = Depends(get_current_user)
):
    # Salva o anexo no Supabase Storage (bucket 'anexos') com fallback local.
    try:
        conteudo = file.file.read()
        url = storage_service.save_anexo(
            file.filename or "anexo",
            conteudo,
            content_type=file.content_type or "application/octet-stream",
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Erro ao salvar anexo: {str(e)}")

    return {"url": url}

class TemporaryPatientData(BaseModel):
    carteirinha: str
    paciente: str

class CreateJobRequest(BaseModel):
    type: str # 'single', 'multiple', 'all', 'temp'
    carteirinha_ids: Optional[List[int]] = None
    temp_patient: Optional[TemporaryPatientData] = None
    rotina: Optional[str] = None
    params: Optional[str] = None
    id_convenio: Optional[int] = None

@router.post("/")
def create_jobs(
    request: CreateJobRequest, 
    fastapi_req: Request,
    db: Session = Depends(get_db),
    current_user = Depends(get_current_user)
):
    import json
    from dependencies import get_effective_user_id

    # Mandatory Credential Validation for the selected Convenio
    target_convenio_id = request.id_convenio
    if not target_convenio_id and request.carteirinha_ids and len(request.carteirinha_ids) > 0:
        cart_temp = db.query(Carteirinha).filter(Carteirinha.id == request.carteirinha_ids[0]).first()
        if cart_temp:
            target_convenio_id = cart_temp.id_convenio

    if target_convenio_id:
        target_uid = get_effective_user_id(current_user)
        uconv = db.query(UserConvenio).filter(
            UserConvenio.user_id == target_uid,
            UserConvenio.id_convenio == target_convenio_id,
            UserConvenio.login.isnot(None),
            UserConvenio.senha_criptografada.isnot(None)
        ).first()
        if not uconv or not uconv.login or not uconv.senha_criptografada:
            conv_obj = db.query(Convenio).filter(Convenio.id_convenio == target_convenio_id).first()
            conv_name = conv_obj.nome if conv_obj else f"ID {target_convenio_id}"
            raise HTTPException(
                status_code=400,
                detail=f"Credenciais não cadastradas para o convênio '{conv_name}'. Cadastre as credenciais em Credenciais Portais antes de criar o Job."
            )

    # ── Regra do lote por período (Unimed — plano lote_strategy): job OP4 deve
    #    permear APENAS UM lote. O backend valida o intervalo e vincula
    #    automaticamente params.id_lote ao lote correspondente. ──
    if str(request.rotina or "").lower() in OP4_ROTINAS and target_convenio_id:
        from services.lote_strategy import get_lote_strategy
        _strategy = get_lote_strategy(db, target_convenio_id)
        if type(_strategy).__name__ == "UnimedPeriodoLoteStrategy":
            from datetime import datetime as _dt
            from services.lote_strategy.unimed_periodo import validar_intervalo_em_lote_unico
            try:
                _p = json.loads(request.params) if request.params else {}
            except Exception:
                _p = {}
            if not isinstance(_p, dict):
                _p = {}
            _d_ini = str(_p.get("data_ini") or "").strip()
            _d_fim = str(_p.get("data_fim") or "").strip()
            if not _d_ini or not _d_fim:
                raise HTTPException(status_code=400,
                                    detail="Informe data_ini e data_fim (DD/MM/YYYY) para a OP4.")
            try:
                _dt_ini = _dt.strptime(_d_ini, "%d/%m/%Y").date()
                _dt_fim = _dt.strptime(_d_fim, "%d/%m/%Y").date()
            except Exception:
                raise HTTPException(status_code=400, detail="Datas inválidas: use DD/MM/YYYY.")
            _lote = validar_intervalo_em_lote_unico(
                db, target_convenio_id, get_effective_user_id(current_user), _dt_ini, _dt_fim)
            _p["id_lote"] = _lote.id_lote
            request.params = json.dumps(_p)

    # Bloqueio de duplicidade para sincronização de lote (evita double-click / corrida):
    # impede novo job se já houver outro pending/processing/running ou error com attempts < 3.
    if target_convenio_id and request.params:
        _verificar_job_sync_lote_ativo(
            db,
            user_id=get_effective_user_id(current_user),
            id_convenio=target_convenio_id,
            rotina=request.rotina,
            params_raw=request.params,
        )

    # Interceptar e baixar URLs do Evoluir
    if request.params:
        try:
            p_dict_temp = json.loads(request.params)
            
            shared_session = None
            downloaded_urls_cache = {}
            def get_or_download(url):
                nonlocal shared_session
                if url not in downloaded_urls_cache:
                    if shared_session is None:
                        try:
                            shared_session = get_evoluir_session(db, current_user.id)
                        except Exception as e:
                            print(f"Error in lazy login session creation: {e}")
                    
                    downloaded_urls_cache[url] = download_evoluir_pdf_auth(
                        db, current_user.id, url, str(fastapi_req.base_url).rstrip('/'), shared_session
                    )
                return downloaded_urls_cache[url]

            def intercept_and_download_urls(obj):
                if isinstance(obj, dict):
                    new_dict = {}
                    for k, v in obj.items():
                        if isinstance(v, str) and "sistemaevoluir.com.br" in v.lower():
                            new_dict[k] = get_or_download(v)
                        else:
                            new_dict[k] = intercept_and_download_urls(v)
                    return new_dict
                elif isinstance(obj, list):
                    return [intercept_and_download_urls(item) for item in obj]
                else:
                    return obj

            p_dict_temp = intercept_and_download_urls(p_dict_temp)
            request.params = json.dumps(p_dict_temp)
        except Exception as e:
            if isinstance(e, HTTPException):
                raise e
            raise HTTPException(status_code=400, detail=f"Erro ao interceptar e baixar anexos da Evoluir: {str(e)}")

    # Enrich and normalize job parameters for authorization/job execution
    try:
        p_dict = json.loads(request.params) if request.params else {}
        
        # 1. Fetch patient and convenio details
        if request.carteirinha_ids and len(request.carteirinha_ids) > 0:
            cart = db.query(Carteirinha).filter(Carteirinha.id == request.carteirinha_ids[0]).first()
            if cart:
                p_dict["Paciente"] = p_dict.get("Paciente") or cart.paciente or ""
                p_dict["Carteira"] = p_dict.get("Carteira") or cart.carteirinha or ""
                p_dict["TarjaMagnetica"] = p_dict.get("TarjaMagnetica") or getattr(cart, "tarja_magnetica", "") or ""
                
                # Enrich with exact keys for IPASGO
                if request.id_convenio == 6 or cart.id_convenio == 6:
                    p_dict["carteira"] = p_dict.get("carteira") or cart.carteirinha or ""
                    p_dict["paciente_CID"] = p_dict.get("paciente_CID") or getattr(cart, "cid", "") or ""

                # Enrich with exact keys for Evoluir
                if request.id_convenio == 100 or cart.id_convenio == 100:
                    p_dict["id_paciente"] = p_dict.get("id_paciente") or getattr(cart, "id_paciente", "") or ""
                    p_dict["nome_paciente"] = p_dict.get("nome_paciente") or cart.paciente or ""
                    p_dict["paciente"] = p_dict.get("paciente") or cart.paciente or ""

                conv = db.query(Convenio).filter(Convenio.id_convenio == cart.id_convenio).first()
                if conv:
                    p_dict["convenio"] = p_dict.get("convenio") or conv.nome or ""
        
        # 2. Extract Cod_procedimento_Aut and Qtde
        procs = p_dict.get("procedimentos", [])
        if procs and len(procs) > 0:
            p_dict["Cod_procedimento_Aut"] = p_dict.get("Cod_procedimento_Aut") or procs[0].get("codigo_procedimento") or ""
            p_dict["Qtde"] = p_dict.get("Qtde") or procs[0].get("qtde_solicitada") or 1
            if request.id_convenio == 6:
                p_dict["codigoProcedimento_aut"] = p_dict.get("codigoProcedimento_aut") or procs[0].get("codigo_procedimento") or ""
                p_dict["qtde"] = p_dict.get("qtde") or str(procs[0].get("qtde_solicitada") or 1)
        elif p_dict.get("codigo_procedimento"):
            p_dict["Cod_procedimento_Aut"] = p_dict.get("Cod_procedimento_Aut") or p_dict.get("codigo_procedimento")
            p_dict["Qtde"] = p_dict.get("Qtde") or p_dict.get("qtde_solicitada") or 1
            if request.id_convenio == 6:
                p_dict["codigoProcedimento_aut"] = p_dict.get("codigoProcedimento_aut") or p_dict.get("codigo_procedimento") or ""
                p_dict["qtde"] = p_dict.get("qtde") or str(p_dict.get("qtde_solicitada") or 1)
            
        # 3. Retrieve professional details from database if id_profissional is provided
        id_prof = p_dict.get("id_profissional")
        if id_prof:
            prof = db.query(CorpoClinico).filter(CorpoClinico.id_profissional == str(id_prof)).first()
            if prof:
                p_dict["Profissional_nome"] = p_dict.get("Profissional_nome") or prof.nome or ""
                p_dict["Profissional_cod_convenio"] = p_dict.get("Profissional_cod_convenio") or prof.codigo_ipasgo or ""
                p_dict["Profissional_nomeConselho"] = p_dict.get("Profissional_nomeConselho") or prof.conselho or ""
                p_dict["Profisisonal_NumerConselho"] = p_dict.get("Profisisonal_NumerConselho") or prof.registro or ""
                p_dict["Profissional_UFConselho"] = p_dict.get("Profissional_UFConselho") or prof.UF or ""
                p_dict["Profissional_CBO"] = p_dict.get("Profissional_CBO") or prof.CBO or ""
                
                if request.id_convenio == 6:
                    p_dict["profissional_codigo_ipasgo"] = p_dict.get("profissional_codigo_ipasgo") or prof.codigo_ipasgo or ""
                    p_dict["profissional_CBO"] = p_dict.get("profissional_CBO") or prof.CBO or ""
                
        # 4. Retrieve doctor (medico) details from database if id_medico is provided
        id_med = p_dict.get("id_medico")
        if id_med:
            med = db.query(CorpoClinico).filter(CorpoClinico.id_profissional == str(id_med)).first()
            if med:
                p_dict["Medico_Nome"] = p_dict.get("Medico_Nome") or med.nome or ""
                p_dict["Medico_NomeConselho"] = p_dict.get("Medico_NomeConselho") or med.conselho or ""
                p_dict["Medico_NumeroConselho"] = p_dict.get("Medico_NumeroConselho") or med.registro or ""
                p_dict["Medico_UFConselho"] = p_dict.get("Medico_UFConselho") or med.UF or ""
                p_dict["Medico_CBO"] = p_dict.get("Medico_CBO") or med.CBO or ""
        elif p_dict.get("medico_mesmo_profissional") and id_prof:
            prof = db.query(CorpoClinico).filter(CorpoClinico.id_profissional == str(id_prof)).first()
            if prof:
                p_dict["Medico_Nome"] = p_dict.get("Medico_Nome") or prof.nome or ""
                p_dict["Medico_NomeConselho"] = p_dict.get("Medico_NomeConselho") or prof.conselho or ""
                p_dict["Medico_NumeroConselho"] = p_dict.get("Medico_NumeroConselho") or prof.registro or ""
                p_dict["Medico_UFConselho"] = p_dict.get("Medico_UFConselho") or prof.UF or ""
                p_dict["Medico_CBO"] = p_dict.get("Medico_CBO") or prof.CBO or ""

        # 5. Flatten attachments (Anexo1, TipoAnexo1, Anexo2, TipoAnexo2 ...)
        anex_list = p_dict.get("anexos", [])
        if anex_list:
            for idx, a in enumerate(anex_list):
                p_dict[f"Anexo{idx+1}"] = p_dict.get(f"Anexo{idx+1}") or a.get("nome") or ""
                p_dict[f"TipoAnexo{idx+1}"] = p_dict.get(f"TipoAnexo{idx+1}") or a.get("tipo") or ""
            
            # Map strict attachments for IPASGO
            if request.id_convenio == 6:
                TIPO_MAP = {
                    "pedido médico":          "anexo_RM",
                    "pedido medico":          "anexo_RM",
                    "relatório médico":       "anexo_RM",
                    "relatorio medico":       "anexo_RM",
                    "rm":                     "anexo_RM",
                    "avaliação inicial":      "anexo_AI",
                    "avaliacao inicial":      "anexo_AI",
                    "pts/relatório clínico":  "anexo_RC",
                    "pts/relatorio clinico":  "anexo_RC",
                    "relatório clínico":      "anexo_RC",
                    "relatorio clinico":      "anexo_RC",
                    "rc":                     "anexo_RC",
                }
                for a in anex_list:
                    tipo_key = (a.get("tipo") or "").lower().strip()
                    campo = TIPO_MAP.get(tipo_key)
                    if campo and not p_dict.get(campo):
                        p_dict[campo] = a.get("nome") or a.get("caminho") or ""

        # Exact keys for IPASGO extra parameters
        if request.id_convenio == 6:
            from datetime import date as _date
            p_dict["texto_Justificativa"] = p_dict.get("texto_Justificativa") or p_dict.get("observacao") or ""
            if not p_dict.get("dataSolicitacao"):
                p_dict["dataSolicitacao"] = _date.today().strftime("%d/%m/%Y")


        # 6. Fetch user credentials for the convenio and inject into params (makes job self-contained)
        target_conv_id = request.id_convenio
        if not target_conv_id and request.carteirinha_ids and len(request.carteirinha_ids) > 0:
            cart = db.query(Carteirinha).filter(Carteirinha.id == request.carteirinha_ids[0]).first()
            if cart:
                target_conv_id = cart.id_convenio
        
        if target_conv_id:
            uconv = db.query(UserConvenio).filter(
                UserConvenio.user_id == current_user.id,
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

        # 7. Set strict_session_affinity (default True for Bradesco OP1 to avoid login conflicts)
        is_bradesco_op1 = False
        if target_conv_id == 1:
            # Rotina 1 (consulta/faturamento) ou rotinas de consulta
            if request.rotina in ['1', 'op1_consulta', 'op1_fature', 'op0_login', 'op1_consultar_guias', 'op1_consultar_guias_fature']:
                is_bradesco_op1 = True

        # AMIL: a sessão Akamai deve permanecer no mesmo slot/servidor Chrome (OP0/OP1/OP2/OP5/OP6)
        is_amil_sessao = target_conv_id == 9 and request.rotina in [
            '0', 'op0_login', '1', 'op1_consulta', 'op1_consulta_guias',
            '2', 'op2_elegibilidade', 'elegibilidade',
            '5', 'op5', 'op5_faturamento', 'op5_importar_faturamento',
            '6', 'op6', 'op6_enviar_digitacao', 'op6_envio_faturamento',
        ]

        p_dict["strict_session_affinity"] = p_dict.get("strict_session_affinity", is_bradesco_op1 or is_amil_sessao)
        
        request.params = json.dumps(p_dict)
    except Exception as e:
        print(f"Error parsing/augmenting job params: {e}")
    
    # Validação para OP11 do IPASGO (requer ao menos 1 parâmetro: datas, guia ou carteirinha)
    if request.rotina in ['11', 'op11_import_guias_api']:
        has_params = False
        if request.carteirinha_ids and len(request.carteirinha_ids) > 0:
            has_params = True
        if request.params:
            try:
                p_dict = json.loads(request.params)
                if (
                    p_dict.get("data_ini") or 
                    p_dict.get("data_fim") or 
                    p_dict.get("start_date") or 
                    p_dict.get("end_date") or 
                    p_dict.get("guia") or 
                    p_dict.get("numero_guia") or 
                    p_dict.get("carteira") or 
                    p_dict.get("codigoBeneficiario")
                ):
                    has_params = True
            except Exception:
                pass
        if not has_params:
            raise HTTPException(
                status_code=400,
                detail="Para criar o job da OP11, informe ao menos um parâmetro: intervalo de datas, guia ou carteirinha."
            )

    # Validação para OP15 do IPASGO (envio de justificativa/observação ao regulador)
    if request.rotina in ['15', 'op15_enviar_justificativa']:
        try:
            p_dict = json.loads(request.params) if request.params else {}
        except Exception:
            p_dict = {}
        if not p_dict.get("guia") or not (p_dict.get("observacao") or "").strip():
            raise HTTPException(
                status_code=400,
                detail="Para criar o job da OP15, informe 'guia' e 'observacao' (texto da justificativa)."
            )

    # Validação para OP22 do IPASGO (gerenciamento de anexos da guia no regulador)
    if request.rotina in ['22', 'op22_gerenciar_anexo_guia']:
        try:
            p_dict = json.loads(request.params) if request.params else {}
        except Exception:
            p_dict = {}
        acao_op22 = str(p_dict.get("acao") or "").strip().lower()
        if not p_dict.get("guia") or acao_op22 not in ('excluir', 'anexar', 'trocar'):
            raise HTTPException(
                status_code=400,
                detail="Para criar o job da OP22, informe 'guia' e 'acao' ('excluir', 'anexar' ou 'trocar')."
            )
        if acao_op22 in ('excluir', 'trocar') and not (p_dict.get("arquivo_antigo") or p_dict.get("nome_arquivo")):
            raise HTTPException(
                status_code=400,
                detail="Para excluir ou trocar anexo na OP22, informe o nome do arquivo a remover."
            )
        if acao_op22 in ('anexar', 'trocar'):
            if not (p_dict.get("caminho_arquivo") or p_dict.get("url_arquivo")):
                raise HTTPException(
                    status_code=400,
                    detail="Para anexar ou trocar na OP22, informe 'caminho_arquivo' (arquivo ou URL)."
                )
            if not p_dict.get("cod_tipo_anexo"):
                raise HTTPException(
                    status_code=400,
                    detail="Para anexar ou trocar na OP22, informe 'cod_tipo_anexo' (1, 33 ou 72)."
                )

    # Validação para OP23 do IPASGO (dados da nota fiscal/fatura — leitura)
    if request.rotina in ['23', 'op23_dados_nota_fatura']:
        try:
            p_dict = json.loads(request.params) if request.params else {}
        except Exception:
            p_dict = {}
        if not str(p_dict.get("fatura") or p_dict.get("chave") or "").strip():
            raise HTTPException(
                status_code=400,
                detail="Para criar o job da OP23, informe 'fatura' (chave da fatura no WebPlan, ex. '1915273')."
            )

    # Validação para OP24 do IPASGO (cancelar guia/solicitação) — DESTRUTIVA:
    # exige 'guia' e 'confirmar': true; sem confirmar o hub recusa o job
    # (o worker também simula sem confirmar, mas o job nem deve entrar na fila).
    if request.rotina in ['24', 'op24_cancelar_guia']:
        try:
            p_dict = json.loads(request.params) if request.params else {}
        except Exception:
            p_dict = {}
        if not str(p_dict.get("guia") or p_dict.get("numero_guia") or "").strip():
            raise HTTPException(
                status_code=400,
                detail="Para criar o job da OP24, informe 'guia' (número da guia operadora)."
            )
        if p_dict.get("confirmar") is not True:
            raise HTTPException(
                status_code=400,
                detail="OP24 é destrutiva: recrie o job com 'confirmar': true para cancelar a guia no portal."
            )

    # Validação para OP10 do IPASGO (importar recurso de glosa por protocolo)
    if request.rotina in ['10', 'op10_recurso_glosa']:
        try:
            p_dict = json.loads(request.params) if request.params else {}
        except Exception:
            p_dict = {}
        if not str(p_dict.get("protocolo") or "").strip():
            raise HTTPException(
                status_code=400,
                detail="Para criar o job da OP10, informe 'protocolo' (capa/protocolo do lote no portal)."
            )
        if not p_dict.get("id_lote_interno"):
            raise HTTPException(
                status_code=400,
                detail="Para criar o job da OP10, informe 'id_lote_interno' (lote em Lotes - Convênios)."
            )

    # Validação para OP16 do IPASGO (envio de justificativas de recurso de glosa)
    if request.rotina in ['16', 'op16_enviar_recurso_glosa']:
        try:
            p_dict = json.loads(request.params) if request.params else {}
        except Exception:
            p_dict = {}
        if not str(p_dict.get("protocolo") or "").strip():
            raise HTTPException(
                status_code=400,
                detail="Para criar o job da OP16, informe 'protocolo' (capa do lote no portal)."
            )
        servicos = p_dict.get("servicos")
        if not isinstance(servicos, list) or not servicos:
            raise HTTPException(
                status_code=400,
                detail="Para criar o job da OP16, informe 'servicos' (itens com justificativa vinculada)."
            )

    # Validação para OP17 do IPASGO (importar faturáveis do ConferenciaFaturamento)
    if request.rotina in ['17', 'op17_importar_conferencia']:
        try:
            p_dict = json.loads(request.params) if request.params else {}
        except Exception:
            p_dict = {}
        if not str(p_dict.get("protocolo") or "").strip():
            raise HTTPException(
                status_code=400,
                detail="Para criar o job da OP17, informe 'protocolo' (capa do lote no novo portal de Conferência)."
            )
        # id_lote_interno é opcional: sem ele, o consumer cria o lote local
        # automaticamente a partir do protocolo/número trazidos do portal.

    # Validação para OP18 do IPASGO (confirmar item/data no ConferenciaFaturamento)
    if request.rotina in ['18', 'op18_conferir_faturamento']:
        try:
            p_dict = json.loads(request.params) if request.params else {}
        except Exception:
            p_dict = {}
        if not str(p_dict.get("protocolo") or "").strip():
            raise HTTPException(
                status_code=400,
                detail="Para criar o job da OP18, informe 'protocolo' (capa do lote no portal)."
            )
        itens = p_dict.get("itens")
        unitario = p_dict.get("idServico") and p_dict.get("status")
        if not unitario and not (isinstance(itens, list) and itens):
            raise HTTPException(
                status_code=400,
                detail="Para criar o job da OP18, informe 'idServico'+'status' (unitário) ou 'itens' (lote)."
            )

    # Validação para OP19 do IPASGO (anexar arquivo PDF à guia)
    if request.rotina in ['19', 'op19_anexar_arquivo_guia']:
        try:
            p_dict = json.loads(request.params) if request.params else {}
        except Exception:
            p_dict = {}
        if not str(p_dict.get("protocolo") or "").strip():
            raise HTTPException(
                status_code=400,
                detail="Para criar o job da OP19, informe 'protocolo' (capa do lote no portal)."
            )
        if not str(p_dict.get("numeroGuiaOperadora") or "").strip():
            raise HTTPException(
                status_code=400,
                detail="Para criar o job da OP19, informe 'numeroGuiaOperadora' (guia do anexo)."
            )
        if not str(p_dict.get("caminho_arquivo") or "").strip():
            raise HTTPException(
                status_code=400,
                detail="Para criar o job da OP19, informe 'caminho_arquivo' (PDF local nomeado com a senha da guia)."
            )

    # Validação para OP21 do IPASGO (anexar arquivo ao recurso de glosa)
    if request.rotina in ['21', 'op21_anexar_recurso_glosa']:
        try:
            p_dict = json.loads(request.params) if request.params else {}
        except Exception:
            p_dict = {}
        if not str(p_dict.get("protocolo") or "").strip():
            raise HTTPException(
                status_code=400,
                detail="Para criar o job da OP21, informe 'protocolo' (número do protocolo / capa do recurso de glosa)."
            )
        if not str(p_dict.get("caminho_arquivo") or "").strip():
            raise HTTPException(
                status_code=400,
                detail="Para criar o job da OP21, informe 'caminho_arquivo' (caminho local do PDF a ser anexado)."
            )

    # Validação para OP1 do AMIL (requer ao menos um filtro: datas, senha ou carteirinha)
    if target_convenio_id == 9 and request.rotina in ['1', 'op1_consulta', 'op1_consulta_guias']:
        has_filtro = False
        if request.params:
            try:
                p_dict = json.loads(request.params)
                if (
                    p_dict.get("data_ini") or
                    p_dict.get("data_fim") or
                    p_dict.get("senha") or
                    p_dict.get("carteirinha")
                ):
                    has_filtro = True
            except Exception:
                pass
        if not has_filtro:
            raise HTTPException(
                status_code=400,
                detail="Informe intervalo de datas, senha de autorização ou carteirinha."
            )

    # Validação para OP2 do AMIL (Elegibilidade: requer carteirinha_ids, type='all'/'temp' ou params.carteirinha)
    if target_convenio_id == 9 and request.rotina in ['2', 'op2_elegibilidade', 'elegibilidade']:
        has_cart = bool(request.carteirinha_ids) or request.type in ('all', 'temp')
        if not has_cart and request.params:
            try:
                p_dict = json.loads(request.params)
                if (
                    str(p_dict.get("carteirinha") or "").strip() or
                    str(p_dict.get("Carteira") or "").strip() or
                    str(p_dict.get("numeroAssociado") or "").strip()
                ):
                    has_cart = True
            except Exception:
                pass
        if not has_cart:
            raise HTTPException(
                status_code=400,
                detail="Para a OP2 (Elegibilidade AMIL), selecione ao menos uma carteirinha ou informe 'carteirinha' nos parâmetros."
            )

    # Validação para OP5 do AMIL (Importar Faturamento: requer data_ini e data_fim)
    if target_convenio_id == 9 and request.rotina in ['5', 'op5', 'op5_faturamento', 'op5_importar_faturamento']:
        try:
            p_dict = json.loads(request.params) if request.params else {}
        except Exception:
            p_dict = {}
        d_ini = p_dict.get("data_ini") or p_dict.get("dataDe") or p_dict.get("data_inicio")
        d_fim = p_dict.get("data_fim") or p_dict.get("dataAte")
        if not d_ini or not d_fim:
            raise HTTPException(
                status_code=400,
                detail="Para a OP5 (Importar Faturamento AMIL), informe data_ini e data_fim."
            )

    if request.rotina and "fature" in request.rotina:
        request.rotina = request.rotina.replace("_fature", "").replace("fature_", "")
        try:
            p_dict = json.loads(request.params) if request.params else {}
        except Exception:
            p_dict = {}
        p_dict["contexto"] = "fature"
        request.params = json.dumps(p_dict)

    created_count = 0
    from services import job_service
    
    from dependencies import get_allowed_convenio_ids
    allowed_ids = get_allowed_convenio_ids(current_user)
    
    if request.id_convenio:
        if allowed_ids and request.id_convenio not in allowed_ids:
            raise HTTPException(status_code=403, detail="Sem permissão para este convênio.")
        target_convenio = request.id_convenio
    else:
        target_convenio = allowed_ids[0] if allowed_ids else None

    # ── Strategy de solicitação: a rotina canônica 'solicitar_autorizacao' é
    # direcionada ao integrador do convênio via convenios.id_integrador (espaço
    # W). Ex.: CAESAN (convênio 16 → integrador 102) → op1_autorizacao.
    # Convênios sem strategy de solicitação seguem o fluxo legado abaixo. ──
    if request.rotina == 'solicitar_autorizacao':
        from services.solicitacao_strategy import resolver_strategy_do_convenio
        strategy = resolver_strategy_do_convenio(db, target_convenio)
        if strategy is None:
            raise HTTPException(
                status_code=400,
                detail="Convênio sem integrador de solicitação configurado para a rotina 'solicitar_autorizacao'."
            )
        if request.type != 'single' or not request.carteirinha_ids:
            raise HTTPException(
                status_code=400,
                detail="solicitar_autorizacao exige type='single' com uma carteirinha selecionada."
            )

        # Posse da carteirinha (mesma guarda do fluxo legado)
        if not current_user.is_admin:
            owned = db.query(Carteirinha).filter(
                Carteirinha.id.in_(request.carteirinha_ids),
                Carteirinha.user_id == current_user.id
            ).count()
            if owned != len(request.carteirinha_ids):
                raise HTTPException(status_code=403, detail="Uma ou mais carteirinhas não pertencem ao seu usuário.")

        strategy.criar_job_solicitacao(
            current_user.id,
            json.loads(request.params) if request.params else {},
            carteirinha_id=request.carteirinha_ids[0],
        )
        return {"message": "Created/Queued jobs", "count": 1}

    # ── OP20 IPASGO (Validar e Extrair CodigoBeneficiario): cria jobs em chunks
    # estritamente isolados ao user_id do solicitante (get_effective_user_id). ──
    if target_convenio == 6 and str(request.rotina or "").lower() in [
        "20", "op20", "op20_validar_codigo_beneficiario"
    ]:
        from services.carteirinha_codigo_service import criar_jobs_validacao_codigo_beneficiario
        target_uid = get_effective_user_id(current_user)
        try:
            p_op20 = json.loads(request.params) if request.params else {}
        except Exception:
            p_op20 = {}
        if not isinstance(p_op20, dict):
            p_op20 = {}

        c_ids = None
        if request.type in ("single", "multiple") and request.carteirinha_ids:
            c_ids = request.carteirinha_ids

        try:
            res_op20 = criar_jobs_validacao_codigo_beneficiario(
                db=db,
                user_id=target_uid,
                carteirinha_ids=c_ids,
                modo=p_op20.get("modo", "validar_e_atualizar"),
                apenas_sem_codigo=bool(p_op20.get("apenas_sem_codigo", False)),
                confirmar_pesquisar=bool(p_op20.get("confirmar_pesquisar", False)),
            )
        except ValueError as ve:
            raise HTTPException(status_code=400, detail=str(ve))

        if res_op20["total_carteirinhas"] == 0:
            raise HTTPException(
                status_code=400,
                detail="Nenhuma carteirinha do IPASGO encontrada para o seu usuário com os filtros selecionados."
            )
        return {
            "message": f"{res_op20['jobs_created']} job(s) criados para validar {res_op20['total_carteirinhas']} carteirinha(s).",
            "count": res_op20["jobs_created"],
            "total_carteirinhas": res_op20["total_carteirinhas"],
            "job_ids": res_op20["job_ids"],
        }

    if request.type == 'all':
        created_count = job_service.create_all_jobs(db, id_convenio=target_convenio, rotina=request.rotina, params=request.params, user_id=current_user.id)
            
    elif request.type in ['single', 'multiple']:
        is_standalone = (target_convenio == 6 and request.rotina in [
            '3', 'op3_import_guias',
            '11', 'op11_import_guias_api',
            '12', 'op12_impressao_api',
            '13', 'op13_criar_lote',
            '14', 'op14_cancelar_lote',
            '15', 'op15_enviar_justificativa',
            '10', 'op10_recurso_glosa',
            '16', 'op16_enviar_recurso_glosa',
            '17', 'op17_importar_conferencia',
            '18', 'op18_conferir_faturamento',
            '19', 'op19_anexar_arquivo_guia',
            '21', 'op21_anexar_recurso_glosa',
            '22', 'op22_gerenciar_anexo_guia',
            '23', 'op23_dados_nota_fatura',
            '24', 'op24_cancelar_guia',
            # OP6/OP7 (rotinas '6'/'7') INATIVAS: endpoints LoadDetalhes e
            # ModificarDetalhe substituídos pelo módulo ConferenciaFaturamento (OPs 17/18).
        ]) or (target_convenio == 100 and request.rotina in [
            '1', 'op1', 'op1_importPacientes', 'op5_ImportCorpoClinico',
            'op6_baixarFaturados', 'op4_atualizarDataPTS',
            '7', 'op7', 'op7_consultaDocs', 'OP_consultaDocs',
            '8', 'op8', 'op8_importRelatoriosMedicos'
        ]) or (target_convenio == 101 and request.rotina in [
            'op1_importar_agendamentos', 'op6_atualizar_rc'
        ]) or (target_convenio == 3 and request.rotina in [
            '4', 'op4_finalizados', 'finalizados', 'exames_finalizados',
        ]) or (target_convenio == 16 and request.rotina in [
            '2', 'op2_consultar_guia',
        ]) or (target_convenio == 1 and request.rotina in [
            # Login Bradesco: operação de sessão — não exige carteirinha
            # ('0_fature' chega aqui já normalizado para '0' + contexto fature)
            '0', 'op0_login', '0_fature', 'op0_login_fature',
        ]) or (target_convenio == 9 and request.rotina in [
            # AMIL: OP0/OP1/OP5/OP6 são operações standalone de sessão/consulta/faturamento — não exigem carteirinha;
            # OP2 (Elegibilidade) também aceita chamada avulsa quando params.carteirinha é informado sem carteirinha_ids
            '0', 'op0_login', '1', 'op1_consulta', 'op1_consulta_guias',
            '2', 'op2_elegibilidade', 'elegibilidade',
            '5', 'op5', 'op5_faturamento', 'op5_importar_faturamento',
            '6', 'op6', 'op6_enviar_digitacao', 'op6_envio_faturamento',
        ])

        if not request.carteirinha_ids:
            if is_standalone and request.type in ('single', 'multiple'):
                # Forward standalone job to backend_worker
                p_dict = json.loads(request.params) if request.params else {}
                p_dict["webhook_url"] = os.getenv("MY_WEBHOOK_URL", "http://localhost:8000/api/jobs/webhook")

                # Enrich with user credentials if convenio is set
                if target_convenio and current_user.id:
                    uconv = db.query(UserConvenio).filter(
                        UserConvenio.user_id == current_user.id,
                        UserConvenio.id_convenio == target_convenio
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
                        p_dict["prestador"] = final_prestador

                        p_dict["login_fat"] = p_dict.get("login_fat") or uconv.login_fat
                        p_dict["senha_fat_criptografada"] = p_dict.get("senha_fat_criptografada") or uconv.senha_fat_criptografada

                # Enriquecer com config do convenio (prazo PEI, multiprestador, procedimentos)
                from services.job_service import _enrich_params_with_convenio_config
                p_dict = _enrich_params_with_convenio_config(db, target_convenio, p_dict)

                job_payload = {
                    "carteirinha_id": None,
                    "id_convenio": target_convenio,
                    "user_id": current_user.id,
                    "rotina": request.rotina,
                    "priority": 0,
                    "params": p_dict,
                    "max_attempts": 3
                }

                from services.job_service import _send_jobs_to_worker
                _send_jobs_to_worker([job_payload])
                created_count = 1
            else:
                raise HTTPException(status_code=400, detail="carteirinha_ids required for single/multiple")
        else:
            # Se não for admin, verificar posse das carteirinhas
            if not current_user.is_admin:
                count_carteirinhas = db.query(Carteirinha).filter(
                    Carteirinha.id.in_(request.carteirinha_ids),
                    Carteirinha.user_id == current_user.id
                ).count()
                if count_carteirinhas != len(request.carteirinha_ids):
                    raise HTTPException(status_code=403, detail="Uma ou mais carteirinhas não pertencem ao seu usuário.")

            # Special validation for IPASGO printing jobs (routine 5 or 12)
            if target_convenio == 6 and request.rotina in ['5', 'op5_impress_guia', '12', 'op12_impressao_api']:
                import json
                try:
                    p = json.loads(request.params or '{}')
                    guia_num = p.get("numero_guia")
                    if guia_num:
                        # Check if this guide belongs to the user and is authorized
                        query_guia = db.query(BaseGuia).filter(
                            BaseGuia.guia == guia_num,
                            BaseGuia.status_guia.ilike('%autorizad%')
                        )
                        if not current_user.is_admin:
                            query_guia = query_guia.filter(BaseGuia.user_id == current_user.id)
                        
                        if request.carteirinha_ids:
                            query_guia = query_guia.filter(BaseGuia.carteirinha_id.in_(request.carteirinha_ids))
                            
                        valid_guia = query_guia.first()
                        if not valid_guia:
                            raise HTTPException(status_code=400, detail="Apenas guias autorizadas podem ser enviadas para impressão.")
                except json.JSONDecodeError:
                    pass
            
            created_count = job_service.create_jobs_bulk(db, request.carteirinha_ids, id_convenio=target_convenio, rotina=request.rotina, params=request.params, user_id=current_user.id)
    
    elif request.type == 'temp':
        if not request.temp_patient:
             raise HTTPException(status_code=400, detail="temp_patient data required for temp job")
             
        created_count = job_service.create_temp_job(db, request.temp_patient.carteirinha, request.temp_patient.paciente, id_convenio=target_convenio, rotina=request.rotina, params=request.params, user_id=current_user.id)
                
    else:
        raise HTTPException(status_code=400, detail="Invalid job type")

    db.commit()
    
    # Se a rotina for op1_autorizar_facplan, vamos criar registros na tabela solicitacoes
    if request.rotina == 'op1_autorizar_facplan' and request.params:
        try:
            import json
            p_dict = json.loads(request.params)
            
            # Buscar os jobs correspondentes criados recentemente
            recent_jobs = db.query(Job).filter(
                Job.user_id == current_user.id,
                Job.rotina == 'op1_autorizar_facplan',
                Job.status == 'pending'
            ).order_by(Job.id.desc()).limit(created_count).all()
            
            from models import Solicitacao
            for job_row_obj in recent_jobs:
                existing_sol = db.query(Solicitacao).filter(Solicitacao.job_id == job_row_obj.id).first()
                if existing_sol:
                    continue
                    
                sol = Solicitacao(
                    user_id=current_user.id,
                    carteirinha_id=job_row_obj.carteirinha_id,
                    id_convenio=job_row_obj.id_convenio,
                    guia=f"Solicitação #{job_row_obj.id}",
                    codigo_terapia=p_dict.get("codigoProcedimento_aut") or p_dict.get("codigo_procedimento") or "",
                    nome_terapia=p_dict.get("nome_terapia") or "Aguardando autorização...",
                    qtde_solicitada=int(p_dict.get("qtde") or p_dict.get("qtde_solicitada") or 1),
                    sessoes_autorizadas=0,
                    status_solicitacao="Pendente",
                    id_profissional=p_dict.get("id_profissional"),
                    id_medico=p_dict.get("id_medico"),
                    observacao=p_dict.get("texto_Justificativa") or p_dict.get("observacao"),
                    paciente_CID=p_dict.get("paciente_CID"),
                    anexo_RM=p_dict.get("anexo_RM"),
                    anexo_AI=p_dict.get("anexo_AI"),
                    anexo_RC=p_dict.get("anexo_RC"),
                    job_id=job_row_obj.id
                )
                db.add(sol)
            db.commit()
        except Exception as e_sol:
            print(f"Error creating Solicitacao records: {e_sol}")

    try:
        from cache import cache
        cache.invalidate_tenant(current_user.id)
    except Exception as e:
        print(f"Error invalidating cache in create_jobs: {e}")

    # Import manual substitui job de re-checagem pendente do mesmo tenant:
    # a corrida reconcile × clique criava dois jobs quase simultâneos da mesma
    # rotina (incidente 2026-12-01 13:03, jobs #29240 automático × #29241 manual).
    superseded_reconcile = 0
    try:
        from services.solicitacao_reconcile_service import supersede_pending_reconcile_jobs
        superseded_reconcile = supersede_pending_reconcile_jobs(
            db, current_user.id, target_convenio, request.rotina
        )
        if superseded_reconcile:
            try:
                from cache import cache
                cache.invalidate_tenant(current_user.id)
            except Exception:
                pass
    except Exception as e_supersede:
        print(f"Error superseding reconcile job in create_jobs: {e_supersede}")

    return {"message": f"Created/Queued jobs", "count": created_count,
            "superseded_reconcile": superseded_reconcile}

def _import_fature_batch_sync(
    content: bytes,
    id_convenio: int,
    dataInicio: Optional[str],
    dataFim: Optional[str],
    regAns: Optional[str],
    login: Optional[str],
    password: Optional[str],
    cod_prestador: Optional[str],
    db: Session,
    current_user
):
    """Corpo síncrono do upload Fature (pandas + POST na ponte com timeout longo)."""
    from dependencies import get_allowed_convenio_ids
    import json

    allowed_ids = get_allowed_convenio_ids(current_user)
    if allowed_ids and id_convenio not in allowed_ids:
        raise HTTPException(status_code=403, detail="Sem permissão para este convênio.")
    try:
        df = pd.read_excel(BytesIO(content))
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Erro ao ler arquivo Excel: {str(e)}")

    created_count = 0
    
    # Identificar colunas possíveis independentemente do case
    col_guia = next((c for c in df.columns if str(c).strip().lower() in ['guia', 'guias']), None)
    col_pac = next((c for c in df.columns if str(c).strip().lower() in ['paciente', 'nome']), None)
    col_dataini = next((c for c in df.columns if str(c).strip().lower() in ['datainicio', 'data_inicio', 'data inicio', 'dt_inicial', 'dt_inicio']), None)
    col_datafim = next((c for c in df.columns if str(c).strip().lower() in ['datafim', 'data_fim', 'data fim', 'dt_final', 'dt_fim']), None)
    col_regans = next((c for c in df.columns if str(c).strip().lower() in ['regans', 'reg_ans', 'ans', 'registroans', 'registro ans']), None)
    
    if not col_guia:
        raise HTTPException(status_code=400, detail="Coluna 'Guia' (ou 'Guias') não encontrada na planilha.")

    def format_excel_date(val):
        if pd.isna(val) or val is None:
            return None
        if isinstance(val, (datetime, date)):
            return val.strftime("%Y-%m-%d")
        try:
            dt = pd.to_datetime(val)
            if not pd.isna(dt):
                return dt.strftime("%Y-%m-%d")
        except Exception:
            pass
        val_str = str(val).strip()
        if " " in val_str:
            val_str = val_str.split(" ")[0]
        return val_str

    def format_reg_ans(val):
        if pd.isna(val) or val is None:
            return None
        val_str = str(val).strip()
        if val_str.endswith(".0"):
            val_str = val_str[:-2]
        return val_str

    encrypted_password = None
    if password:
        from security_utils import encrypt_password
        try:
            encrypted_password = encrypt_password(password)
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"Erro ao criptografar senha: {str(e)}")
            
    if not cod_prestador and login:
        uconv = db.query(UserConvenio).filter(
            UserConvenio.id_convenio == id_convenio,
            UserConvenio.login == login
        ).first()
        if uconv:
            cod_prestador = uconv.cod_prestador
        if not cod_prestador:
            uconv = db.query(UserConvenio).filter(UserConvenio.id_convenio == id_convenio).first()
            if uconv:
                cod_prestador = uconv.cod_prestador

    jobs_payload = []
    for index, row in df.iterrows():
        guia_val = str(row[col_guia]).strip()
        if pd.isna(row[col_guia]) or guia_val == 'nan' or not guia_val:
            continue
            
        paciente_val = str(row[col_pac]).strip() if col_pac else ""
        if pd.isna(row[col_pac]) or paciente_val == 'nan': paciente_val = ""

        # Obter valores das colunas do Excel como fallback
        row_dataini_val = format_excel_date(row[col_dataini]) if col_dataini is not None else None
        row_datafim_val = format_excel_date(row[col_datafim]) if col_datafim is not None else None
        row_regans_val = format_reg_ans(row[col_regans]) if col_regans is not None else None

        final_dataini = dataInicio or row_dataini_val
        final_datafim = dataFim or row_datafim_val
        final_regans = regAns or row_regans_val

        params = {
            "guia": guia_val,
            "paciente": paciente_val,
            "contexto": "fature",
            "webhook_url": os.getenv("MY_WEBHOOK_URL", "http://localhost:8000/api/jobs/webhook")
        }
        if final_dataini: params["dataInicio"] = final_dataini
        if final_datafim: params["dataFim"] = final_datafim
        if final_regans: params["regAns"] = final_regans
        
        if login:
            params["login"] = login
        if encrypted_password:
            params["senha_criptografada"] = encrypted_password
        if cod_prestador:
            params["cod_prestador"] = cod_prestador
            params["prestador_id"] = cod_prestador
        
        job_data = {
            "carteirinha_id": None,
            "id_convenio": id_convenio,
            "user_id": current_user.id,
            "rotina": '1',
            "priority": 0,
            "params": params,
            "max_attempts": 3
        }
        jobs_payload.append(job_data)
        
    if jobs_payload:
        from services.job_service import _send_jobs_to_worker
        _send_jobs_to_worker(jobs_payload)
        created_count = len(jobs_payload)
        
    db.commit()
    try:
        from cache import cache
        cache.invalidate_tenant(current_user.id)
    except Exception as e:
        print(f"Error invalidating cache in import_fature_batch: {e}")
    return {"message": "Lote importado com sucesso", "count": created_count}


@router.post("/import/fature-batch")
async def import_fature_batch(
    file: UploadFile = File(...),
    id_convenio: int = Form(...),
    dataInicio: str = Form(None),
    dataFim: str = Form(None),
    regAns: str = Form(None),
    login: str = Form(None),
    password: str = Form(None),
    cod_prestador: str = Form(None),
    db: Session = Depends(get_db),
    current_user = Depends(get_current_user)
):
    content = await file.read()
    # Corpo bloqueante (pandas + requests p/ backend_worker, timeout de até
    # 300s): direto no event loop congelava o backend inteiro durante o lote
    # (polling de jobs, MFA e heartbeats pendurados). Roda na threadpool.
    from starlette.concurrency import run_in_threadpool
    return await run_in_threadpool(
        _import_fature_batch_sync,
        content, id_convenio, dataInicio, dataFim, regAns, login, password, cod_prestador,
        db, current_user
    )


def _import_caesan_sync(content: bytes, filename: str, db: Session, current_user):
    """
    Corpo síncrono da importação CAESAN (pandas + consultas + POST na ponte).

    Importa a planilha CAESAN (aba 'modelo_csv' do xlsx ou CSV equivalente) e cria
    um job OP1 (op1_autorizacao) por linha — pelo mesmo caminho da solicitação
    individual (SolicitacaoStrategy do integrador 102), com credenciais do tenant.

    Colunas do modelo (case-insensitive):
      ID Paciente | Nome do Paciente | CID | data_atendimento | Técnica |
      PROFISSIONAL | Espc_Autorização | BASE_RC.ABREV | codigo | Total |
      dia_semana | caminho | JUSTIFICATIVA

    Técnica 'Terapias Convencionais' → tabela 22; 'Terapias Especiais' → tabela 00.
    """
    import io
    import json  # noqa: F401  (paridade com as demais rotas de import)
    from datetime import datetime, date

    from dependencies import get_allowed_convenio_ids
    from services.solicitacao_strategy import resolver_strategy_do_convenio
    from services.job_service import _send_jobs_to_worker_with_ids

    ID_CONVENIO_CAESAN = 16

    allowed_ids = get_allowed_convenio_ids(current_user)
    if allowed_ids and ID_CONVENIO_CAESAN not in allowed_ids:
        raise HTTPException(status_code=403, detail="Sem permissão para este convênio.")

    strategy = resolver_strategy_do_convenio(db, ID_CONVENIO_CAESAN)
    if strategy is None:
        raise HTTPException(status_code=400, detail="Integrador CAESAN não configurado/ativo.")

    try:
        if filename.endswith(('.xlsx', '.xls')):
            xls = pd.ExcelFile(BytesIO(content))
            sheet = 'modelo_csv' if 'modelo_csv' in xls.sheet_names else xls.sheet_names[0]
            df = xls.parse(sheet, dtype=str)
        else:
            try:
                raw = content.decode('utf-8-sig')
            except UnicodeDecodeError:
                raw = content.decode('latin1')
            df = pd.read_csv(io.StringIO(raw), sep=None, engine='python', dtype=str)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Erro ao ler arquivo (xlsx/csv): {str(e)}")

    def find_col(*names):
        for c in df.columns:
            if str(c).strip().lower() in names:
                return c
        return None

    col_idpac = find_col('id paciente', 'idpaciente', 'id_paciente')
    col_carteira = find_col('carteira', 'carteirinha')
    col_nome = find_col('nome do paciente', 'paciente', 'nome')
    col_cid = find_col('cid')
    col_data = find_col('data_atendimento', 'data atendimento')
    col_tec = find_col('técnica', 'tecnica')
    col_prof = find_col('profissional')
    col_espec = find_col('espc_autorização', 'espc_autorizacao', 'especialidade')
    col_abrev = find_col('base_rc.abrev', 'abrev')
    col_cod = find_col('codigo', 'código')
    col_qtde = find_col('total', 'quantidade', 'qtde')
    col_caminho = find_col('caminho')
    col_just = find_col('justificativa')

    if not col_cod:
        raise HTTPException(status_code=400, detail="Coluna 'codigo' não encontrada na planilha.")
    if not (col_idpac or col_carteira):
        raise HTTPException(status_code=400, detail="Coluna 'ID Paciente' (ou 'Carteira') não encontrada na planilha.")

    def cell(row, col):
        if col is None:
            return ""
        val = row.get(col)
        if val is None or (isinstance(val, float) and pd.isna(val)):
            return ""
        s = str(val).strip()
        return "" if s.lower() in ("nan", "none", "nat", "#n/a") else s

    def fmt_data(val):
        try:
            if isinstance(val, (datetime, date)):
                return val.strftime("%d/%m/%Y")
            if val:
                return pd.to_datetime(val).strftime("%d/%m/%Y")
        except Exception:
            pass
        return str(val or "")

    # Cache das carteirinhas do tenant no convênio CAESAN
    carts = db.query(Carteirinha).filter(
        Carteirinha.user_id == current_user.id,
        Carteirinha.id_convenio == ID_CONVENIO_CAESAN
    ).all()
    by_idpac = {str(c.id_paciente).strip(): c for c in carts if c.id_paciente}
    by_cart = {str(c.carteirinha).strip(): c for c in carts if c.carteirinha}

    # Auto-resolução de profissional por área: a planilha-modelo frequentemente vem
    # com PROFISSIONAL vazio — resolve via corpo clínico do tenant × áreas de
    # atuação (match por nome da especialidade ou abreviação BASE_RC.ABREV).
    import unicodedata

    def _norm(txt):
        txt = unicodedata.normalize('NFD', str(txt or '').upper().strip())
        return "".join(c for c in txt if unicodedata.category(c) != 'Mn').strip()

    from models import AreaAtuacao, CorpoClinico, CorpoClinicoArea
    profs_cache = None

    def _resolver_profissional_por_area(especialidade, abrev):
        nonlocal profs_cache
        if profs_cache is None:
            rows = (
                db.query(CorpoClinico, AreaAtuacao)
                .outerjoin(CorpoClinicoArea, CorpoClinicoArea.corpo_clinico_id == CorpoClinico.id)
                .outerjoin(AreaAtuacao, AreaAtuacao.id_area == CorpoClinicoArea.id_area)
                .filter(
                    CorpoClinico.user_id == current_user.id,
                    CorpoClinico.tipo_profissional == 'profissional',
                    CorpoClinico.status == 'ativo',
                )
                .all()
            )
            profs_cache = rows
        esp_n = _norm(especialidade)
        abrev_n = _norm(abrev)
        nomes = {
            p.nome for p, a in profs_cache
            if (esp_n and _norm(a.nome) == esp_n) or (abrev_n and _norm(a.abrev) == abrev_n)
        }
        nomes |= {
            p.nome for p, a in profs_cache
            if esp_n and esp_n == _norm(p.area)
        }
        return sorted(nomes)

    jobs_payload = []
    errors = []
    for idx, row in df.iterrows():
        linha = idx + 2
        idpac = cell(row, col_idpac)
        carteira_str = cell(row, col_carteira)
        cart = by_idpac.get(idpac) if idpac else None
        if cart is None and carteira_str:
            cart = by_cart.get(carteira_str)
        if cart is None:
            errors.append(f"Linha {linha}: paciente não localizado no convênio CAESAN (id_paciente='{idpac}').")
            continue

        codigo = cell(row, col_cod)
        if not codigo:
            errors.append(f"Linha {linha}: coluna 'codigo' vazia.")
            continue

        profissional = cell(row, col_prof)
        especialidade = cell(row, col_espec)
        abrev = cell(row, col_abrev)
        if not profissional:
            candidatos = _resolver_profissional_por_area(especialidade, abrev)
            if len(candidatos) == 1:
                profissional = candidatos[0]
            elif len(candidatos) > 1:
                errors.append(f"Linha {linha}: PROFISSIONAL vazio e múltiplos profissionais na área '{especialidade or abrev}' ({', '.join(candidatos[:3])}...). Informe a coluna PROFISSIONAL.")
                continue
            else:
                errors.append(f"Linha {linha}: PROFISSIONAL vazio e nenhum profissional ativo do tenant na área '{especialidade or abrev}'.")
                continue

        params = {
            "carteira": str(cart.carteirinha),
            "id_paciente": idpac or (str(cart.id_paciente) if cart.id_paciente else None),
            "paciente": cell(row, col_nome) or cart.paciente or "",
            "cid": cell(row, col_cid) or cart.cid or "",
            "data_atendimento": fmt_data(cell(row, col_data)),
            "tecnica": cell(row, col_tec),
            "nome_profissional": profissional,
            "especialidade": especialidade,
            "codigo": codigo,
            "quantidade": cell(row, col_qtde) or "1",
            "caminho_doc": cell(row, col_caminho),
            "justificativa": cell(row, col_just),
        }

        try:
            jobs_payload.append(strategy.montar_job(current_user.id, params, carteirinha_id=cart.id))
        except HTTPException as ve:
            errors.append(f"Linha {linha}: {ve.detail}")
        except Exception as e:
            errors.append(f"Linha {linha}: {e}")

    if jobs_payload:
        created_ids = _send_jobs_to_worker_with_ids(jobs_payload, db=db)
        strategy._criar_solicitacoes_pendentes(
            current_user.id, jobs_payload[0], count=len(jobs_payload), job_ids=created_ids
        )

    try:
        from cache import cache
        cache.invalidate_tenant(current_user.id)
    except Exception as e:
        print(f"Error invalidating cache in import_caesan_autorizacoes: {e}")

    return {
        "message": "Importação CAESAN processada",
        "count": len(jobs_payload),
        "errors": errors[:30],
        "total_errors": len(errors),
    }


@router.post("/import/caesan-autorizacoes")
async def import_caesan_autorizacoes(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user = Depends(get_current_user)
):
    content = await file.read()
    filename = (file.filename or "").lower()
    # Mesma razão do fature-batch: corpo bloqueante roda na threadpool para
    # não congelar o event loop do backend durante a importação.
    from starlette.concurrency import run_in_threadpool
    return await run_in_threadpool(_import_caesan_sync, content, filename, db, current_user)


@router.get("/export/fature")
def export_fature_jobs(
    id_convenio: int,
    db: Session = Depends(get_db),
    current_user = Depends(get_current_user)
):
    from dependencies import get_allowed_convenio_ids
    import json
    
    allowed_ids = get_allowed_convenio_ids(current_user)
    if allowed_ids and id_convenio not in allowed_ids:
        raise HTTPException(status_code=403, detail="Sem permissão.")

    # result_data (JSONB com a resposta completa do worker) não é usado na
    # exportação: com defer evita transferir MBs desnecessários do banco remoto.
    query = db.query(Job).options(defer(Job.result_data)).filter(Job.id_convenio == id_convenio)
    if not current_user.is_admin:
        query = query.filter(Job.user_id == current_user.id)
    jobs = query.order_by(Job.created_at.desc()).all()

    # Batch dos logs "Worker JSON Response" em UMA query: a versão anterior
    # consultava log por job (N+1) e, com milhares de jobs no banco remoto
    # (~70ms de round-trip cada), a exportação passava dos minutos e estourava
    # o timeout do frontend sem gerar o Excel.
    success_job_ids = [j.id for j in jobs if j.status == 'success']
    wjr_logs_map = {}
    if success_job_ids:
        wjr_logs = db.query(Log).filter(
            Log.job_id.in_(success_job_ids),
            Log.level == "INFO",
            Log.message.like("Worker JSON Response:%")
        ).all()
        for log in sorted(wjr_logs, key=lambda x: x.created_at):
            wjr_logs_map[log.job_id] = log.message

    data = []
    for j in jobs:
        params_dict = {}
        if isinstance(j.params, dict):
            params_dict = j.params
        elif isinstance(j.params, str):
            try:
                params_dict = json.loads(j.params or '{}')
            except:
                pass

        guia = params_dict.get('guia') or params_dict.get('numero_guia') or ''
        paciente = params_dict.get('paciente', '')

        status_guia_api = ""
        if j.status == 'success':
            log_message = wjr_logs_map.get(j.id)

            if log_message:
                try:
                    msg = log_message.replace("Worker JSON Response:", "").strip()
                    resp_data = json.loads(msg)
                    results = resp_data.get("data", [])
                    if results and isinstance(results, list):
                        item = results[0]
                        desc = str(item.get("descricao") or "")
                        sg = str(item.get("status_guia") or "")
                        desc_lower = desc.lower()
                        sg_lower = sg.lower()

                        if any(x in desc_lower or x in sg_lower for x in ["não", "nao", "no"]):
                            status_guia_api = "Não Localizada"
                        elif desc:
                            status_guia_api = desc
                        elif sg:
                            status_guia_api = sg
                        else:
                            status_guia_api = "Sucesso"
                    else:
                        status_guia_api = "Sucesso"
                except Exception:
                    status_guia_api = "Sucesso"
            else:
                status_guia_api = "Sucesso"
        elif j.status == 'error':
            status_guia_api = "Erro"
        elif j.status == 'pending':
            status_guia_api = "Pendente"
        elif j.status == 'processing':
            status_guia_api = "Processando"
        else:
            status_guia_api = j.status
            
        loc_created = localize_datetime(j.created_at) if j.created_at else None
        data.append({
            "Job ID": j.id,
            "Data Criação": loc_created.strftime("%d/%m/%Y %H:%M:%S") if loc_created else "",
            "Guia": guia,
            "Paciente": paciente,
            "Rotina": j.rotina,
            "Status Job": status_guia_api,
            "Tentativas": j.attempts
        })
        
    df = pd.DataFrame(data)
    output = BytesIO()
    with pd.ExcelWriter(output, engine='openpyxl') as writer:
        df.to_excel(writer, index=False, sheet_name='Jobs Exportados')
    output.seek(0)
    
    headers = {
        'Content-Disposition': f'attachment; filename="jobs_fature_{id_convenio}.xlsx"',
        'Access-Control-Expose-Headers': 'Content-Disposition'
    }
    return StreamingResponse(output, headers=headers, media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')

@router.get("/")
def list_jobs(
    status: Optional[str] = None,
    created_at_start: Optional[date] = None,
    created_at_end: Optional[date] = None,
    id_convenio: Optional[int] = None,
    limit: int = 25, 
    skip: int = 0,
    db: Session = Depends(get_db),
    current_user = Depends(get_current_user),
    background_tasks: BackgroundTasks = None
):
    cache_params = {
        "status": status,
        "created_at_start": str(created_at_start) if created_at_start else None,
        "created_at_end": str(created_at_end) if created_at_end else None,
        "id_convenio": id_convenio,
        "limit": limit,
        "skip": skip
    }
    
    from cache import cache
    from services.worker_service import sync_and_abort_op19_jobs
    sync_and_abort_op19_jobs(db)
    cached_res = cache.get(current_user.id, "jobs", cache_params)
    if cached_res:
        return cached_res

    # Auto-sincronizar guias extraídas pelo worker em background para evitar travamento
    if background_tasks:
        try:
            from services.guias_sync_service import sync_completed_worker_jobs_bg
            background_tasks.add_task(sync_completed_worker_jobs_bg)
        except Exception as e:
            print(f"Error scheduling completed jobs during list_jobs: {e}")

    query = db.query(Job).options(defer(Job.result_data))
    if not current_user.is_admin:
        query = query.filter(Job.user_id == current_user.id)
    
    from dependencies import get_allowed_convenio_ids
    allowed_ids = get_allowed_convenio_ids(current_user)
    if id_convenio:
        if allowed_ids and id_convenio not in allowed_ids:
             raise HTTPException(status_code=403, detail="Sem permissão para este convênio.")
        query = query.filter(Job.id_convenio == id_convenio)
    elif allowed_ids:
        query = query.filter(Job.id_convenio.in_(allowed_ids))
    
    if status:
        query = query.filter(Job.status == status)

    # Datas do filtro são do fuso local do usuário (São Paulo) e created_at é UTC —
    # converter a janela para UTC (comparar a data crua deixava jobs de 21h-23h59
    # locais fora do dia correto do filtro, enquanto a listagem os exibia no dia
    # certo por vir localizada).
    from timezone_utils import data_local_para_utc_inicio, data_local_para_utc_fim_exclusivo
    if created_at_start:
        query = query.filter(Job.created_at >= data_local_para_utc_inicio(created_at_start))
    if created_at_end:
        query = query.filter(Job.created_at < data_local_para_utc_fim_exclusivo(created_at_end))
    
    total = query.count()
    # Novos primeiro: created_at DESC com priority só como desempate. Prioridade
    # ANTES de created_at enterrava jobs recém-criados (priority=0) sob dezenas
    # de jobs antigos com priority=5 — o usuário criava o job e ele não
    # aparecia na primeira página (incidente 2026-11-18). Prioridade continua
    # mandando na fila de execução do worker (dispatch), não nesta listagem.
    jobs = query.order_by(Job.created_at.desc(), Job.priority.desc()).limit(limit).offset(skip).all()
    
    results = []
    
    # Batch query error logs to avoid N+1 queries
    error_job_ids = [j.id for j in jobs if j.status == 'error']
    error_logs_map = {}
    if error_job_ids:
        errs = db.query(Log).filter(Log.job_id.in_(error_job_ids), Log.level == "ERROR").all()
        for log in sorted(errs, key=lambda x: x.created_at):
            error_logs_map[log.job_id] = log.message

    for j in jobs:
        cleaned_params = j.params
        if isinstance(cleaned_params, dict):
            cleaned_params = dict(cleaned_params)
            for k, v in cleaned_params.items():
                if isinstance(v, str) and len(v) > 1000:
                    cleaned_params[k] = f"<hidden large data: {len(v)} chars>"

        j_dict = {
            "id": j.id,
            "carteirinha_id": j.carteirinha_id,
            "id_convenio": j.id_convenio,
            "rotina": j.rotina,
            "params": cleaned_params,
            "status": j.status,
            "attempts": j.attempts,
            "priority": j.priority,
            "locked_by": j.locked_by,
            "timeout": j.timeout,
            "created_at": localize_datetime(j.created_at),
            "updated_at": localize_datetime(j.updated_at),
            "error_message": j.error_message,
            # valida_prestador: extrai do result_data (que esta com defer) apenas o
            # bloco de validacao de prestador, para alimentar o modal/tooltip do frontend
            # sem expor o result_data completo (que pode ser grande).
            "valida_prestador": (j.result_data or {}).get("valida_prestador") if isinstance(j.result_data, dict) else None,
            "excel_url": (j.result_data or {}).get("excel_url") if isinstance(j.result_data, dict) else None,
            "total_documentos": (j.result_data or {}).get("total_documentos") if isinstance(j.result_data, dict) else None,
        }
        if j.status == 'error':
            last_err_msg = error_logs_map.get(j.id)
            if last_err_msg:
                msg_lower = last_err_msg.lower()
                if "carteira inv" in msg_lower or "dígito" in msg_lower or "invalida" in msg_lower:
                    j_dict["error_message"] = "Carteira inválida"
                else:
                    j_dict["error_message"] = last_err_msg
        results.append(j_dict)
    
    res_payload = {"data": results, "total": total, "skip": skip, "limit": limit}
    cache.set(current_user.id, "jobs", cache_params, res_payload, ttl=5)
    return res_payload

@router.get("/{id}")
def get_job_detail(id: int, db: Session = Depends(get_db), current_user = Depends(get_current_user)):
    """Retorna detalhes completos de um job incluindo result_data e link para download de relatórios Excel."""
    job = db.query(Job).filter(Job.id == id).first()
    if not job:
        raise HTTPException(404, "Job não encontrado")
    if not current_user.is_admin and job.user_id != current_user.id:
        raise HTTPException(status_code=403, detail="Sem permissão para visualizar este job.")

    job_data = {
        "id": job.id,
        "id_convenio": job.id_convenio,
        "rotina": job.rotina,
        "params": job.params,
        "status": job.status,
        "attempts": job.attempts,
        "priority": job.priority,
        "locked_by": job.locked_by,
        "result_data": job.result_data,
        "excel_url": (job.result_data or {}).get("excel_url") if isinstance(job.result_data, dict) else None,
        "created_at": localize_datetime(job.created_at),
        "updated_at": localize_datetime(job.updated_at)
    }
    return job_data

@router.delete("/{id}")
def delete_job(id: int, db: Session = Depends(get_db), current_user = Depends(get_current_user)):
    job = db.query(Job).filter(Job.id == id).first()
    if not job:
        raise HTTPException(404, "Job not found")
    if not current_user.is_admin and job.user_id != current_user.id:
        raise HTTPException(status_code=403, detail="Sem permissao para este job.")
        
    # Validation: Only delete if error and attempts > 3
    allowed = (job.status == 'error' and (job.attempts or 0) > 3)
    
    if not allowed:
         raise HTTPException(status_code=400, detail="Exclusao permitida apenas para Jobs com erro e mais de 3 tentativas.")
         
    db.delete(job)
    db.commit()
    try:
        from cache import cache
        cache.invalidate_tenant(current_user.id)
    except Exception as e:
        print(f"Error invalidating cache in delete_job: {e}")
    return {"message": "Job deleted"}

@router.post("/{id}/retry")
def retry_job(id: int, db: Session = Depends(get_db), current_user = Depends(get_current_user)):
    job = db.query(Job).filter(Job.id == id).first()
    if not job:
        raise HTTPException(404, "Job not found")
    if not current_user.is_admin and job.user_id != current_user.id:
        raise HTTPException(status_code=403, detail="Sem permissao para este job.")

    # Validation: Reenviar caso status seja error
    allowed = (job.status == 'error')
    
    if not allowed:
        raise HTTPException(status_code=400, detail="Reenvio permitido apenas para Jobs com erro.")

    # Se o job possuir result_data com itens_erro, filtra params["itens"] para apenas os com erro antes de reenviar
    if job.result_data:
        res_data = job.result_data or {}
        data_dict = res_data.get("data") if isinstance(res_data.get("data"), dict) else res_data
        itens_erro = data_dict.get("itens_erro") if isinstance(data_dict, dict) else None
        if itens_erro and isinstance(itens_erro, list):
            try:
                params_dict = dict(job.params or {})
                params_dict["itens"] = [
                    {
                        "detalheId": item.get("detalheId"),
                        "status": item.get("status"),
                        "dataRealizacao": item.get("dataRealizacao"),
                        "valorProcedimento": item.get("valorProcedimento", "")
                    }
                    for item in itens_erro if isinstance(item, dict) and item.get("detalheId")
                ]
                job.params = params_dict
                from sqlalchemy.orm.attributes import flag_modified
                flag_modified(job, "params")
            except Exception as prune_e:
                print(f"Erro ao podar params no retry: {prune_e}")

    job.status = 'pending'
    job.attempts = 0
    job.locked_by = None
    job.updated_at = datetime.now(timezone.utc)
    
    db.commit()
    try:
        from cache import cache
        cache.invalidate_tenant(current_user.id)
    except Exception as e:
        print(f"Error invalidating cache in retry_job: {e}")
    return {"message": "Job queued for retry", "status": job.status}


@router.post("/sync-results")
def sync_results(db: Session = Depends(get_db), current_user = Depends(get_current_user)):
    """
    Sincroniza manualmente guias extraídas do worker.
    """
    try:
        from services.guias_sync_service import sync_completed_worker_jobs
        counts = sync_completed_worker_jobs(db)
        return {
            "status": "success",
            "message": "Sincronização concluída com sucesso.",
            "details": counts
        }
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR if 'status' in globals() else 500,
            detail=f"Erro ao sincronizar resultados do worker: {str(e)}"
        )

@router.post("/{job_id}/result")
def submit_job_result(
    job_id: int,
    background_tasks: BackgroundTasks,
    payload: dict = Body(...),
    db: Session = Depends(get_db),
    _hmac=Depends(verificar_hmac_hub)
):
    """
    Webhook call from worker/dispatcher to submit job results.
    """
    job = db.query(Job).filter(Job.id == job_id).first()
    if not job:
        rotina = "op1_importar_agendamentos"
        id_convenio = 101
        if isinstance(payload, dict):
            rotina = payload.get("rotina", rotina)
            id_convenio = payload.get("id_convenio", id_convenio)

        # Resolver o user_id real em vez de hardcoded 1: com user errado, o sync
        # gravava as guias em tenant errado e a re-sincronização pelo usuário
        # real gerava duplicatas (o índice uq_guia_conv_ter_cart não tem user_id).
        resolved_user_id = None
        if isinstance(payload, dict):
            resolved_user_id = payload.get("user_id")
            if not resolved_user_id and payload.get("carteirinha_id"):
                cart = db.query(Carteirinha).filter(
                    Carteirinha.id == payload.get("carteirinha_id")
                ).first()
                resolved_user_id = cart.user_id if cart else None
        if not resolved_user_id:
            print(f"[WEBHOOK] Job {job_id} inexistente e sem user_id resolvível no payload "
                  f"(nem user_id nem carteirinha_id): job criado com user_id nulo.")

        job = Job(
            id=job_id,
            id_convenio=id_convenio,
            rotina=rotina,
            status="success",
            result_data=payload,
            result_consumed=False,
            user_id=resolved_user_id,
            created_at=datetime.now(timezone.utc),
            updated_at=datetime.now(timezone.utc)
        )
        db.add(job)
        should_resync = True
    else:
        # Só reabre o consumo se há resultado novo: reabrir incondicionalmente
        # fazia o sync reprocessar payload já consumido (o dispatcher grava o
        # resultado direto no banco ANTES do webhook — o loop de 15s costuma
        # consumir primeiro; webhook atrasado reabria o mesmo job).
        already_consumed = job.status == "success" and job.result_consumed
        should_resync = (not already_consumed) or (job.result_data != payload)

        job.status = "success"
        job.result_data = payload
        if should_resync:
            job.result_consumed = False
        job.updated_at = datetime.now(timezone.utc)

    db.commit()

    if job.status == "success" and should_resync:
        from services.guias_sync_service import sync_completed_worker_jobs_bg
        background_tasks.add_task(sync_completed_worker_jobs_bg)

    return {"status": "success", "message": "Result received and background sync initiated"}


# ─────────────────────────────────────────────────────────────────────────────
# MFA Bradesco (Faturi) — código interativo (docs/plano_mfa_bradesco.md §7)
# Canal: worker grava/lê direto no worker.jobs (fonte da verdade); estes endpoints
# servem ao frontend do DONO do job (JWT) e ao worker (webhook best-effort).
# Segurança (D9): mfa_code jamais é retornado por API nem logado.
# ─────────────────────────────────────────────────────────────────────────────

MFA_MAX_CYCLES = 2  # ciclos de novo pedido (código inválido faz o portal re-pedir)


class MfaRequiredRequest(BaseModel):
    """Webhook worker→hub: tela de código MFA detectada (best-effort, telemetria)."""
    expires_at: Optional[datetime] = None
    cycle: int = 1


class MfaSubmitRequest(BaseModel):
    """Frontend→hub: código digitado pelo usuário (4 a 8 dígitos)."""
    codigo: str


def mfa_estado(job: Job, now_utc: Optional[datetime] = None) -> dict:
    """Estado MFA derivado das colunas (função pura — testável sem banco).

    Estados: none | required (aguardando usuário) | provided (aguardando worker)
             | expired | cancelled | done (consumido e sem novo ciclo)
    """
    now_utc = now_utc or datetime.now(timezone.utc)
    if job.mfa_required_at is None and job.mfa_consumed_at is None:
        return {"estado": "none", "expires_at": None, "cycle": 0, "max_cycles": MFA_MAX_CYCLES}
    if job.mfa_cancelled:
        return {"estado": "cancelled", "expires_at": None, "cycle": max(job.mfa_attempts or 0, 1), "max_cycles": MFA_MAX_CYCLES}
    # done ANTES de provided: o consumo marca mfa_consumed_at sem apagar o código
    # (o UPDATE...RETURNING devolve o valor pós-update — apagar ali devolveria
    # NULL sempre; o código é limpo depois pelo worker via limpar_estado).
    if job.mfa_consumed_at is not None:
        return {"estado": "done", "expires_at": None, "cycle": max(job.mfa_attempts or 0, 1), "max_cycles": MFA_MAX_CYCLES}
    if job.mfa_code is not None:
        return {"estado": "provided", "expires_at": None, "cycle": max(job.mfa_attempts or 0, 1), "max_cycles": MFA_MAX_CYCLES}
    if job.mfa_expires_at is not None and job.mfa_expires_at <= now_utc:
        return {"estado": "expired", "expires_at": job.mfa_expires_at, "cycle": max(job.mfa_attempts or 0, 1), "max_cycles": MFA_MAX_CYCLES}
    return {
        "estado": "required",
        "expires_at": job.mfa_expires_at,
        "cycle": (job.mfa_attempts or 0) + 1,
        "max_cycles": MFA_MAX_CYCLES,
    }


def _get_owned_mfa_job(job_id: int, current_user, db: Session) -> Job:
    """Job do convênio Bradesco pertencente ao tenant do usuário (ou admin). Outro tenant → 404 (não vaza existência)."""
    from dependencies import get_effective_user_id
    job = db.query(Job).filter(Job.id == job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Job não encontrado")
    effective_id = get_effective_user_id(current_user)
    if job.user_id != effective_id and not current_user.is_admin:
        raise HTTPException(status_code=404, detail="Job não encontrado")
    return job


@router.get("/mfa/pending")
def mfa_pending(current_user=Depends(get_current_user), db: Session = Depends(get_db)):
    """Jobs do tenant aguardando código MFA (poll do watcher global do frontend).

    Base do modal: retorna a primeira pendência em "required" (aguardando
    digitação) — jamais expõe o código.
    """
    from dependencies import get_effective_user_id
    effective_id = get_effective_user_id(current_user)
    jobs = db.query(Job).filter(
        Job.user_id == effective_id,
        Job.status == "processing",
        Job.mfa_required_at.isnot(None),
        Job.mfa_cancelled.isnot(True),
    ).order_by(Job.id.asc()).all()
    pendentes = []
    for job in jobs:
        est = mfa_estado(job)
        if est["estado"] not in ("required", "provided"):
            continue
        guia = None
        try:
            p = job.params if isinstance(job.params, dict) else json.loads(job.params or "{}")
            guia = p.get("guia")
        except Exception:
            pass
        pendentes.append({
            "job_id": job.id,
            "estado": est["estado"],
            "expires_at": est["expires_at"],
            "cycle": est["cycle"],
            "rotina": job.rotina,
            "guia": guia,
        })
    return {"pendentes": pendentes}


@router.post("/{job_id}/mfa/required")
def mfa_required(job_id: int, payload: MfaRequiredRequest, db: Session = Depends(get_db)):
    """Webhook do worker: tela de código MFA detectada (best-effort — o banco é a fonte da verdade)."""
    job = db.query(Job).filter(Job.id == job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Job não encontrado")
    db.add(Log(
        job_id=job_id, user_id=job.user_id, level="INFO",
        message=f"[MFA] Código solicitado ao usuário (ciclo {payload.cycle})"
    ))
    db.commit()
    return {"status": "success"}


@router.post("/{job_id}/mfa")
def mfa_submit(job_id: int, payload: MfaSubmitRequest, current_user=Depends(get_current_user), db: Session = Depends(get_db)):
    """Recebe o código MFA digitado pelo DONO do job e o deixa em trânsito para o worker."""
    job = _get_owned_mfa_job(job_id, current_user, db)
    codigo = (payload.codigo or "").strip()
    if not codigo.isdigit() or not (4 <= len(codigo) <= 8):
        raise HTTPException(status_code=400, detail="Código inválido — informe de 4 a 8 dígitos")
    if job.status != "processing":
        raise HTTPException(status_code=400, detail="Job não está em execução")
    if job.mfa_cancelled:
        raise HTTPException(status_code=400, detail="Solicitação de código já cancelada")
    if job.mfa_required_at is None:
        raise HTTPException(status_code=400, detail="Este job não está aguardando código de verificação")
    if job.mfa_expires_at is not None and job.mfa_expires_at <= datetime.now(timezone.utc):
        raise HTTPException(status_code=400, detail="Tempo esgotado para informar o código — execute a operação novamente")
    if job.mfa_consumed_at is not None:
        raise HTTPException(status_code=400, detail="Código já em processamento pelo robô")
    job.mfa_code = codigo
    job.mfa_submitted_at = datetime.now(timezone.utc)
    db.commit()
    db.add(Log(job_id=job_id, user_id=job.user_id, level="INFO", message="[MFA] Código recebido do usuário"))
    db.commit()
    return {"status": "success", "message": "Código recebido"}


@router.post("/{job_id}/mfa/cancel")
def mfa_cancel(job_id: int, current_user=Depends(get_current_user), db: Session = Depends(get_db)):
    """Usuário cancela a digitação — o worker aborta o login em até 3s."""
    job = _get_owned_mfa_job(job_id, current_user, db)
    if job.mfa_required_at is None:
        raise HTTPException(status_code=400, detail="Este job não está aguardando código de verificação")
    job.mfa_cancelled = True
    db.commit()
    db.add(Log(job_id=job_id, user_id=job.user_id, level="INFO", message="[MFA] Digitação cancelada pelo usuário"))
    db.commit()
    return {"status": "success", "message": "Solicitação cancelada"}


@router.get("/{job_id}/mfa")
def mfa_status(job_id: int, current_user=Depends(get_current_user), db: Session = Depends(get_db)):
    """Poll do modal (3s): estado MFA do job — jamais expõe o código."""
    job = _get_owned_mfa_job(job_id, current_user, db)
    estado = mfa_estado(job)
    estado.update({"job_id": job.id, "status": job.status})
    return estado


OP4_ROTINAS = ("4", "op4", "op4_finalizados", "finalizados", "exames_finalizados")


@router.post("/{job_id}/result/partial")
def submit_job_result_partial(
    job_id: int,
    payload: dict = Body(...),
    db: Session = Depends(get_db),
    _hmac=Depends(verificar_hmac_hub)
):
    """
    Webhook de entrega PARCIAL (chunks) do worker durante jobs longos (OP4).

    O worker envia lotes de guias conforme extrai (ex.: a cada 200 guias):
      - persiste os itens no lote de forma idempotente (dedup por detalheId);
      - mantém job.status='processing' e renova updated_at (heartbeat —
        impede que recover_stuck_jobs/re-dispatch considere o job morto);
      - devolve o id_lote resolvido para o worker reutilizar nos próximos
        chunks e habilitar a retomada por existing_detalhe_ids.

    Payload: {"data": [guias...], "params": {...params do job...}}
    """
    job = db.query(Job).filter(Job.id == job_id).first()
    if not job:
        return JSONResponse(status_code=404, content={"detail": f"Job {job_id} não encontrado"})

    if str(job.rotina or "").lower() not in OP4_ROTINAS:
        return JSONResponse(status_code=400, content={
            "detail": f"Entrega parcial não suportada para rotina '{job.rotina}' (apenas OP4)."
        })

    guias_list = payload.get("data") or []
    if not isinstance(guias_list, list):
        guias_list = [guias_list]

    from services.guias_sync_service import _resolve_op4_lote, _upsert_op4_guias

    params = job.params or {}
    if isinstance(params, str):
        try:
            params = json.loads(params)
        except Exception:
            params = {}
    # params vindos no payload têm prioridade (worker pode carregar id_lote já resolvido)
    payload_params = payload.get("params") or {}
    if isinstance(payload_params, dict):
        params.update(payload_params)

    id_lote = _resolve_op4_lote(db, job, params)
    job.params = params
    job.status = "processing"
    job.updated_at = datetime.now(timezone.utc)
    db.commit()

    counts = {"jobs_processed": 0, "inserted": 0, "updated": 0, "skipped": 0}
    inserted, skipped = _upsert_op4_guias(db, job, guias_list, counts, id_lote)

    return {"status": "partial_ok", "job_id": job_id, "id_lote": id_lote,
            "inserted": inserted, "skipped": skipped,
            "reabsorvidos": counts.get("updated", 0), "received": len(guias_list)}


class WebhookPayload(BaseModel):
    job_id: int
    status: str
    result_data: Optional[dict] = None
    error_message: Optional[str] = None
    attempts: int = 1
    rotina: str = "op1_importar_agendamentos"
    id_convenio: Optional[int] = None
    params: Optional[dict] = None

@router.post("/webhook")
def receive_worker_webhook(
    payload: WebhookPayload,
    background_tasks: BackgroundTasks,
    _hmac=Depends(verificar_hmac_hub),
    db: Session = Depends(get_db)
):
    """
    Recebe os resultados de jobs concluídos/falhos do backend_worker.
    Executa o parsing e a gravação de dados local em background sem bloquear a resposta HTTP.
    """
    print(f"Recebido webhook para o Job {payload.job_id} ({payload.status})")
    
    job = db.query(Job).filter(Job.id == payload.job_id).first()
    
    if not job:
        # Mesma resolução de user_id de submit_job_result: nunca inventar tenant.
        p = payload.params or {}
        resolved_user_id = p.get("user_id")
        if not resolved_user_id and payload.carteirinha_id:
            cart = db.query(Carteirinha).filter(Carteirinha.id == payload.carteirinha_id).first()
            resolved_user_id = cart.user_id if cart else None
        if not resolved_user_id and p.get("carteirinha_id"):
            cart = db.query(Carteirinha).filter(Carteirinha.id == p.get("carteirinha_id")).first()
            resolved_user_id = cart.user_id if cart else None

        job = Job(
            id=payload.job_id,
            status=payload.status,
            id_convenio=payload.id_convenio,
            rotina=payload.rotina,
            params=payload.params,
            result_data=payload.result_data,
            error_message=payload.error_message,
            attempts=payload.attempts,
            result_consumed=False,
            user_id=resolved_user_id
        )
        db.add(job)
        should_resync = payload.status == "success"
    else:
        # OP9 Evoluir: chunks incrementais durante o processamento (detalhes chegam
        # em lotes ANTES do resultado final do dispatcher). Faz merge dedupe por id
        # e mantém o job em 'processing' — o post final consolida e reabre o consumo.
        if (str(payload.rotina) == "op9_sincronizar_agendamentos"
                and isinstance(payload.result_data, dict)
                and payload.result_data.get("chunk_op9")
                and payload.status != "success"):
            anteriores = {}
            if isinstance(job.result_data, dict):
                for a in (job.result_data.get("agendamentos") or []):
                    anteriores[str(a.get("id"))] = a
            for a in (payload.result_data.get("agendamentos") or []):
                anteriores[str(a.get("id"))] = a
            job.result_data = {
                "agendamentos": list(anteriores.values()),
                "janela": payload.result_data.get("janela") or (job.result_data or {}).get("janela"),
                "chunk_op9": True,
            }
            job.status = "processing"
            job.attempts = payload.attempts
            db.commit()
            return {"status": "success", "message": f"Chunk OP9 acumulado no Job {payload.job_id} ({len(anteriores)} agendamentos)."}

        # Só reabre o consumo se há resultado novo (ver submit_job_result).
        already_consumed = job.status == "success" and job.result_consumed
        should_resync = payload.status == "success" and (
            (not already_consumed) or (job.result_data != payload.result_data)
        )

        job.status = payload.status
        job.result_data = payload.result_data
        job.error_message = payload.error_message
        job.attempts = payload.attempts
        if should_resync:
            job.result_consumed = False
    db.commit()

    if should_resync:
        from services.guias_sync_service import sync_completed_worker_jobs_bg
        background_tasks.add_task(sync_completed_worker_jobs_bg)
            
    return {"status": "success", "message": f"Webhook processado com sucesso para o Job {payload.job_id}"}


# ──────────────────────────────────────────────────────────────────
#  OP4 – Unimed Goiânia: Exames Finalizados
# ──────────────────────────────────────────────────────────────────

class CreateGoianiaOp4Request(BaseModel):
    data_ini: str               # "DD/MM/YYYY"
    data_fim: str               # "DD/MM/YYYY"
    guia: Optional[str] = ""   # Nº guia (filtro opcional)
    id_lote: Optional[int] = None  # id_lote interno para vínculo (opcional)


@router.post("/goiania/op4", status_code=202)
def create_goiania_op4_job(
    request: CreateGoianiaOp4Request,
    db: Session = Depends(get_db),
    current_user = Depends(get_current_user),
    id_convenio: Optional[int] = None,
):
    """
    Cria um job OP4 (Exames Finalizados) para convênios do integrador Unimed
    Goiânia (id_convenio=3 e Intercâmbio id_convenio=21; default 3).

    - Enriquece os params com credenciais do usuário (login, senha_criptografada, cod_prestador).
    - Injeta webhook_url para callback ao Backend Hub.
    - Envia o job ao backend_worker via POST /api/v1/jobs/batch.
    - O backend_worker grava no schema worker para consumo pelo Local_worker.
    - O resultado retorna via POST /api/jobs/webhook/goiania/op4.
    """
    from dependencies import get_allowed_convenio_ids
    from services.job_service import _send_jobs_to_worker

    ID_CONVENIO = id_convenio or 3

    allowed_ids = get_allowed_convenio_ids(current_user)
    if allowed_ids and ID_CONVENIO not in allowed_ids:
        raise HTTPException(status_code=403, detail="Sem permissão para a Unimed Goiânia.")

    # Buscar credenciais do usuário para Unimed Goiânia
    uconv = db.query(UserConvenio).filter(
        UserConvenio.user_id == current_user.id,
        UserConvenio.id_convenio == ID_CONVENIO
    ).first()
    if not uconv or not uconv.login or not uconv.senha_criptografada:
        raise HTTPException(
            status_code=400,
            detail="Credenciais da Unimed Goiânia não configuradas para este usuário."
        )

    # ── Regra do lote por período (2026-10-18): o intervalo do job deve permear
    #    APENAS UM lote. A validação retorna o lote correspondente e o job é
    #    vinculado a ele (params.id_lote) automaticamente. ──
    from datetime import datetime as _dt
    try:
        dt_ini = _dt.strptime(request.data_ini, "%d/%m/%Y").date()
        dt_fim = _dt.strptime(request.data_fim, "%d/%m/%Y").date()
    except Exception:
        raise HTTPException(status_code=400, detail="Datas inválidas: use DD/MM/YYYY.")

    from services.lote_strategy.unimed_periodo import validar_intervalo_em_lote_unico
    lote_match = validar_intervalo_em_lote_unico(db, ID_CONVENIO, current_user.id, dt_ini, dt_fim)

    if request.id_lote and request.id_lote != lote_match.id_lote:
        raise HTTPException(
            status_code=400,
            detail=(f"id_lote informado ({request.id_lote}) não corresponde ao lote "
                    f"do intervalo (Nº {lote_match.id_lote}).")
        )
    id_lote = lote_match.id_lote

    webhook_url = os.getenv(
        "MY_WEBHOOK_URL",
        "http://localhost:8000/api/jobs/webhook"
    ).rstrip("/webhook").rstrip("/jobs/webhook")
    webhook_url = f"{webhook_url}/api/jobs/webhook/goiania/op4"

    params = {
        "data_ini": request.data_ini,
        "data_fim": request.data_fim,
        "guia": request.guia or "",
        "login": uconv.login,
        "senha_criptografada": uconv.senha_criptografada,
        "cod_prestador": uconv.cod_prestador or "",
        "codigoPrestador": uconv.cod_prestador or "",
        "id_lote": id_lote,
        "webhook_url": webhook_url,
    }

    job_payload = {
        "carteirinha_id": None,
        "id_convenio": ID_CONVENIO,
        "user_id": current_user.id,
        "rotina": "4",
        "priority": 0,
        "params": params,
        "max_attempts": 3,
    }

    _send_jobs_to_worker([job_payload])

    return {
        "message": "Job OP4 – Exames Finalizados enviado ao worker.",
        "convenio": "Unimed Goiânia",
        "params": {k: v for k, v in params.items() if k not in ("login", "senha_criptografada")},
    }


@router.post("/webhook/goiania/op4")
def receive_goiania_op4_webhook(
    payload: dict = Body(...),
    background_tasks: BackgroundTasks = None,
    db: Session = Depends(get_db),
    _hmac=Depends(verificar_hmac_hub),
):
    """
    Webhook recebido do backend_worker após conclusão do job OP4 Unimed Goiânia.

    Payload esperado (enviado pelo Local_worker via backend_worker):
    {
      "job_id": 123,
      "status": "success" | "error",
      "rotina": "4",
      "id_convenio": 3,
      "user_id": 1,
      "params": { "id_lote": 42, ... },
      "result_data": {
        "data": [
          {
            "cd_guia": "68864313",
            "guia": "70138883",
            "carteirinha": "0064.8000.048579.00-2",
            "paciente": "FULANO DE TAL",
            "data_atendimento": "08/08/2026",
            "data_nascimento": "03/01/2012",
            "cid": "F84",
            "cod_procedimento": "2250005103",
            "status_biometria": "sucesso",
            "series": [
              {"seq": 1, "data": "08/08/2026", "hora": "09:56"},
              {"seq": 2, "data": "08/08/2026", "hora": "10:10"}
            ]
          },
          ...
        ]
      }
    }

    Gera detalhe_id = int(cd_guia + str(seq)) por série.
    Insere em faturamento_lotes com idempotência (detalheId único).
    """
    from models import FaturamentoLote, LoteConvenio

    job_id = payload.get("job_id")
    status_job = payload.get("status", "success")
    result_data = payload.get("result_data") or {}
    params_job = payload.get("params") or {}
    user_id = payload.get("user_id") or 1
    id_convenio = payload.get("id_convenio", 3)

    print(f"[OP4 Webhook] Job {job_id} — status={status_job}")

    # Atualizar (ou criar) o registro do job no schema public
    job = db.query(Job).filter(Job.id == job_id).first()
    if not job:
        job = Job(
            id=job_id,
            status=status_job,
            id_convenio=id_convenio,
            rotina="4",
            params=params_job,
            result_data=result_data,
            result_consumed=False,
            user_id=user_id,
            created_at=datetime.now(timezone.utc),
            updated_at=datetime.now(timezone.utc),
        )
        db.add(job)
    else:
        job.status = status_job
        job.result_data = result_data
        job.result_consumed = False
        job.updated_at = datetime.now(timezone.utc)
    db.flush()

    if status_job == "success":
        from services.guias_sync_service import _sync_goiania_op4
        inserted, skipped = _sync_goiania_op4(db, job)
        print(f"[OP4 Webhook] Job {job_id}: {inserted} itens inseridos, {skipped} ignorados (duplicados).")
        return {
            "status": "success",
            "job_id": job_id,
            "inserted": inserted,
            "skipped": skipped,
        }
    else:
        db.commit()
        return {"status": "registered", "message": f"Job {job_id} marcado como {status_job}."}


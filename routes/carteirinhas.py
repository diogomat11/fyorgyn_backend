from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, Form, Body
from sqlalchemy.orm import Session
from database import get_db
from models import Carteirinha, Job, BaseGuia, User
from typing import List, Optional
import io
import csv
from openpyxl import load_workbook
from sqlalchemy import or_, String, cast
from dependencies import get_current_user

router = APIRouter(
    prefix="/carteirinhas",
    tags=["Carteirinhas"]
)

def validate_carteirinha_format(code: str):
    # Removida validação rígida de 21 caracteres para suportar outros convênios (ex: IPASGO, Amil, etc).
    # Apenas passa, confiando na importação/input do usuário.
    pass

def normalize_header(header):
    header = str(header).strip()
    mapping = {
        'carteiras': 'Carteirinha',
        'Carteiras': 'Carteirinha',
        'carteirinha': 'Carteirinha',
        'Carteirinha': 'Carteirinha',
        'PACIENTE': 'Paciente',
        'paciente': 'Paciente',
        'Paciente': 'Paciente',
        'ID': 'IdPaciente',
        'id': 'IdPaciente',
        'IdPaciente': 'IdPaciente',
        'id_paciente': 'IdPaciente',
        'Codigo_beneficiario': 'Codigo_beneficiario',
        'codigo_beneficiario': 'Codigo_beneficiario',
        'id_convenio': 'id_convenio',
        'IdConvenio': 'id_convenio',
        'status': 'status',
        'Status': 'status',
        'STATUS': 'status'
    }
    return mapping.get(header, header)

@router.post("/upload")
async def upload_carteirinhas(
    file: UploadFile = File(...),
    overwrite: bool = Form(False),
    id_convenio: Optional[int] = Form(None),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user)
):
    from dependencies import get_allowed_convenio_ids
    allowed_ids = get_allowed_convenio_ids(user)
    target_convenio = id_convenio if id_convenio else (allowed_ids[0] if allowed_ids else None)
    
    try:
        contents = await file.read()
        rows = []
        
        # 1. Parse File into List of Dicts
        if file.filename.endswith('.csv'):
            # Try decoding with utf-8-sig (handles BOM) then latin1
            text_content = ""
            try:
                text_content = contents.decode('utf-8-sig')
            except UnicodeDecodeError:
                text_content = contents.decode('latin1')
            
            # Detect separator
            dialect = 'excel' # default comma
            if ';' in text_content and text_content.count(';') > text_content.count(','):
                class SemiColonDialect(csv.Dialect):
                    delimiter = ';'
                    quotechar = '"'
                    doublequote = True
                    skipinitialspace = False
                    lineterminator = '\r\n'
                    quoting = csv.QUOTE_MINIMAL
                dialect = SemiColonDialect
            
            f = io.StringIO(text_content)
            reader = csv.DictReader(f, dialect=dialect)
            
            # Normalize Headers
            # DictReader uses fieldnames from first row. We need to remap them.
            if reader.fieldnames:
                original_headers = reader.fieldnames
                normalized_fieldnames = [normalize_header(h) for h in original_headers]
                reader.fieldnames = normalized_fieldnames # Override fieldnames
            
            for row in reader:
                rows.append(row)
                
        else:
            # Excel (.xlsx)
            wb = load_workbook(filename=io.BytesIO(contents), read_only=True, data_only=True)
            ws = wb.active
            
            header_map = {} # col_index -> normalized_name
            is_header = True
            
            for row in ws.iter_rows(values_only=True):
                if not row: continue
                
                # Check for empty row
                if all(cell is None for cell in row): continue

                if is_header:
                    for i, cell_value in enumerate(row):
                        if cell_value:
                            header_map[i] = normalize_header(cell_value)
                    is_header = False
                    continue
                
                # Data Row
                row_data = {}
                for i, cell_value in enumerate(row):
                    if i in header_map:
                        row_data[header_map[i]] = cell_value
                
                rows.append(row_data)
            
            wb.close()
        
        # 2. Process Rows
        carteirinhas_data = []
        errors = []
        
        # Check required columns
        if rows:
             first_row_keys = rows[0].keys()
             if 'Carteirinha' not in first_row_keys:
                  raise HTTPException(status_code=400, detail=f"Arquivo inválido. Coluna 'Carteirinha' não encontrada. Colunas encontradas: {list(first_row_keys)}")
        else:
             pass 

        from models import Convenio
        convenios_db = db.query(Convenio).all()
        valid_convenios = {c.id_convenio for c in convenios_db}
        convenio_digits_map = {c.id_convenio: c.digitos_carteirinha for c in convenios_db if c.digitos_carteirinha}

        for index, row in enumerate(rows):
            # Set dynamic fallback if available in column, else use default Form id_convenio
            target_convenio = id_convenio
            cart_raw = row.get('Carteirinha')
            cart = str(cart_raw).strip() if cart_raw is not None else ""
            
            paciente_raw = row.get('Paciente')
            paciente = str(paciente_raw).strip() if paciente_raw is not None else ""
            
            # Convert IDs to integers
            id_paciente = None
            id_pagamento = None
            
            if 'IdPaciente' in row and row['IdPaciente']:
                try:
                    val = str(row['IdPaciente']).strip()
                    if val and val.lower() != 'nan' and val.lower() != 'none':
                        id_paciente = int(float(val))
                except (ValueError, TypeError):
                    pass
            
            if 'id_convenio' in row and row['id_convenio']:
                try:
                    val = str(row['id_convenio']).strip()
                    if val and val.lower() != 'nan' and val.lower() != 'none':
                        csv_conv = int(float(val))
                        # Se o usuário não tem permissão para o id_convenio do CSV (ex.: CSV com 16 em vez de 6),
                        # prioriza o id_convenio selecionado na tela se permitido
                        if not user.is_admin and allowed_ids and csv_conv not in allowed_ids:
                            if id_convenio and id_convenio in allowed_ids:
                                target_convenio = id_convenio
                            else:
                                target_convenio = allowed_ids[0]
                        else:
                            target_convenio = csv_conv
                except (ValueError, TypeError):
                    pass
            
            codigo_beneficiario = str(row.get('Codigo_beneficiario', '')).strip()
            if codigo_beneficiario.lower() == 'nan' or codigo_beneficiario.lower() == 'none' or not codigo_beneficiario:
                codigo_beneficiario = None
            
            
            status_val = row.get('status', 'ativo')
            if not status_val or str(status_val).lower() == 'nan':
                status_val = 'ativo'

            if cart and cart.lower() != 'nan' and cart.lower() != 'none':
                # Dynamic format validation
                req_len = convenio_digits_map.get(target_convenio)
                if req_len:
                    digits_only = ''.join(filter(str.isdigit, cart))
                    if req_len == 21:
                        if len(cart) != 21 and len(digits_only) not in (17, 21):
                            errors.append(f"Linha {index+2}: Carteirinha {cart} inválida para este convênio. Esperado 21 caracteres.")
                            continue
                    elif len(digits_only) != req_len and len(cart) != req_len:
                         errors.append(f"Linha {index+2}: Carteirinha {cart} inválida para este convênio. Esperado {req_len} dígitos, recebeu {len(digits_only)}.")
                         continue
                
                carteirinhas_data.append({
                    "carteirinha": cart,
                    "paciente": paciente,
                    "id_paciente": id_paciente,
                    "codigo_beneficiario": codigo_beneficiario,
                    "id_convenio": target_convenio,
                    "status": status_val
                })

        warnings = errors.copy()
        
        # Dedup items in the CSV itself to avoid UniqueViolation on db.add()
        # Report duplicates with different patients
        # Chave inclui o convênio (migration 0110): mesma carteirinha em
        # convênios distintos são itens distintos, sem relação entre si.
        unique_carteirinhas = {}
        conflict_carteirinhas = set()

        for item in carteirinhas_data:
            cart = item["carteirinha"]
            conv_key = (cart, item.get("id_convenio") or 0)

            if conv_key in conflict_carteirinhas:
                continue

            if conv_key in unique_carteirinhas:
                existing_item = unique_carteirinhas[conv_key]
                if str(existing_item.get("id_paciente")) != str(item.get("id_paciente")):
                    warnings.append(f"Carteirinha duplicada para pacientes distintos: {cart} (Convênio {item.get('id_convenio')} | Pacientes: {existing_item['paciente']} e {item['paciente']})")
                    conflict_carteirinhas.add(conv_key)
                    del unique_carteirinhas[conv_key]
                # else: same patient, silently dedup
            else:
                unique_carteirinhas[conv_key] = item

        carteirinhas_data = list(unique_carteirinhas.values())

        if not carteirinhas_data and warnings:
             raise HTTPException(status_code=400, detail="Nenhuma carteirinha válida na importação.\n" + "\n".join(warnings[:15]))
             
        # Otimização: Carrega carteirinhas existentes em memória para evitar queries N+1
        # Chave (carteirinha, convenio) — migration 0110: mesma carteirinha em
        # convênios distintos é item distinto; convenio NULL tratado como 0.
        existing_carts = db.query(Carteirinha).filter(
            or_(Carteirinha.user_id == user.id, Carteirinha.user_id.is_(None))
        ).all()
        existing_map = {(c.carteirinha, c.id_convenio or 0): c for c in existing_carts}

        count_added = 0
        count_updated = 0
        # (carteirinha_id, codigo_beneficiario, user_id) com código novo/alterado
        # para o backfill de guias após o commit
        pares_backfill = []
        novas_carts = []
        
        for item in carteirinhas_data:
            derived_convenio = item.get('id_convenio') or target_convenio
            if derived_convenio not in valid_convenios:
                derived_convenio = target_convenio # Fallback to form/default

            existing = existing_map.get((item['carteirinha'], derived_convenio or 0))
            
            if existing:
                # Se não for admin, verificar posse
                changed = False
                if not user.is_admin:
                    if existing.user_id is None:
                        existing.user_id = user.id
                        changed = True
                    elif existing.user_id != user.id:
                        warnings.append(f"Linha {index+2}: Carteirinha {item['carteirinha']} pertence a outro usuário. Atualização ignorada.")
                        continue
                
                # Update existing record
                if existing.paciente != item['paciente']:
                    existing.paciente = item['paciente']
                    changed = True
                if existing.id_paciente != item['id_paciente']:
                    existing.id_paciente = item['id_paciente']
                    changed = True
                if existing.codigo_beneficiario != item['codigo_beneficiario']:
                   existing.codigo_beneficiario = item['codigo_beneficiario']
                   changed = True
                   if item['codigo_beneficiario'] and existing.user_id:
                       pares_backfill.append(
                           (existing.id, item['codigo_beneficiario'], existing.user_id)
                       )
                if existing.status != item['status']:
                    existing.status = item['status']
                    changed = True
                
                # Isolation update: if it didn't have a convenio or was different, set it
                if existing.id_convenio != derived_convenio and derived_convenio:
                    existing.id_convenio = derived_convenio
                    changed = True
                
                if changed:
                    count_updated += 1
            else:
                 new_cart = Carteirinha(
                     carteirinha=item['carteirinha'],
                     paciente=item['paciente'],
                     id_paciente=item.get('id_paciente'),
                     codigo_beneficiario=item.get('codigo_beneficiario'),
                     status=item.get('status', 'ativo'),
                     id_convenio=derived_convenio,
                     user_id=user.id
                 )
                 db.add(new_cart)
                 novas_carts.append(new_cart)
                 count_added += 1

        db.commit()

        # Backfill único para todo o lote: guias importadas antes de a
        # carteirinha ter codigo_beneficiario ganham o vínculo agora
        pares_backfill.extend(
            (c.id, c.codigo_beneficiario, c.user_id)
            for c in novas_carts if c.codigo_beneficiario and c.user_id
        )
        if pares_backfill:
            try:
                from services.guias_sync_service import backfill_carteirinha_em_guias
                res = backfill_carteirinha_em_guias(db, pares_backfill)
                if res.get("guias"):
                    print(f"[BACKFILL] Upload de carteirinhas: {res['guias']} guia(s) re-vinculada(s)")
            except Exception as e:
                print(f"Erro no backfill de guias do upload: {e}")
        
        # Invalidação do cache
        try:
            from cache import cache
            cache.invalidate_tenant(user.id)
        except Exception as e:
            print(f"Error invalidating cache: {e}")
        
        return {
            "message": "Upload processed successfully",
            "added": count_added,
            "updated": count_updated,
            "total_processed": len(carteirinhas_data),
            "warnings": warnings
        }

    except HTTPException:
        raise
    except Exception as e:
        import traceback
        import os
        tb_str = traceback.format_exc()
        trace_path = os.path.join(os.path.dirname(__file__), '..', 'upload_trace.log')
        with open(trace_path, 'a', encoding='utf-8') as f:
            f.write(f"\n--- NEW UPLOAD ERROR ---\n{tb_str}\n")
            
        print("Upload Error traced to:", trace_path)
        raise HTTPException(status_code=500, detail=f"Internal Server Error: {str(e)}")

@router.get("", response_model=None)
@router.get("/", include_in_schema=False)
def list_carteirinhas(
    skip: int = 0, 
    limit: int = 100, 
    search: Optional[str] = None, 
    status: Optional[str] = None,
    codigo_beneficiario: Optional[str] = None,
    id_convenio: Optional[int] = None,
    paciente: Optional[str] = None,
    sem_carteirinha: Optional[bool] = None,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user)
):
    # Montar parâmetros da consulta para gerar chave de cache única
    cache_params = {
        "skip": skip,
        "limit": limit,
        "search": search,
        "status": status,
        "codigo_beneficiario": codigo_beneficiario,
        "id_convenio": id_convenio,
        "paciente": paciente,
        "sem_carteirinha": sem_carteirinha
    }
    
    from cache import cache
    cached_res = cache.get(user.id, "carteirinhas", cache_params)
    if cached_res:
        return cached_res

    from dependencies import get_allowed_convenio_ids
    allowed_ids = get_allowed_convenio_ids(user)

    if sem_carteirinha:
        from models import Agendamento
        
        # Build query for unique patients in agendamentos
        query = db.query(
            Agendamento.id_paciente,
            Agendamento.Nome_Paciente,
            Agendamento.id_convenio,
            Agendamento.nome_convenio
        )
        
        if not user.is_admin:
            query = query.filter(Agendamento.user_id == user.id)
            
        if id_convenio:
            if allowed_ids and id_convenio not in allowed_ids:
                 raise HTTPException(status_code=403, detail="Sem permissão para este convênio.")
            query = query.filter(Agendamento.id_convenio == id_convenio)
        elif allowed_ids:
            query = query.filter(Agendamento.id_convenio.in_(allowed_ids))
            
        # Filter: does not exist in carteirinhas for this patient + convenio
        query = query.filter(
            ~db.query(Carteirinha).filter(
                Carteirinha.id_paciente == Agendamento.id_paciente,
                Carteirinha.id_convenio == Agendamento.id_convenio,
                or_(Carteirinha.user_id == user.id, Carteirinha.user_id.is_(None))
            ).exists()
        )
        
        # Search / Filters
        if search:
            search_filter = f"%{search}%"
            query = query.filter(Agendamento.Nome_Paciente.ilike(search_filter))
        if paciente:
            query = query.filter(Agendamento.Nome_Paciente.ilike(f"%{paciente}%"))
            
        query = query.group_by(
            Agendamento.id_paciente,
            Agendamento.Nome_Paciente,
            Agendamento.id_convenio,
            Agendamento.nome_convenio
        ).order_by(Agendamento.Nome_Paciente.asc())
        
        total = query.count()
        results = query.offset(skip).limit(limit).all()
        
        data = []
        for r in results:
            data.append({
                "id": None, # Virtual ID
                "carteirinha": "",
                "paciente": r.Nome_Paciente,
                "id_paciente": r.id_paciente,
                "codigo_beneficiario": "",
                "id_convenio": r.id_convenio,
                "status": "inativo", # Treat as inactive or pending
                "is_virtual": True,
                "nome_convenio": r.nome_convenio
            })
            
        res_payload = {
            "data": data,
            "total": total,
            "skip": skip,
            "limit": limit
        }
        cache.set(user.id, "carteirinhas", cache_params, res_payload, ttl=300)
        return res_payload

    query = db.query(Carteirinha)
    if not user.is_admin:
        query = query.filter(Carteirinha.user_id == user.id)
    
    if id_convenio:
        if allowed_ids and id_convenio not in allowed_ids:
             raise HTTPException(status_code=403, detail="Sem permissão para este convênio.")
        query = query.filter(Carteirinha.id_convenio == id_convenio)
    elif allowed_ids:
        query = query.filter(Carteirinha.id_convenio.in_(allowed_ids))
    
    # Text Search (General)
    if search:
        search_filter = f"%{search}%"
        # Cast integer columns to string for LIKE search
        query = query.filter(
            or_(
                Carteirinha.paciente.ilike(search_filter), 
                Carteirinha.carteirinha.ilike(search_filter),
                Carteirinha.id_paciente.cast(String).ilike(search_filter),
                Carteirinha.codigo_beneficiario.ilike(search_filter)
            )
        )
        
    # Specific Filters
    if status:
        query = query.filter(Carteirinha.status == status)
        
    if codigo_beneficiario:
        query = query.filter(Carteirinha.codigo_beneficiario.ilike(f"%{codigo_beneficiario}%"))
        
    if paciente:
        query = query.filter(Carteirinha.paciente.ilike(f"%{paciente}%"))
    
    # Sort alphabetically by patient name
    query = query.order_by(Carteirinha.paciente.asc())
    
    total = query.count()
    carteirinhas = query.offset(skip).limit(limit).all()
    
    res_payload = {
        "data": [
            {c.name: getattr(cart, c.name) for c in cart.__table__.columns}
            for cart in carteirinhas
        ],
        "total": total,
        "skip": skip,
        "limit": limit
    }
    
    cache.set(user.id, "carteirinhas", cache_params, res_payload, ttl=300)
    return res_payload

def _disparar_validacao_codigo_ipasgo(db: Session, cart: Carteirinha, user: User) -> None:
    """Dispara job OP20 (verificação de Código Beneficiário) ao salvar carteirinha IPASGO."""
    if not cart or cart.id_convenio != 6 or getattr(cart, "is_temporary", False):
        return
    if not (cart.carteirinha or "").strip():
        return
    try:
        from dependencies import get_effective_user_id
        from services.carteirinha_codigo_service import criar_jobs_validacao_codigo_beneficiario

        target_uid = cart.user_id or get_effective_user_id(user)
        criar_jobs_validacao_codigo_beneficiario(
            db=db,
            user_id=target_uid,
            carteirinha_ids=[cart.id],
            modo="validar_e_atualizar",
        )
    except ValueError as ve:
        print(f"[OP20 AUTO] Carteirinha {cart.id}: verificação não criada ({ve})")
    except Exception as e:
        print(f"[OP20 AUTO] Erro ao criar job de verificação da carteirinha {cart.id}: {e}")


def _parse_optional_date(val):
    if not val:
        return None
    from datetime import date as dt_date, datetime as dt_datetime
    if isinstance(val, dt_date):
        return val
    s = str(val).strip()
    if not s or s.lower() in ('none', 'null', 'nan'):
        return None
    try:
        return dt_datetime.strptime(s[:10], '%Y-%m-%d').date()
    except ValueError:
        try:
            return dt_datetime.strptime(s[:10], '%d/%m/%Y').date()
        except ValueError:
            raise HTTPException(status_code=400, detail=f"Data inválida: {val} (use AAAA-MM-DD)")


def _clean_cns(val):
    if val is None:
        return None
    digits = ''.join(ch for ch in str(val) if ch.isdigit())
    if not digits:
        return None
    if len(digits) != 15:
        raise HTTPException(status_code=400, detail="CNS deve conter 15 dígitos numéricos.")
    return digits


@router.post("", response_model=None)
@router.post("/", include_in_schema=False)
def create_carteirinha(item: dict = Body(...), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Create a new carteirinha"""
    if 'carteirinha' not in item:
        raise HTTPException(status_code=400, detail="Field 'carteirinha' is required")
    
    # Validate format
    validate_carteirinha_format(item['carteirinha'])
    
    # Check if already exists for this user or is unowned (legacy)
    # Migration 0110: quando o convênio é informado, a duplicidade é avaliada
    # dentro do mesmo convênio — mesma carteirinha em convênio distinto é item novo.
    existing_query = db.query(Carteirinha).filter(
        Carteirinha.carteirinha == item['carteirinha']
    ).filter(
        or_(Carteirinha.user_id == user.id, Carteirinha.user_id.is_(None))
    )
    if item.get('id_convenio'):
        existing_query = existing_query.filter(Carteirinha.id_convenio == item['id_convenio'])
    existing = existing_query.first()
    if existing:
        if not user.is_admin:
            if existing.user_id is None:
                # Claim ownership and update fields
                existing.user_id = user.id
                if 'paciente' in item: existing.paciente = item['paciente']
                if 'id_paciente' in item: existing.id_paciente = item['id_paciente']
                if 'codigo_beneficiario' in item: existing.codigo_beneficiario = item['codigo_beneficiario']
                if 'status' in item: existing.status = item['status']
                if 'cns' in item: existing.cns = _clean_cns(item.get('cns'))
                if 'validade_carteirinha' in item: existing.validade_carteirinha = _parse_optional_date(item.get('validade_carteirinha'))
                if item.get('id_convenio'): existing.id_convenio = item['id_convenio']
                db.commit()
                if existing.codigo_beneficiario:
                    try:
                        from services.guias_sync_service import backfill_carteirinha_em_guias
                        backfill_carteirinha_em_guias(
                            db, [(existing.id, existing.codigo_beneficiario, existing.user_id)]
                        )
                    except Exception as e:
                        print(f"Erro no backfill de guias da carteirinha {existing.id}: {e}")
                try:
                    from cache import cache
                    cache.invalidate_tenant(user.id)
                except Exception as e:
                    print(f"Error invalidating cache: {e}")
                _disparar_validacao_codigo_ipasgo(db, existing, user)
                db.refresh(existing)
                return existing
        raise HTTPException(status_code=400, detail=f"Carteirinha {item['carteirinha']} already exists")
    
    from dependencies import get_allowed_convenio_ids
    allowed_ids = get_allowed_convenio_ids(user)
    target_convenio = item.get('id_convenio') if item.get('id_convenio') else (allowed_ids[0] if allowed_ids else None)

    new_cart = Carteirinha(
        carteirinha=item['carteirinha'],
        paciente=item.get('paciente', ''),
        id_paciente=item.get('id_paciente'),
        codigo_beneficiario=item.get('codigo_beneficiario'),
        cid=item.get('cid'),
        cns=_clean_cns(item.get('cns')),
        validade_carteirinha=_parse_optional_date(item.get('validade_carteirinha')),
        status=item.get('status', 'ativo'),
        id_convenio=target_convenio,
        user_id=user.id
    )
    
    db.add(new_cart)
    db.commit()

    if new_cart.codigo_beneficiario:
        try:
            from services.guias_sync_service import backfill_carteirinha_em_guias
            backfill_carteirinha_em_guias(
                db, [(new_cart.id, new_cart.codigo_beneficiario, new_cart.user_id)]
            )
        except Exception as e:
            print(f"Erro no backfill de guias da carteirinha {new_cart.id}: {e}")

    try:
        from cache import cache
        cache.invalidate_tenant(user.id)
    except Exception as e:
        print(f"Error invalidating cache: {e}")
    _disparar_validacao_codigo_ipasgo(db, new_cart, user)
    db.refresh(new_cart)

    return new_cart

@router.put("/{carteirinha_id}")
def update_carteirinha(carteirinha_id: int, item: dict = Body(...), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    cart = db.query(Carteirinha).filter(Carteirinha.id == carteirinha_id).first()
    if not cart:
        raise HTTPException(status_code=404, detail="Carteirinha not found")
    
    if not user.is_admin:
        if cart.user_id is None:
            cart.user_id = user.id
        elif cart.user_id != user.id:
            raise HTTPException(status_code=403, detail="Esta carteirinha pertence a outro usuario.")
    
    if 'carteirinha' in item:
        validate_carteirinha_format(item['carteirinha'])
        cart.carteirinha = item['carteirinha']
    if 'paciente' in item:
        cart.paciente = item['paciente']
    if 'id_paciente' in item:
        cart.id_paciente = item['id_paciente']
    if 'codigo_beneficiario' in item:
        cart.codigo_beneficiario = item['codigo_beneficiario']
    if 'cid' in item:
        cart.cid = item['cid'] or None
    if 'cns' in item:
        cart.cns = _clean_cns(item.get('cns'))
    if 'validade_carteirinha' in item:
        cart.validade_carteirinha = _parse_optional_date(item.get('validade_carteirinha'))
    if 'id_convenio' in item and item['id_convenio']:
        novo_conv = int(item['id_convenio'])
        if novo_conv != cart.id_convenio:
            # mesma regra de permissão da listagem: sub-usuário não pode mover a
            # carteirinha para um convênio que não gerencia
            from dependencies import get_allowed_convenio_ids
            permitidos = get_allowed_convenio_ids(user)
            if permitidos and novo_conv not in permitidos:
                raise HTTPException(status_code=403, detail="Sem permissão para este convênio.")
        cart.id_convenio = novo_conv
    if 'status' in item:
        cart.status = item['status']

    db.commit()

    # Cadastrar/corrigir o codigo_beneficiario re-vincula guias importadas
    # antes do código existir (carteirinha_id NULL em base_guias)
    if 'codigo_beneficiario' in item and cart.codigo_beneficiario and cart.user_id:
        try:
            from services.guias_sync_service import backfill_carteirinha_em_guias
            res = backfill_carteirinha_em_guias(
                db, [(cart.id, cart.codigo_beneficiario, cart.user_id)]
            )
            if res.get("guias"):
                print(f"[BACKFILL] Carteirinha {cart.id}: {res['guias']} guia(s) re-vinculada(s)")
        except Exception as e:
            print(f"Erro no backfill de guias da carteirinha {cart.id}: {e}")

    try:
        from cache import cache
        cache.invalidate_tenant(user.id)
    except Exception as e:
        print(f"Error invalidating cache: {e}")
    if any(k in item for k in ("carteirinha", "codigo_beneficiario", "id_convenio", "paciente")):
        _disparar_validacao_codigo_ipasgo(db, cart, user)
    db.refresh(cart)
    return cart

@router.delete("/{carteirinha_id}")
def delete_carteirinha(carteirinha_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    cart = db.query(Carteirinha).filter(Carteirinha.id == carteirinha_id).first()
    if not cart:
        raise HTTPException(status_code=404, detail="Carteirinha not found")
    
    if not user.is_admin and cart.user_id != user.id:
        raise HTTPException(status_code=403, detail="Esta carteirinha pertence a outro usuario.")
        
    db.delete(cart)
    db.commit()
    try:
        from cache import cache
        cache.invalidate_tenant(user.id)
    except Exception as e:
        print(f"Error invalidating cache: {e}")
    return {"message": "Deleted successfully"}


@router.post("/validar-codigo-beneficiario")
def iniciar_validacao_codigo_beneficiario(
    payload: dict = Body(default={}),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """
    Dispara a OP20 (IPASGO) em chunks isolados ao `user_id` do usuário autenticado.
    """
    from dependencies import get_effective_user_id
    from services.carteirinha_codigo_service import criar_jobs_validacao_codigo_beneficiario

    target_uid = get_effective_user_id(user)
    carteirinha_ids = payload.get("carteirinha_ids") if isinstance(payload, dict) else None
    modo = (payload.get("modo") if isinstance(payload, dict) else None) or "validar_e_atualizar"
    apenas_sem_codigo = bool(payload.get("apenas_sem_codigo", False)) if isinstance(payload, dict) else False
    confirmar_pesquisar = bool(payload.get("confirmar_pesquisar", False)) if isinstance(payload, dict) else False

    try:
        res = criar_jobs_validacao_codigo_beneficiario(
            db=db,
            user_id=target_uid,
            carteirinha_ids=carteirinha_ids if isinstance(carteirinha_ids, list) else None,
            modo=modo,
            apenas_sem_codigo=apenas_sem_codigo,
            confirmar_pesquisar=confirmar_pesquisar,
        )
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))

    if res["total_carteirinhas"] == 0:
        raise HTTPException(
            status_code=400,
            detail="Nenhuma carteirinha do IPASGO encontrada para o seu usuário com os filtros selecionados.",
        )
    return res


@router.get("/codigo-beneficiario/auditoria")
def obter_auditoria_codigo_beneficiario(
    status: Optional[str] = None,
    apenas_divergentes: bool = False,
    job_id: Optional[int] = None,
    limit: int = 5000,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """
    Lista o histórico/auditoria de validação de CodigoBeneficiario do `user_id` atual.
    """
    from dependencies import get_effective_user_id
    from services.carteirinha_codigo_service import listar_auditoria_codigo_beneficiario, IPASGO_CONVENIO_ID

    target_uid = get_effective_user_id(user)
    itens = listar_auditoria_codigo_beneficiario(
        db=db,
        user_id=target_uid,
        status=status,
        apenas_divergentes=apenas_divergentes,
        job_id=job_id,
        limit=limit,
    )
    total_base = db.query(Carteirinha).filter(
        Carteirinha.user_id == target_uid,
        Carteirinha.id_convenio == IPASGO_CONVENIO_ID,
        Carteirinha.is_temporary == False,
    ).count()
    return {"data": itens, "total": len(itens), "total_carteirinhas_base": total_base}


@router.get("/codigo-beneficiario/duplicados")
def obter_duplicados_codigo_beneficiario(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """
    Retorna os grupos de carteirinhas do `user_id` atual (convênio IPASGO) que
    possuem o mesmo `codigo_beneficiario`.
    """
    from dependencies import get_effective_user_id
    from services.carteirinha_codigo_service import listar_duplicados_codigo_beneficiario

    target_uid = get_effective_user_id(user)
    grupos = listar_duplicados_codigo_beneficiario(db=db, user_id=target_uid)
    return {"data": grupos, "total_grupos": len(grupos)}


@router.post("/codigo-beneficiario/aplicar")
def aplicar_codigos_auditoria(
    payload: dict = Body(...),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """
    Aplica manualmente os códigos de beneficiário de linhas de auditoria selecionadas,
    estritamente para carteirinhas pertencentes ao `user_id` atual.
    """
    from dependencies import get_effective_user_id
    from services.carteirinha_codigo_service import aplicar_auditoria_codigo_beneficiario

    target_uid = get_effective_user_id(user)
    auditoria_ids = payload.get("auditoria_ids") if isinstance(payload, dict) else []
    if not isinstance(auditoria_ids, list) or not auditoria_ids:
        raise HTTPException(status_code=400, detail="Informe 'auditoria_ids' (lista de IDs da auditoria).")

    res = aplicar_auditoria_codigo_beneficiario(db=db, user_id=target_uid, auditoria_ids=auditoria_ids)
    return res

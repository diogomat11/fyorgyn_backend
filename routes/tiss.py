"""
routes/tiss.py — Endpoints da padronização TISS (plano E6.5).

  GET  /api/tiss/config                 → config_tiss_convenio (vigente + histórico)
  PUT  /api/tiss/config                 → upsert de vigência (admin; nova vigência,
                                            nunca sobrescreve vigente — princípio E5)
  GET  /api/tiss/lote/{numero}/validar  → checklist pré-lote (V1–V9)
  POST /api/tiss/lote/{numero}/xml       → gera XML TISS (adapter por versão; usa
                                            /api/tiss/lote/{n}/validar como gate)

Sempre com autenticação (`get_current_user`); admin para PUT. Read-only nas
validações; XML grava apenas arquivos em exports/ (disco), nunca no banco.
"""
from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from database import get_db
from dependencies import get_allowed_convenio_ids, get_current_user
from models import CboOcupacao, ConfigTissConvenio, Tabela38Glosa
from services.validacoes_pre_faturamento import validar_lote_tiss
from services.xml_tiss_service import gerar_xml_lote_tiss

router = APIRouter(prefix="/tiss", tags=["tiss"])


class ConfigTissIn(BaseModel):
    id_convenio: int
    versao_tiss: str
    versao_tuss: Optional[str] = None
    politica_guia: Optional[str] = None
    vigencia_inicio: date
    vigencia_fim: Optional[date] = None
    opcoes: Optional[dict] = None


@router.get("/config")
def listar_config(
    id_convenio: Optional[int] = None,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    allowed_ids = get_allowed_convenio_ids(current_user)  # [] = admin
    q = db.query(ConfigTissConvenio)
    if id_convenio:
        q = q.filter(ConfigTissConvenio.id_convenio == id_convenio)
    if allowed_ids:
        q = q.filter(ConfigTissConvenio.id_convenio.in_(allowed_ids))
    linhas = q.order_by(ConfigTissConvenio.id_convenio, ConfigTissConvenio.vigencia_inicio.desc()).all()

    vigentes = {}
    for l in linhas:
        vigentes.setdefault(l.id_convenio, l)  # primeira = vigência mais recente

    return [{
        "id": l.id,
        "id_convenio": l.id_convenio,
        "versao_tiss": l.versao_tiss,
        "versao_tuss": l.versao_tuss,
        "politica_guia": l.politica_guia,
        "opcoes": l.opcoes,
        "vigencia_inicio": l.vigencia_inicio,
        "vigencia_fim": l.vigencia_fim,
        "vigente": vigentes.get(l.id_convenio) is not None and vigentes[l.id_convenio].id == l.id,
    } for l in linhas]


@router.put("/config")
def upsert_config(
    body: ConfigTissIn,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    if not current_user.is_admin:
        raise HTTPException(403, "Somente admin altera a configuração TISS")
    if body.politica_guia and body.politica_guia not in (
        "INDIVIDUAL", "PACIENTE_DIA", "SENHA_DIA", "PROFISSIONAL_DIA"
    ):
        raise HTTPException(422, "politica_guia inválida (INDIVIDUAL/PACIENTE_DIA/SENHA_DIA/PROFISSIONAL_DIA)")

    existente = (
        db.query(ConfigTissConvenio)
        .filter(ConfigTissConvenio.id_convenio == body.id_convenio,
                ConfigTissConvenio.vigencia_inicio == body.vigencia_inicio)
        .first()
    )
    if existente:
        # atualiza a própria vigência (metadados); não muda vigencia_inicio
        existente.versao_tiss = body.versao_tiss
        existente.versao_tuss = body.versao_tuss
        existente.politica_guia = body.politica_guia
        existente.vigencia_fim = body.vigencia_fim
        existente.opcoes = body.opcoes
        db.commit()
        return {"id": existente.id, "atualizado": True}

    # nova vigência: a anterior (se houver) é encerrada no dia anterior (princípio:
    # versão por vigência, nunca sobrescreve histórico — decisão E5)
    anterior = (
        db.query(ConfigTissConvenio)
        .filter(ConfigTissConvenio.id_convenio == body.id_convenio,
                ConfigTissConvenio.vigencia_fim.is_(None))
        .order_by(ConfigTissConvenio.vigencia_inicio.desc())
        .first()
    )
    if anterior and body.vigencia_inicio <= anterior.vigencia_inicio:
        raise HTTPException(422, "vigencia_inicio deve ser posterior à vigência aberta existente")
    if anterior:
        from datetime import timedelta
        anterior.vigencia_fim = body.vigencia_inicio - timedelta(days=1)

    nova = ConfigTissConvenio(
        id_convenio=body.id_convenio,
        versao_tiss=body.versao_tiss,
        versao_tuss=body.versao_tuss,
        politica_guia=body.politica_guia,
        vigencia_inicio=body.vigencia_inicio,
        vigencia_fim=body.vigencia_fim,
        opcoes=body.opcoes,
    )
    db.add(nova)
    db.commit()
    return {"id": nova.id, "criado": True, "anterior_encerrada_em": anterior.vigencia_fim if anterior else None}


@router.get("/lote/{numero_lote}/validar")
def validar_lote(
    numero_lote: int,
    id_convenio: int = 6,
    cnes: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    allowed_ids = get_allowed_convenio_ids(current_user)  # [] = admin
    if allowed_ids and id_convenio not in allowed_ids:
        raise HTTPException(403, "Convênio não permitido para o usuário")
    return validar_lote_tiss(db, numero_lote, id_convenio, cnes=cnes)


@router.post("/lote/{numero_lote}/xml")
def gerar_xml(
    numero_lote: int,
    id_convenio: int = 6,
    cnes: Optional[str] = None,
    forcar: bool = False,   # ignora reprovações do checklist (gera para diagnóstico)
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    allowed_ids = get_allowed_convenio_ids(current_user)  # [] = admin
    if allowed_ids and id_convenio not in allowed_ids:
        raise HTTPException(403, "Convênio não permitido para o usuário")
    resultado = gerar_xml_lote_tiss(db, numero_lote, id_convenio, cnes=cnes,
                                    ignorar_validacoes=forcar)
    if not resultado.get("apto") and "erro" in resultado:
        raise HTTPException(422, resultado["erro"])
    return resultado


@router.get("/tabela38")
def listar_tabela38(
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    """Domínio versionado ANS Tabela 38 (motivos de glosa — migration 0126)."""
    itens = (
        db.query(Tabela38Glosa)
        .filter(Tabela38Glosa.ativo.is_(True))
        .order_by(Tabela38Glosa.codigo.asc())
        .all()
    )
    return [
        {
            "codigo": it.codigo,
            "descricao": it.descricao,
            "causa": it.causa,
            "acao_preventiva": it.acao_preventiva,
        }
        for it in itens
    ]


@router.get("/cbo")
def listar_cbo(
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    """Domínio CBO de ocupações da saúde (migration 0126 / seed E6)."""
    itens = (
        db.query(CboOcupacao)
        .filter(CboOcupacao.ativo.is_(True))
        .order_by(CboOcupacao.codigo.asc())
        .all()
    )
    return [
        {
            "codigo": it.codigo,
            "descricao": it.descricao,
        }
        for it in itens
    ]

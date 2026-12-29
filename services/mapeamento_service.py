"""Serviço único do de-para entre entidades externas (integradores) e entidades
canônicas do HUB, por tenant.

Plano: docs/plano_estrategia_mapeamento_integracoes.md §5 (D2/D5).

Regras de ouro (§5.5) enforceadas aqui:
1. Resolução de entidade externa em runtime SEMPRE por este serviço.
2. Nunca auto-create silencioso — desconhecido vira pendente na fila.
3. id_externo sempre TEXT; chaves universais têm precedência sobre nome.
4. Normalização única (services/normalizacao.py).
5. Binding manual (metodo='manual') é soberano — auto nunca sobrescreve.
6. Toda linha carrega snapshot (nome_externo/payload_externo).
7. Sync nunca trava por pendência (resolver retorna None e registra).
"""
from datetime import datetime, timezone
from typing import Optional

from fastapi import HTTPException
from sqlalchemy import func as sa_func
from sqlalchemy.orm import Session

from models import (
    AreaAtuacao,
    Carteirinha,
    Convenio,
    CorpoClinico,
    IntegracaoMapeamento,
    MotivoFalta,
    Procedimento,
    Unidade,
)
from services.normalizacao import normalizar_digits, normalizar_texto

ENTIDADES = ("convenio", "procedimento", "area", "unidade", "profissional", "paciente", "motivo_falta")

# entidade -> (modelo canônico, campo PK)
_MAPA_CANONICO = {
    "convenio": (Convenio, "id_convenio"),
    "procedimento": (Procedimento, "id_procedimento"),
    "area": (AreaAtuacao, "id_area"),
    "unidade": (Unidade, "id"),
    "profissional": (CorpoClinico, "id"),
    "paciente": (Carteirinha, "id"),
    "motivo_falta": (MotivoFalta, "id"),
}


# ── Helpers internos ─────────────────────────────────────────────────────────

def _validar_entidade(entidade: str) -> None:
    if entidade not in ENTIDADES:
        raise HTTPException(
            status_code=400,
            detail=f"Entidade inválida: '{entidade}'. Use: {', '.join(ENTIDADES)}."
        )


def _buscar_por_chave(db: Session, user_id: int, id_integrador: int, entidade: str,
                      id_externo: str) -> Optional[IntegracaoMapeamento]:
    return db.query(IntegracaoMapeamento).filter(
        IntegracaoMapeamento.user_id == user_id,
        IntegracaoMapeamento.id_integrador == id_integrador,
        IntegracaoMapeamento.entidade == entidade,
        IntegracaoMapeamento.id_externo == id_externo,
    ).first()


def _upsert(db: Session, user_id: int, id_integrador: int, entidade: str, id_externo: str,
            nome_externo: Optional[str] = None, id_canonico: Optional[int] = None,
            metodo: Optional[str] = None, status: str = "pendente",
            payload_externo: Optional[dict] = None, observacao: Optional[str] = None,
            validar_canonico: bool = True) -> IntegracaoMapeamento:
    """Cria/atualiza o binding respeitando a soberania do vínculo manual (§5.5.5)."""
    row = _buscar_por_chave(db, user_id, id_integrador, entidade, id_externo)
    if row is None:
        row = IntegracaoMapeamento(
            user_id=user_id, id_integrador=id_integrador, entidade=entidade,
            id_externo=id_externo, nome_externo=nome_externo, payload_externo=payload_externo,
            id_canonico=id_canonico, metodo=metodo, status=status, observacao=observacao,
        )
        if status == "ativo":
            row.vinculado_em = datetime.now(timezone.utc)
        db.add(row)
        db.flush()
        return row

    # Snapshot: reflete o nome visto mais recentemente no portal (auditoria do
    # payload original fica em payload_externo); NUNCA altera vínculo/metodo.
    if nome_externo and row.nome_externo != nome_externo:
        row.nome_externo = nome_externo
    if payload_externo and not row.payload_externo:
        row.payload_externo = payload_externo

    # Binding manual ativo é soberano — nada sobrescreve
    if row.status == "ativo" and row.metodo == "manual":
        return row

    if id_canonico is not None:
        if validar_canonico:
            _exigir_canonico_existe(db, entidade, id_canonico)
        row.id_canonico = id_canonico
        row.metodo = metodo
        row.status = "ativo"
        row.vinculado_em = datetime.now(timezone.utc)
        row.observacao = observacao or row.observacao
    elif status == "inativo":
        row.status = "inativo"
    elif status == "conflito":
        row.status = "conflito"
        row.observacao = observacao or row.observacao
    elif status == "pendente" and row.status == "pendente":
        # permanece pendente; snapshot atualizado acima
        pass
    db.flush()
    return row


def _exigir_canonico_existe(db: Session, entidade: str, id_canonico: int):
    modelo, campo = _MAPA_CANONICO[entidade]
    obj = db.query(modelo).filter(getattr(modelo, campo) == id_canonico).first()
    if obj is None:
        raise HTTPException(
            status_code=400,
            detail=f"{entidade} canônico id={id_canonico} não existe no HUB."
        )
    return obj


# ── Auto-match determinístico (§5.3) ────────────────────────────────────────

def _auto_match(db: Session, user_id: int, entidade: str, id_externo: str,
                nome_externo: Optional[str], ctx: dict):
    """Retorna (match|None, conflito: bool). match = {id_canonico, metodo}."""
    nome_norm = normalizar_texto(nome_externo)

    if entidade == "convenio":
        ans = (ctx or {}).get("registro_ans")
        if ans:
            hits = db.query(Convenio).filter(Convenio.registro_ans == str(ans).strip()).all()
            if len(hits) == 1:
                return ({"id_canonico": hits[0].id_convenio, "metodo": "exato"}, False)
            if len(hits) > 1:
                return (None, True)
        if nome_norm:
            hits = [c for c in db.query(Convenio).all() if normalizar_texto(c.nome) == nome_norm]
            if len(hits) == 1:
                return ({"id_canonico": hits[0].id_convenio, "metodo": "auto"}, False)
            if len(hits) > 1:
                return (None, True)
        return (None, False)

    if entidade == "unidade":
        # 1. adoção por mesmo id_unidade do tenant (paridade com cadastro atual)
        try:
            id_unidade_ext = int(id_externo)
        except (TypeError, ValueError):
            id_unidade_ext = None
        if id_unidade_ext is not None:
            hit = db.query(Unidade).filter(
                Unidade.user_id == user_id, Unidade.id_unidade == id_unidade_ext
            ).first()
            if hit:
                return ({"id_canonico": hit.id, "metodo": "exato"}, False)
        if nome_norm:
            hits = [u for u in db.query(Unidade).filter(Unidade.user_id == user_id).all()
                    if normalizar_texto(u.nome) == nome_norm]
            if len(hits) == 1:
                return ({"id_canonico": hits[0].id, "metodo": "auto"}, False)
            if len(hits) > 1:
                return (None, True)
        return (None, False)

    if entidade == "area":
        cbo = (ctx or {}).get("cbo")
        if cbo:
            hits = db.query(AreaAtuacao).filter(AreaAtuacao.cbo == str(cbo).strip()).all()
            if len(hits) == 1:
                return ({"id_canonico": hits[0].id_area, "metodo": "exato"}, False)
        abrev = normalizar_texto((ctx or {}).get("abrev"))
        if abrev:
            hits = [a for a in db.query(AreaAtuacao).all()
                    if normalizar_texto(a.abrev) == abrev]
            if len(hits) == 1:
                return ({"id_canonico": hits[0].id_area, "metodo": "exato"}, False)
        if nome_norm:
            hits = [a for a in db.query(AreaAtuacao).all()
                    if normalizar_texto(a.nome) == nome_norm]
            if len(hits) == 1:
                return ({"id_canonico": hits[0].id_area, "metodo": "auto"}, False)
            if len(hits) > 1:
                return (None, True)
        return (None, False)

    if entidade == "procedimento":
        id_convenio = (ctx or {}).get("id_convenio")
        codigo = (ctx or {}).get("codigo_tiss")
        if codigo:
            q = db.query(Procedimento).filter(Procedimento.codigo_procedimento == str(codigo).strip())
            if id_convenio:
                q = q.filter(Procedimento.id_convenio == id_convenio)
            hits = q.all()
            prior = [p for p in hits if p.user_id == user_id]
            hits = prior or hits
            if len(hits) == 1:
                return ({"id_canonico": hits[0].id_procedimento, "metodo": "exato"}, False)
        if nome_norm and id_convenio:
            candidatos = db.query(Procedimento).filter(Procedimento.id_convenio == id_convenio).all()
            # prioridade: catálogo do tenant (D4) — fallback legado compartilhado (user_id NULL)
            hits = [p for p in candidatos if p.user_id == user_id and normalizar_texto(p.nome) == nome_norm]
            if not hits:
                hits = [p for p in candidatos if p.user_id is None and normalizar_texto(p.nome) == nome_norm]
            if len(hits) == 1:
                return ({"id_canonico": hits[0].id_procedimento, "metodo": "auto"}, False)
            if len(hits) > 1:
                return (None, True)
        return (None, False)

    if entidade == "profissional":
        conselho = (ctx or {}).get("conselho")
        registro = (ctx or {}).get("registro")
        uf = (ctx or {}).get("uf")
        cpf = normalizar_digits((ctx or {}).get("cpf"))
        base_q = db.query(CorpoClinico).filter(CorpoClinico.user_id == user_id)
        if conselho and registro:
            hits = base_q.filter(
                CorpoClinico.conselho == str(conselho).strip(),
                CorpoClinico.registro == str(registro).strip(),
                CorpoClinico.UF == (str(uf).strip().upper() if uf else CorpoClinico.UF),
            ).all()
            if len(hits) == 1:
                return ({"id_canonico": hits[0].id, "metodo": "exato"}, False)
        if cpf:
            hits = [p for p in base_q.all() if normalizar_digits(p.cpf) == cpf]
            if len(hits) == 1:
                return ({"id_canonico": hits[0].id, "metodo": "exato"}, False)
        if nome_norm:
            hits = [p for p in base_q.all() if normalizar_texto(p.nome) == nome_norm]
            if len(hits) == 1:
                return ({"id_canonico": hits[0].id, "metodo": "auto"}, False)
            if len(hits) > 1:
                return (None, True)
        return (None, False)

    if entidade == "paciente":
        hit_q = db.query(Carteirinha).filter(
            Carteirinha.user_id == user_id,
            Carteirinha.id_paciente == str(id_externo).strip(),
        )
        hits = hit_q.all()
        if len(hits) == 1:
            return ({"id_canonico": hits[0].id, "metodo": "exato"}, False)
        if len(hits) > 1:
            return (None, True)
        return (None, False)

    if entidade == "motivo_falta":
        # D-E4 (plano Evoluir): auto-match por descrição normalizada no tenant.
        # Só motivo ATIVO casa — motivo inativo nunca entra automaticamente.
        if nome_norm:
            hits = [m for m in db.query(MotivoFalta).filter(MotivoFalta.user_id == user_id).all()
                    if normalizar_texto(m.descricao) == nome_norm
                    and (m.status or "Ativo") == "Ativo"]
            if len(hits) == 1:
                return ({"id_canonico": hits[0].id, "metodo": "auto"}, False)
            if len(hits) > 1:
                return (None, True)
        return (None, False)

    return (None, False)


# ── API pública (contrato §5.1) ─────────────────────────────────────────────

def resolver(db: Session, user_id: int, id_integrador: int, entidade: str, id_externo,
             nome_externo: Optional[str] = None, contexto: Optional[dict] = None,
             registrar_pendente: bool = True) -> Optional[IntegracaoMapeamento]:
    """Resolve (e auto-vincula quando determinístico) a entidade externa do tenant.

    Retorna o binding ATIVO, ou None (registrando pendente/conflito) — nunca trava o sync."""
    _validar_entidade(entidade)
    id_ext = str(id_externo).strip() if id_externo is not None else None
    if not id_ext:
        return None

    row = db.query(IntegracaoMapeamento).filter(
        IntegracaoMapeamento.user_id == user_id,
        IntegracaoMapeamento.id_integrador == id_integrador,
        IntegracaoMapeamento.entidade == entidade,
        IntegracaoMapeamento.id_externo == id_ext,
        IntegracaoMapeamento.status == "ativo",
    ).first()
    if row:
        # snapshot do nome sempre fresco (QA-04) — nunca altera vínculo/metodo
        if nome_externo and row.nome_externo != nome_externo:
            row.nome_externo = nome_externo
            db.commit()
        return row

    match, conflito = _auto_match(db, user_id, entidade, id_ext, nome_externo, contexto or {})
    if match:
        return _upsert(db, user_id, id_integrador, entidade, id_ext,
                       nome_externo=nome_externo, id_canonico=match["id_canonico"],
                       metodo=match["metodo"], status="ativo")
    if conflito:
        _upsert(db, user_id, id_integrador, entidade, id_ext,
                nome_externo=nome_externo, status="conflito",
                observacao="Match ambíguo — mais de um candidato com o mesmo texto normalizado.")
        return None
    if registrar_pendente:
        _upsert(db, user_id, id_integrador, entidade, id_ext,
                nome_externo=nome_externo, status="pendente")
    return None


def resolver_externo(db: Session, user_id: int, id_integrador: int, entidade: str,
                     id_externo, nome_externo: Optional[str] = None) -> Optional[int]:
    """Resolve id_externo → id_canonico para AÇÕES de escrita no portal (D-E4, plano Evoluir).

    Diferença do resolver(): chamado ANTES do POST — sem vínculo ativo devolve None
    e o chamador converte em 422 orientado (fila do de-para). Na 1ª ocorrência
    registra pendente pela mesma fila do resolver()."""
    _validar_entidade(entidade)
    row = resolver(db, user_id, id_integrador, entidade, id_externo,
                   nome_externo=nome_externo, registrar_pendente=True)
    if row is None or row.status != "ativo":
        return None
    return row.id_canonico


def id_externo_do_canonico(db: Session, user_id: int, id_integrador: int, entidade: str,
                           id_canonico) -> Optional[str]:
    """Direção REVERSA (canônico → id_externo) para montar params de escrita (E-22/D-E4).

    A falta no Evoluir pede o UUID do portal; o hub conhece o motivo canônico
    (motivos_faltas.id) — o vínculo ativo do de-para dá o id_externo. None = sem
    vínculo ativo (o chamador converte em 422 orientado para a fila)."""
    _validar_entidade(entidade)
    row = db.query(IntegracaoMapeamento).filter(
        IntegracaoMapeamento.user_id == user_id,
        IntegracaoMapeamento.id_integrador == id_integrador,
        IntegracaoMapeamento.entidade == entidade,
        IntegracaoMapeamento.id_canonico == id_canonico,
        IntegracaoMapeamento.status == "ativo",
    ).first()
    return row.id_externo if row else None


def vincular(db: Session, id_mapeamento: int, id_canonico: int, metodo: str = "manual",
             observacao: Optional[str] = None) -> IntegracaoMapeamento:
    """Vincula o binding a uma entidade canônica existente (humano decide — fila de revisão)."""
    row = db.query(IntegracaoMapeamento).filter(IntegracaoMapeamento.id == id_mapeamento).first()
    if not row:
        raise HTTPException(status_code=404, detail="Mapeamento não encontrado.")
    _validar_entidade(row.entidade)
    _exigir_canonico_existe(db, row.entidade, id_canonico)
    row.id_canonico = id_canonico
    row.metodo = metodo
    row.status = "ativo"
    row.vinculado_em = datetime.now(timezone.utc)
    if observacao:
        row.observacao = observacao
    db.commit()
    db.refresh(row)
    return row


def criar_e_vincular(db: Session, id_mapeamento: int, nome: str,
                     extra: Optional[dict] = None) -> IntegracaoMapeamento:
    """Cria a entidade canônica a partir dos dados do portal e vincula (ação da fila de revisão)."""
    row = db.query(IntegracaoMapeamento).filter(IntegracaoMapeamento.id == id_mapeamento).first()
    if not row:
        raise HTTPException(status_code=404, detail="Mapeamento não encontrado.")
    _validar_entidade(row.entidade)
    extra = extra or {}
    nome = (nome or "").strip()
    if not nome:
        raise HTTPException(status_code=400, detail="Nome é obrigatório para criar a entidade.")

    entidade = row.entidade
    if entidade == "paciente":
        raise HTTPException(
            status_code=400,
            detail="Paciente não é criado por aqui — use o fluxo de carteirinhas."
        )
    if entidade == "motivo_falta":
        raise HTTPException(
            status_code=400,
            detail="Motivo de falta não é criado por aqui — cadastre o motivo em motivos_faltas e vincule na fila."
        )
    if entidade == "convenio":
        obj = Convenio(nome=nome, registro_ans=(extra.get("registro_ans") or None))
    elif entidade == "area":
        obj = AreaAtuacao(nome=nome, abrev=(extra.get("abrev") or None),
                          cbo=(extra.get("cbo") or None))
    elif entidade == "unidade":
        try:
            id_unidade_ext = int(row.id_externo)
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail="id_externo da unidade precisa ser numérico.")
        obj = Unidade(id_unidade=id_unidade_ext, nome=nome, user_id=row.user_id, status="Ativo")
    elif entidade == "procedimento":
        obj = Procedimento(nome=nome, id_convenio=(extra.get("id_convenio") or None),
                           codigo_procedimento=(extra.get("codigo_tiss") or None),
                           user_id=row.user_id)  # catálogo próprio do tenant (D4/0136)
    elif entidade == "profissional":
        obj = CorpoClinico(nome=nome, user_id=row.user_id, area=extra.get("area") or "")
    else:  # defensive
        raise HTTPException(status_code=400, detail=f"Entidade '{entidade}' sem suporte para criação.")

    db.add(obj)
    db.flush()
    row.id_canonico = obj.id if hasattr(obj, "id") else getattr(obj, _MAPA_CANONICO[entidade][1])
    row.metodo = "manual"
    row.status = "ativo"
    row.vinculado_em = datetime.now(timezone.utc)
    row.observacao = extra.get("observacao") or row.observacao
    db.commit()
    db.refresh(row)
    return row


def ignorar(db: Session, id_mapeamento: int, observacao: Optional[str] = None) -> IntegracaoMapeamento:
    """Marca o binding como inativo (fora da fila de revisão, sem vínculo)."""
    row = db.query(IntegracaoMapeamento).filter(IntegracaoMapeamento.id == id_mapeamento).first()
    if not row:
        raise HTTPException(status_code=404, detail="Mapeamento não encontrado.")
    row.status = "inativo"
    row.observacao = observacao or row.observacao or "Ignorado na fila de revisão."
    db.commit()
    db.refresh(row)
    return row


def listar_pendentes(db: Session, user_id: Optional[int] = None,
                     id_integrador: Optional[int] = None,
                     entidade: Optional[str] = None,
                     apenas_abertos: bool = True) -> list:
    q = db.query(IntegracaoMapeamento)
    if user_id is not None:
        q = q.filter(IntegracaoMapeamento.user_id == user_id)
    if id_integrador is not None:
        q = q.filter(IntegracaoMapeamento.id_integrador == id_integrador)
    if entidade:
        _validar_entidade(entidade)
        q = q.filter(IntegracaoMapeamento.entidade == entidade)
    if apenas_abertos:
        q = q.filter(IntegracaoMapeamento.status.in_(["pendente", "conflito"]))
    return q.order_by(IntegracaoMapeamento.entidade, IntegracaoMapeamento.criado_em).all()


def sugestoes(db: Session, mapeamento: IntegracaoMapeamento, limite: int = 10) -> list:
    """Candidatos para vincular: exato normalizado primeiro, depois trigram (§D5 — sugestão nunca auto-bind)."""
    entidade = mapeamento.entidade
    nome = mapeamento.nome_externo or ""
    nome_norm = normalizar_texto(nome)
    resultado: list = []
    vistos: set = set()

    def _add(tipo, _id, _nome, detalhe):
        if _id not in vistos:
            vistos.add(_id)
            resultado.append({"tipo": tipo, "id": _id, "nome": _nome, "detalhe": detalhe})

    if entidade == "convenio":
        candidatos = db.query(Convenio).all()
        for c in candidatos:
            if nome_norm and normalizar_texto(c.nome) == nome_norm:
                _add("canonico_existente", c.id_convenio, c.nome, "Nome normalizado exato")
        _add_trgm(db, mapeamento, resultado, _add, nome, limite)
    elif entidade == "unidade":
        candidatos = db.query(Unidade).filter(Unidade.user_id == mapeamento.user_id).all()
        for u in candidatos:
            if nome_norm and normalizar_texto(u.nome) == nome_norm:
                _add("canonico_existente", u.id, u.nome, "Nome normalizado exato (mesmo tenant)")
        _add_trgm(db, mapeamento, resultado, _add, nome, limite)
    elif entidade == "area":
        candidatos = db.query(AreaAtuacao).all()
        for a in candidatos:
            if nome_norm and normalizar_texto(a.nome) == nome_norm:
                _add("canonico_existente", a.id_area, a.nome, "Nome normalizado exato")
            elif mapeamento.payload_externo and normalizar_texto(
                    (mapeamento.payload_externo or {}).get("abrev")) == normalizar_texto(a.abrev) and a.abrev:
                _add("canonico_existente", a.id_area, a.nome, f"Abreviação igual ({a.abrev})")
        _add_trgm(db, mapeamento, resultado, _add, nome, limite)
    elif entidade == "procedimento":
        q = db.query(Procedimento)
        # escopo: convenio quando presente no snapshot do item
        id_convenio = (mapeamento.payload_externo or {}).get("id_convenio")
        if id_convenio:
            q = q.filter(Procedimento.id_convenio == id_convenio)
        candidatos = q.all()
        for p in candidatos:
            if nome_norm and normalizar_texto(p.nome) == nome_norm:
                _add("canonico_existente", p.id_procedimento, p.nome, "Nome normalizado exato")
        _add_trgm(db, mapeamento, resultado, _add, nome, limite)
    elif entidade == "profissional":
        candidatos = db.query(CorpoClinico).filter(CorpoClinico.user_id == mapeamento.user_id).all()
        for p in candidatos:
            if nome_norm and normalizar_texto(p.nome) == nome_norm:
                _add("canonico_existente", p.id, p.nome, "Nome normalizado exato (mesmo tenant)")
        _add_trgm(db, mapeamento, resultado, _add, nome, limite)
    elif entidade == "paciente":
        candidatos = db.query(Carteirinha).filter(Carteirinha.user_id == mapeamento.user_id).all()
        for c in candidatos:
            if nome_norm and normalizar_texto(c.paciente) == nome_norm:
                _add("canonico_existente", c.id, f"{c.paciente} ({c.carteirinha})", "Nome normalizado exato")
        _add_trgm(db, mapeamento, resultado, _add, nome, limite)
    elif entidade == "motivo_falta":
        candidatos = db.query(MotivoFalta).filter(MotivoFalta.user_id == mapeamento.user_id).all()
        for m in candidatos:
            if nome_norm and normalizar_texto(m.descricao) == nome_norm:
                _add("canonico_existente", m.id, m.descricao, "Nome normalizado exato (mesmo tenant)")
        _add_trgm(db, mapeamento, resultado, _add, nome, limite)

    if len(resultado) < limite and nome_norm and entidade not in ("paciente", "motivo_falta"):
        _add("criar_novo", 0, nome, "Criar entidade canônica com este nome")
    return resultado[:limite]


def _add_trgm(db: Session, mapeamento: IntegracaoMapeamento, resultado, add_fn, nome, limite):
    """Ordena por similaridade trigram (pg_trgm) e adiciona os melhores ainda não vistos."""
    if not nome or len(resultado) >= limite:
        return
    entidade = mapeamento.entidade
    if entidade == "convenio":
        sql = "SELECT id_convenio, nome, similarity(nome, :n) AS sim FROM convenios"
        params = {"n": nome}
    elif entidade == "unidade":
        sql = "SELECT id, nome, similarity(nome, :n) AS sim FROM unidades WHERE user_id = :u"
        params = {"n": nome, "u": mapeamento.user_id}
    elif entidade == "area":
        sql = "SELECT id_area, nome, similarity(nome, :n) AS sim FROM areas_atuacao"
        params = {"n": nome}
    elif entidade == "procedimento":
        id_convenio = (mapeamento.payload_externo or {}).get("id_convenio")
        sql = "SELECT id_procedimento, nome, similarity(nome, :n) AS sim FROM procedimentos"
        params = {"n": nome}
        if id_convenio:
            sql += " WHERE id_convenio = :c"
            params["c"] = id_convenio
    elif entidade == "profissional":
        sql = "SELECT id, nome, similarity(nome, :n) AS sim FROM corpo_clinico WHERE user_id = :u"
        params = {"n": nome, "u": mapeamento.user_id}
    elif entidade == "paciente":
        sql = ("SELECT id, paciente AS nome, similarity(paciente, :n) AS sim "
               "FROM carteirinhas WHERE user_id = :u")
        params = {"n": nome, "u": mapeamento.user_id}
    else:
        return
    from sqlalchemy import text as sa_text
    try:
        rows = db.execute(sa_text(sql + " ORDER BY sim DESC LIMIT :l"),
                          {**params, "l": limite}).fetchall()
    except Exception:
        return
    for _id, _nome, _sim in rows:
        if len(resultado) >= limite:
            break
        if _sim and float(_sim) >= 0.30:
            add_fn("canonico_existente", _id, _nome, f"Similaridade {int(float(_sim) * 100)}%")


def importar_itens_catalogo(db: Session, user_id: int, id_integrador: int, itens: list) -> dict:
    """Estágio 1+2 do pipeline (D5): registra o catálogo do portal e tenta auto-match.

    Cada item: {entidade, id_externo, nome_externo, payload?, contexto?}.
    Nunca trava: item inválido é contado em 'ignorados'."""
    contagem = {"total": 0, "auto": 0, "exato": 0, "existentes": 0,
                "pendentes": 0, "conflitos": 0, "ignorados": 0}
    for item in itens or []:
        if not isinstance(item, dict):
            contagem["ignorados"] += 1
            continue
        entidade = (item.get("entidade") or "").strip().lower()
        id_externo = item.get("id_externo")
        if entidade not in ENTIDADES or id_externo in (None, ""):
            contagem["ignorados"] += 1
            continue
        contagem["total"] += 1
        row = _buscar_por_chave(db, user_id, id_integrador, entidade, str(id_externo).strip())
        if row and row.status == "ativo":
            contagem["existentes"] += 1
            continue
        resolved = resolver(db, user_id, id_integrador, entidade, id_externo,
                            nome_externo=item.get("nome_externo"),
                            contexto={**(item.get("payload") or {}), **(item.get("contexto") or {})},
                            registrar_pendente=True)
        if resolved is not None:
            contagem[resolved.metodo or "auto"] += 1
        else:
            atual = _buscar_por_chave(db, user_id, id_integrador, entidade, str(id_externo).strip())
            if atual is not None and atual.status == "conflito":
                contagem["conflitos"] += 1
            else:
                contagem["pendentes"] += 1
    db.commit()
    return contagem


def get_user_integrador_config(db: Session, user_id: int, id_integrador: int) -> dict:
    """Config de comportamento por tenant×integrador (D6). Default {}."""
    from models import UserIntegrador
    row = db.query(UserIntegrador).filter(
        UserIntegrador.user_id == user_id,
        UserIntegrador.id_integrador == id_integrador,
    ).first()
    return dict(row.config or {}) if row else {}


def unidades_permitidas(db: Session, user_id: int, id_integrador: int):
    """Lista de id_externo de unidades permitidas (D6); None = sem restrição configurada."""
    cfg = get_user_integrador_config(db, user_id, id_integrador)
    permitidas = cfg.get("unidades_permitidas")
    if permitidas in (None, [], ""):
        return None
    return {str(u) for u in permitidas}


def reconciliar(db: Session, user_id: Optional[int] = None, id_integrador: Optional[int] = None,
                entidade: Optional[str] = None) -> dict:
    """Reprocessa placeholders de agendamentos com bindings agora ativos (§5.4.3).

    user_id/id_integrador opcionais (admin console): None = todos os tenants/integradores.
    Fase 1: convenio (placeholder id_convenio IS NULL + nome_convenio do portal)."""
    from models import Agendamento
    if entidade and entidade != "convenio":
        raise HTTPException(status_code=400, detail="Fase 1 reconcilia apenas 'convenio'.")

    qm = db.query(IntegracaoMapeamento).filter(
        IntegracaoMapeamento.entidade == "convenio",
        IntegracaoMapeamento.status == "ativo",
    )
    if id_integrador is not None:
        qm = qm.filter(IntegracaoMapeamento.id_integrador == id_integrador)
    if user_id is not None:
        qm = qm.filter(IntegracaoMapeamento.user_id == user_id)
    bindings = {}
    for m in qm.all():
        key = normalizar_texto(m.nome_externo)
        if key:
            bindings[(m.user_id, key)] = m.id_canonico

    qa = db.query(Agendamento).filter(
        Agendamento.id_convenio.is_(None),
        Agendamento.nome_convenio.isnot(None),
    )
    if user_id is not None:
        qa = qa.filter(Agendamento.user_id == user_id)
    placeholders = qa.all()
    reconciliados = 0
    for ag in placeholders:
        alvo = bindings.get((ag.user_id, normalizar_texto(ag.nome_convenio)))
        if alvo is not None:
            ag.id_convenio = int(alvo)
            reconciliados += 1
    db.commit()
    return {"reconciliados": reconciliados, "placeholders_restantes": len(placeholders) - reconciliados}

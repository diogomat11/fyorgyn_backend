"""E-11 (plano_evoluir_implantacao_ops.md §5) — motivo_falta no de-para.

Cobre: entidade válida no catálogo, auto-match por descrição normalizada no
tenant (só Ativo; conflito com homônimos), resolver_externo (ativo → id_canonico;
sem vínculo → None com pendente registrado), criar_e_vincular → 400 e
importar_itens_catalogo com item motivo_falta → fila pendente.
Padrão da suíte: lógica pura com db stub (make_db), sem rede/banco real.
"""
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException

from models import IntegracaoMapeamento, MotivoFalta
from services import mapeamento_service as ms


def make_db(mapping=None):
    """db stub: db.query(Model) devolve mock com all/first configurados."""
    mapping = mapping or {}

    def query(q):
        cfg = mapping.get(getattr(q, "class_", None) or q, {})
        m = MagicMock()
        m.filter.return_value.all.return_value = cfg.get("all", [])
        m.filter.return_value.first.return_value = cfg.get("first")
        m.all.return_value = cfg.get("all", [])
        return m

    db = MagicMock()
    db.query.side_effect = query
    return db


def _motivo(id_, descricao, status="Ativo"):
    return SimpleNamespace(id=id_, descricao=descricao, status=status, user_id=14)


# ── entidade no catálogo ─────────────────────────────────────────────────────

def test_motivo_falta_entidade_valida():
    assert "motivo_falta" in ms.ENTIDADES
    ms._validar_entidade("motivo_falta")  # não levanta
    modelo, campo = ms._MAPA_CANONICO["motivo_falta"]
    assert modelo is MotivoFalta and campo == "id"
    with pytest.raises(HTTPException) as e:
        ms._validar_entidade("motivo")
    assert e.value.status_code == 400


# ── auto-match por nome ──────────────────────────────────────────────────────

def test_auto_match_motivo_por_nome_normalizado():
    db = make_db({MotivoFalta: {"all": [_motivo(7, "Falta do terapeuta/ não aceitou substituição")]}})
    match, conflito = ms._auto_match(db, 14, "motivo_falta", "uuid-x",
                                     "Falta Do Terapeuta/ Não Aceitou Substituição", {})
    assert conflito is False and match == {"id_canonico": 7, "metodo": "auto"}


def test_auto_match_motivo_inativo_nao_casa():
    db = make_db({MotivoFalta: {"all": [_motivo(7, "Escolar", status="Inativo")]}})
    match, conflito = ms._auto_match(db, 14, "motivo_falta", "uuid-x", "Escolar", {})
    assert match is None and conflito is False


def test_auto_match_motivo_homônimo_vira_conflito():
    db = make_db({MotivoFalta: {"all": [_motivo(1, "Escolar"), _motivo(2, "ESCOLAR")]}})
    match, conflito = ms._auto_match(db, 14, "motivo_falta", "uuid-x", "Escolar", {})
    assert match is None and conflito is True


# ── resolver_externo ─────────────────────────────────────────────────────────

def test_resolver_externo_ativo_devolve_id():
    ativo = SimpleNamespace(id_canonico=7, status="ativo", metodo="manual")
    db = make_db({IntegracaoMapeamento: {"first": ativo}})
    assert ms.resolver_externo(db, 14, 100, "motivo_falta", "uuid-x") == 7


def test_resolver_externo_sem_vinculo_devolve_none_e_registra_pendente():
    db = make_db({})  # sem binding e sem motivo no hub
    assert ms.resolver_externo(db, 14, 100, "motivo_falta", "uuid-x") is None
    # pendente registrado na fila (upsert add)
    adicionado = [c.args[0] for c in db.add.call_args_list
                  if isinstance(c.args[0], IntegracaoMapeamento)]
    assert len(adicionado) == 1 and adicionado[0].status == "pendente"


# ── criar_e_vincular → 400 (D-E4: motivo nunca nasce pelo de-para) ──────────

def test_criar_e_vincular_motivo_falta_400():
    row = SimpleNamespace(id=1, entidade="motivo_falta", user_id=14, id_externo="uuid-x")
    db = make_db({IntegracaoMapeamento: {"first": row}})
    with pytest.raises(HTTPException) as e:
        ms.criar_e_vincular(db, 1, "Atestado")
    assert e.value.status_code == 400


# ── importar_itens_catalogo com motivo_falta ────────────────────────────────

def test_importar_item_motivo_falta_vai_para_fila():
    alvo = _motivo(7, "Atestado")
    db = make_db({MotivoFalta: {"all": [alvo], "first": alvo}})
    contagem = ms.importar_itens_catalogo(db, 14, 100, [
        {"entidade": "motivo_falta", "id_externo": "74790d5e-8ec8-4f95-8718-ac83268e88c1",
         "nome_externo": "Atestado", "payload": {"contabilizar": False}},
    ])
    assert contagem["total"] == 1 and contagem["auto"] == 1 and contagem["pendentes"] == 0


# ── id_externo_do_canonico (direção reversa — E-22/D-E4) ────────────────────

def test_id_externo_do_canonico_ativo_devolve_uuid():
    vinculo = SimpleNamespace(id_externo="74790d5e-8ec8-4f95-8718-ac83268e88c1")
    db = make_db({IntegracaoMapeamento: {"first": vinculo}})
    assert ms.id_externo_do_canonico(db, 14, 100, "motivo_falta", 7) == vinculo.id_externo


def test_id_externo_do_canonico_sem_vinculo_devolve_none():
    db = make_db({IntegracaoMapeamento: {"first": None}})
    assert ms.id_externo_do_canonico(db, 14, 100, "motivo_falta", 7) is None


def test_id_externo_do_canonico_entidade_invalida_400():
    with pytest.raises(HTTPException) as e:
        ms.id_externo_do_canonico(make_db(), 14, 100, "motivo", 7)
    assert e.value.status_code == 400

"""Correção 28/12 (diretriz do PO) — convênio ausente no de-para = SEMPRE pendente.

O fallback que inferia o convênio pelas carteirinhas do paciente foi REMOVIDO do
_sync_evoluir_op9: ele carimbava IPASGO (conv 6) em pacientes de outros planos e
apagava o nome do plano do portal (casos Kelman Gama / Pacheco Bessa). Aqui:
plano pendente → id_convenio None + nome do portal PRESERVADO; item sem plano →
None sem inferência (mesmo com carteirinha existente); de-para ativo segue
bindando (Ipasgo→6, PlanAssist Especial→14). Padrão da suíte: db stub + recorder
no pg_insert; sem banco real.
"""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

import services.guias_sync_service as gss


class FakeInsertStmt:
    """Recorder do pg_insert: captura as linhas e aceita a cadeia on_conflict/set_."""
    excluded = MagicMock()  # update_set lê stmt.excluded.<coluna> — devolve mock p/ qualquer coluna

    def __init__(self, captura):
        self._captura = captura

    def values(self, linhas):
        self._captura.extend(linhas)
        return self

    def on_conflict_do_update(self, **kw):
        self._captura.append({"__on_conflict__": kw})
        return self


def _job(resultados):
    return SimpleNamespace(
        id=1, user_id=14, rotina="op9_sincronizar_agendamentos",
        result_data={"status": "success", "data": {
            "agendamentos": resultados, "excluidos": [],
            "janela": {"data_inicio": "2026-12-14", "data_fim": "2026-12-18"},
            "contagem": {"grade_na_janela": len(resultados), "relatorio": len(resultados)},
            "indicadores": {},
        }},
    )


def _item(nome, plano=None, status="nova"):
    it = {"id": f"uid-{nome[:12]}", "nome_paciente": nome,
          "data": "2026-12-14 08:00:00", "sala": "Sala 12A",
          "nome_profissional": "Bruna Ferreira Lima", "status": status,
          "paciente_id": None, "profissional_id": None}
    if plano is not None:
        it["nome_plano_saude"] = plano
    return it


def _resolver_fixo(mapa_por_plano):
    """resolver falso: binding ativo pelo nome do plano (None = pendente)."""
    def fake(db, user_id, id_integrador, entidade, id_externo=None, nome_externo=None, **kw):
        if entidade != "convenio":
            return None
        alvo = mapa_por_plano.get(nome_externo)
        if alvo is None:
            return None
        return SimpleNamespace(id_canonico=alvo, status="ativo", metodo="auto")
    return fake


def _rodar(resultados, mapa_por_plano):
    db = MagicMock()

    def _query(*qs):
        m = MagicMock()
        m.filter.return_value.all.return_value = []
        m.filter.return_value.first.return_value = None
        m.filter.return_value.one.return_value = (0, 0, 0, 0, 0)  # conferência: 5 contadores
        m.all.return_value = []
        m.first.return_value = None
        m.one.return_value = (0, 0, 0, 0, 0)
        m.scalar.return_value = None
        return m

    db.query.side_effect = _query
    captura = []
    job = _job(resultados)
    # _sync_evoluir_op9 re-importa pg_insert localmente (:1376) — patch na fonte
    with patch("services.mapeamento_service.resolver", _resolver_fixo(mapa_por_plano)), \
         patch("sqlalchemy.dialects.postgresql.insert", lambda model: FakeInsertStmt(captura)), \
         patch.object(gss, "_trigger_next_workflow_node"):
        gss._sync_evoluir_op9(db, job, {"jobs_processed": 0, "inserted": 0,
                                        "updated": 0, "skipped": 0})
    linhas = [l for l in captura if "__on_conflict__" not in l]
    logs = [c.args[0] for c in db.add.call_args_list]
    return linhas, logs


# ── 1. caso Kelman: plano pendente → NULL + nome do portal PRESERVADO ───────
def test_plano_pendente_mantem_nome_do_portal_e_nao_binda():
    linhas, logs = _rodar(
        [_item("João Rubens Kelman Gama", plano="Bradesco Especial")],
        {"Bradesco Especial": None, "IPASGO": 6})
    assert len(linhas) == 1
    assert linhas[0]["id_convenio"] is None
    assert linhas[0]["nome_convenio"] == "Bradesco Especial"
    assert any("sem convênio no de-para" in str(getattr(l, "message", l)) for l in logs)


# ── 2. item SEM plano nenhum → None, sem inferir (mesmo com carteirinha) ─────
def test_sem_plano_nao_inferi_por_carteirinha():
    linhas, _ = _rodar(
        [_item("Eduardo Pacheco Bessa", plano=None)],
        {"IPASGO": 6, "PlanAssist Especial": 14})
    assert linhas[0]["id_convenio"] is None
    assert not linhas[0]["nome_convenio"]


# ── 3. de-para ativo continua bindando (regressão zero) ─────────────────────
def test_depara_ativo_binda_normalmente():
    linhas, _ = _rodar(
        [_item("Paciente IPASGO", plano="IPASGO"),
         _item("Eduardo Pacheco Bessa", plano="PlanAssist Especial")],
        {"IPASGO": 6, "PlanAssist Especial": 14})
    assert linhas[0]["id_convenio"] == 6 and linhas[0]["nome_convenio"] == "IPASGO"
    assert linhas[1]["id_convenio"] == 14 and linhas[1]["nome_convenio"] == "PlanAssist Especial"


# ── 4. lote misto: 1 bindado + 1 pendente, ambos com nome correto ────────────
def test_lote_misto_preserva_nomes():
    linhas, logs = _rodar(
        [_item("Paciente IPASGO", plano="IPASGO"),
         _item("João Rubens Kelman Gama", plano="Bradesco Especial")],
        {"IPASGO": 6, "Bradesco Especial": None})
    assert [l["id_convenio"] for l in linhas] == [6, None]
    assert [l["nome_convenio"] for l in linhas] == ["IPASGO", "Bradesco Especial"]
    msgs = " ".join(str(getattr(l, "message", l)) for l in logs)
    assert "1 sem convênio no de-para" in msgs


# ── 5. paciente: de-para ativo → id_carteirinha pelo vínculo (regressão) ─────
def test_paciente_depara_ativo_preenche_carteirinha():
    from models import Carteirinha
    db = MagicMock()
    captura = []
    card = SimpleNamespace(id=5809, carteirinha="667176009", paciente="Ana Beatriz Mendes")

    def _query(*qs):
        m = MagicMock()
        model = getattr(qs[0], "class_", qs[0]) if qs else None
        if model is Carteirinha:
            m.filter.return_value.first.return_value = card
        else:
            m.filter.return_value.all.return_value = []
            m.filter.return_value.first.return_value = None
            m.filter.return_value.one.return_value = (0, 0, 0, 0, 0)
            m.all.return_value = []
            m.first.return_value = None
            m.one.return_value = (0, 0, 0, 0, 0)
            m.scalar.return_value = None
        return m

    db.query.side_effect = _query
    job = _job([_item("Ana Beatriz Mendes Moreira", plano="IPASGO")])
    job.result_data["data"]["agendamentos"][0]["paciente_id"] = "c3b03688-c371-4469-8ce9-8372641552e4"

    def resolver_com_paciente(db, user_id, id_int, entidade, id_externo=None, **kw):
        if entidade == "paciente":
            return SimpleNamespace(id_canonico=5809, status="ativo", metodo="exato")
        return _resolver_fixo({"IPASGO": 6})(db, user_id, id_int, entidade, id_externo, **kw)

    with patch("services.mapeamento_service.resolver", resolver_com_paciente), \
         patch("sqlalchemy.dialects.postgresql.insert", lambda model: FakeInsertStmt(captura)), \
         patch.object(gss, "_trigger_next_workflow_node"):
        gss._sync_evoluir_op9(db, job, {"inserted": 0, "updated": 0, "skipped": 0})
    assert captura and captura[0]["id_carteirinha"] == 5809
    assert captura[0]["carteirinha"] == "667176009"


# ── 6. paciente SEM de-para → fallback pelo id_paciente (UUID do portal) ─────
def test_paciente_fallback_por_id_paciente_uuid():
    from models import Carteirinha
    db = MagicMock()
    captura = []
    card = SimpleNamespace(id=7777, carteirinha="6671760-09", paciente="Ana Beatriz Mendes")

    def _query(*qs):
        m = MagicMock()
        model = getattr(qs[0], "class_", qs[0]) if qs else None
        if model is Carteirinha:
            m.filter.return_value.first.return_value = card
        else:
            m.filter.return_value.all.return_value = []
            m.filter.return_value.first.return_value = None
            m.filter.return_value.one.return_value = (0, 0, 0, 0, 0)
            m.all.return_value = []
            m.first.return_value = None
            m.one.return_value = (0, 0, 0, 0, 0)
            m.scalar.return_value = None
        return m

    db.query.side_effect = _query
    job = _job([_item("Ana Beatriz Mendes Moreira", plano=None)])
    job.result_data["data"]["agendamentos"][0]["paciente_id"] = "c3b03688-c371-4469-8ce9-8372641552e4"
    with patch("services.mapeamento_service.resolver", _resolver_fixo({})), \
         patch("sqlalchemy.dialects.postgresql.insert", lambda model: FakeInsertStmt(captura)), \
         patch.object(gss, "_trigger_next_workflow_node"):
        gss._sync_evoluir_op9(db, job, {"inserted": 0, "updated": 0, "skipped": 0})
    assert captura and captura[0]["id_carteirinha"] == 7777
    assert captura[0]["carteirinha"] == "6671760-09"


# ── 7. sem de-para, sem id_paciente na base, nome divergente → sem carteirinha ─
def test_paciente_sem_qualquer_match_fica_sem_carteirinha():
    db = MagicMock()
    captura = []

    def _query(*qs):
        m = MagicMock()
        m.filter.return_value.all.return_value = []
        m.filter.return_value.first.return_value = None
        m.filter.return_value.one.return_value = (0, 0, 0, 0, 0)
        m.all.return_value = []
        m.first.return_value = None
        m.one.return_value = (0, 0, 0, 0, 0)
        m.scalar.return_value = None
        return m

    db.query.side_effect = _query
    job = _job([_item("Nome Divergente Da Silva", plano=None)])
    job.result_data["data"]["agendamentos"][0]["paciente_id"] = "uuid-sem-card"
    with patch("services.mapeamento_service.resolver", _resolver_fixo({})), \
         patch("sqlalchemy.dialects.postgresql.insert", lambda model: FakeInsertStmt(captura)), \
         patch.object(gss, "_trigger_next_workflow_node"):
        gss._sync_evoluir_op9(db, job, {"inserted": 0, "updated": 0, "skipped": 0})
    assert captura and captura[0]["id_carteirinha"] is None
    assert captura[0]["carteirinha"] == ""

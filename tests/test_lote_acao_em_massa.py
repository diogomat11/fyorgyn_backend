"""Testes unitários para ação em massa nos itens de lote (Conferir / Remover) e isolamento multitenant."""
import json
from datetime import date
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException

from routes.lotes import AcaoLoteItensRequest, acao_em_massa_itens_lote


def _make_item(item_id, user_id=10, status_conf=78, letra="P", data_real=date(2026, 12, 1)):
    return SimpleNamespace(
        id=item_id,
        id_lote=1,
        user_id=user_id,
        detalheId=f"DET-{item_id}",
        StatusConferencia=status_conf,
        status_conferencia=letra,
        dataRealizacao=data_real,
    )


def test_acao_em_massa_bloqueia_outro_tenant():
    lote = SimpleNamespace(id_lote=1, id_convenio=6, user_id=99, protocolo="PROT-1", cod_prestador="123")
    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = lote

    user = SimpleNamespace(id=10, is_admin=False)
    req = AcaoLoteItensRequest(item_ids=[1, 2], status_conferencia=82, auto_envio=True)

    with pytest.raises(HTTPException) as exc:
        acao_em_massa_itens_lote(id_lote=1, request=req, db=db, current_user=user)
    assert exc.value.status_code == 403
    db.commit.assert_not_called()


def test_acao_em_massa_remover_todos_ipasgo_cria_jobs_em_transacao_unica():
    lote = SimpleNamespace(id_lote=1, id_convenio=6, user_id=10, protocolo="PROT-123", cod_prestador="999")
    item_ok = _make_item(1, user_id=10, status_conf=78, letra="P")
    item_inapto = _make_item(2, user_id=10, status_conf=None, letra="I", data_real=None)
    item_fora_prazo = _make_item(3, user_id=10, status_conf=78, letra="F")

    db = MagicMock()
    q_lote = MagicMock()
    q_lote.filter.return_value.first.return_value = lote
    q_itens = MagicMock()
    q_itens.filter.return_value.filter.return_value.all.return_value = [item_ok, item_inapto, item_fora_prazo]
    db.query.side_effect = [q_lote, q_itens]

    user = SimpleNamespace(id=10, is_admin=False)
    req = AcaoLoteItensRequest(item_ids=[1, 2, 3], status_conferencia=82, auto_envio=True)

    res = acao_em_massa_itens_lote(id_lote=1, request=req, db=db, current_user=user)

    assert res["atualizados"] == 1
    assert res["jobs_criados"] == 1
    assert res["atualizados_ids"] == [1]
    assert res["ignorados_inaptos"] == 1
    assert res["ignorados_fora_prazo"] == 1
    assert item_ok.StatusConferencia == 82
    assert item_ok.status_conferencia == "R"
    db.add_all.assert_called_once()
    jobs = db.add_all.call_args[0][0]
    assert len(jobs) == 1
    assert jobs[0].rotina == "18"
    assert jobs[0].user_id == 10
    params = json.loads(jobs[0].params)
    assert params["status"] == "Recusado"
    assert params["protocolo"] == "PROT-123"
    db.commit.assert_called_once()

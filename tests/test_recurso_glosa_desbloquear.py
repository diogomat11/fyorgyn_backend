"""Testes unitários para o endpoint de desbloqueio de itens de Recurso de Glosa."""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from fastapi import HTTPException

from routes.recurso_glosa import (
    STATUS_ENVIADO,
    STATUS_JUSTIFICATIVA,
    STATUS_PENDENTE,
    DesbloquearItensRequest,
    desbloquear_itens,
)


class _FakeQuery:
    def __init__(self, items):
        self._items = list(items)

    def filter(self, *args, **kwargs):
        return self

    def all(self):
        return list(self._items)


def _mock_db(items):
    db = MagicMock()
    db.query.return_value = _FakeQuery(items)
    return db


def test_desbloquear_itens_restaura_status_conforme_justificativa():
    item_com_just = SimpleNamespace(
        id=1, id_lote=10, status=STATUS_ENVIADO,
        justificativa_id=5, justificativa_texto="Texto válido",
    )
    item_sem_just = SimpleNamespace(
        id=2, id_lote=10, status=STATUS_ENVIADO,
        justificativa_id=None, justificativa_texto="",
    )
    db = _mock_db([item_com_just, item_sem_just])
    req = DesbloquearItensRequest(id_lote=10, item_ids=[1, 2], todos=False)

    with patch("routes.recurso_glosa._lote_do_usuario"):
        res = desbloquear_itens(req, db=db, current_user=SimpleNamespace(id=1))

    assert res["itens_desbloqueados"] == 2
    assert item_com_just.status == STATUS_JUSTIFICATIVA
    assert item_sem_just.status == STATUS_PENDENTE
    db.commit.assert_called_once()


def test_desbloquear_itens_todos_do_lote():
    item = SimpleNamespace(
        id=3, id_lote=10, status=STATUS_ENVIADO,
        justificativa_id=None, justificativa_texto="Justificativa manual",
    )
    db = _mock_db([item])
    req = DesbloquearItensRequest(id_lote=10, todos=True)

    with patch("routes.recurso_glosa._lote_do_usuario"):
        res = desbloquear_itens(req, db=db, current_user=SimpleNamespace(id=1))

    assert res["itens_desbloqueados"] == 1
    assert item.status == STATUS_JUSTIFICATIVA
    db.commit.assert_called_once()


def test_desbloquear_itens_sem_ids_nem_todos_retorna_400():
    db = _mock_db([])
    req = DesbloquearItensRequest(id_lote=10, item_ids=None, todos=False)

    with patch("routes.recurso_glosa._lote_do_usuario"):
        with pytest.raises(HTTPException) as exc:
            desbloquear_itens(req, db=db, current_user=SimpleNamespace(id=1))

    assert exc.value.status_code == 400


def test_desbloquear_itens_nenhum_elegivel_retorna_400():
    db = _mock_db([])
    req = DesbloquearItensRequest(id_lote=10, item_ids=[99], todos=False)

    with patch("routes.recurso_glosa._lote_do_usuario"):
        with pytest.raises(HTTPException) as exc:
            desbloquear_itens(req, db=db, current_user=SimpleNamespace(id=1))

    assert exc.value.status_code == 400

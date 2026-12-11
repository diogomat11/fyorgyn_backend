"""Testes unitários para resiliência de conexão do banco e isolamento multitenant na auth."""
import inspect
import time
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import jwt
import psycopg2
import pytest
from fastapi import HTTPException
from sqlalchemy.exc import OperationalError

import database
import dependencies


@pytest.fixture(autouse=True)
def _reset_db_circuit_state():
    with database._CB_LOCK:
        database._CB_STATE["open_until"] = 0.0
        database._CB_STATE["last_dispose"] = 0.0
        database._CB_STATE["last_error"] = ""
    with database._CACHE_LOCK:
        database._IPS_CACHE["ips"] = None
        database._IPS_CACHE["expires"] = 0.0
        database._IP_TURNO["i"] = 0
    yield
    with database._CB_LOCK:
        database._CB_STATE["open_until"] = 0.0
        database._CB_STATE["last_dispose"] = 0.0
        database._CB_STATE["last_error"] = ""


def test_circuit_breaker_abre_falha_rapido_e_retoma():
    fake_conn = MagicMock()
    dispose_mock = MagicMock()

    with patch.object(database, "_hosts_do_banco", return_value=["1.2.3.4"]), \
         patch.object(database.psycopg2, "connect", side_effect=psycopg2.OperationalError("network down")) as connect_mock, \
         patch.object(database.engine, "dispose", dispose_mock), \
         patch.object(database.time, "sleep"):
        with pytest.raises(psycopg2.OperationalError):
            database._criar_conexao()
        assert connect_mock.call_count == 2
        dispose_mock.assert_called_once_with(close=False)

    # Durante o cooldown do circuito, deve falhar imediatamente sem tentar conectar nem resolver DNS
    with patch.object(database, "_hosts_do_banco", side_effect=AssertionError("não deveria resolver DNS")), \
         patch.object(database.psycopg2, "connect", side_effect=AssertionError("não deveria conectar")):
        t0 = time.monotonic()
        with pytest.raises(OSError, match="network down"):
            database._criar_conexao()
        assert (time.monotonic() - t0) < 0.2

    # Após expirar o cooldown e a rede voltar, retoma normalmente
    with database._CB_LOCK:
        database._CB_STATE["open_until"] = time.monotonic() - 1.0

    with patch.object(database, "_hosts_do_banco", return_value=["1.2.3.4"]), \
         patch.object(database.psycopg2, "connect", return_value=fake_conn):
        conn = database._criar_conexao()
        assert conn is fake_conn
        with database._CB_LOCK:
            assert database._CB_STATE["open_until"] == 0.0


def test_disconnect_pontual_descarta_pool_sem_abrir_circuito():
    dispose_mock = MagicMock()
    ctx = SimpleNamespace(is_disconnect=True)

    with patch.object(database.engine, "dispose", dispose_mock):
        database._on_db_error(ctx)

    dispose_mock.assert_called_once_with(close=False)
    with database._CB_LOCK:
        assert database._CB_STATE["open_until"] == 0.0


def test_get_current_user_sync_e_falha_fechada_503_multitenant():
    # Garante que get_current_user e dependências de rota são síncronas (rodam fora do event loop)
    assert not inspect.iscoroutinefunction(dependencies.get_current_user)
    assert not inspect.iscoroutinefunction(dependencies.get_protocolo_user)

    token_u1 = jwt.encode({"sub": "101"}, dependencies.JWT_SECRET, algorithm=dependencies.JWT_ALGORITHM)
    token_u2 = jwt.encode({"sub": "202"}, dependencies.JWT_SECRET, algorithm=dependencies.JWT_ALGORITHM)

    # Em queda do banco (OSError), falha fechado com 503 sem vazar outro usuário
    db_down = MagicMock()
    db_down.query.side_effect = OSError("Circuito aberto")
    with pytest.raises(HTTPException) as exc:
        dependencies.get_current_user(authorization=f"Bearer {token_u1}", db=db_down)
    assert exc.value.status_code == 503

    # Em OperationalError persistente (2 tentativas), também falha fechado com 503
    db_op_err = MagicMock()
    db_op_err.query.side_effect = OperationalError("stmt", {}, Exception("SSL closed"))
    with pytest.raises(HTTPException) as exc2:
        dependencies.get_current_user(authorization=f"Bearer {token_u2}", db=db_op_err)
    assert exc2.value.status_code == 503
    assert db_op_err.rollback.call_count == 2
    assert db_op_err.invalidate.call_count == 2

    # Quando o banco retorna, cada token resolve estritamente o seu próprio usuário
    u1 = SimpleNamespace(id=101, status="Ativo", validade=None)
    u2 = SimpleNamespace(id=202, status="Ativo", validade=None)

    db_ok = MagicMock()
    db_ok.query.return_value.filter.return_value.first.side_effect = [u1, u2]
    assert dependencies.get_current_user(authorization=f"Bearer {token_u1}", db=db_ok).id == 101
    assert dependencies.get_current_user(authorization=f"Bearer {token_u2}", db=db_ok).id == 202

"""Testes unitários para disparo automático da OP20 ao salvar carteirinha IPASGO."""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from routes.carteirinhas import _disparar_validacao_codigo_ipasgo, update_carteirinha


def test_dispara_op20_para_carteirinha_ipasgo():
    db = MagicMock()
    cart = SimpleNamespace(id=42, id_convenio=6, is_temporary=False, carteirinha="1234567890", user_id=15)
    user = SimpleNamespace(id=15, is_admin=False)

    with patch("services.carteirinha_codigo_service.criar_jobs_validacao_codigo_beneficiario") as mock_criar:
        _disparar_validacao_codigo_ipasgo(db, cart, user)

    mock_criar.assert_called_once_with(
        db=db,
        user_id=15,
        carteirinha_ids=[42],
        modo="validar_e_atualizar",
    )


def test_nao_dispara_op20_para_outro_convenio_ou_temporaria():
    db = MagicMock()
    user = SimpleNamespace(id=15, is_admin=False)
    cart_unimed = SimpleNamespace(id=1, id_convenio=3, is_temporary=False, carteirinha="0001", user_id=15)
    cart_temp = SimpleNamespace(id=2, id_convenio=6, is_temporary=True, carteirinha="0002", user_id=15)

    with patch("services.carteirinha_codigo_service.criar_jobs_validacao_codigo_beneficiario") as mock_criar:
        _disparar_validacao_codigo_ipasgo(db, cart_unimed, user)
        _disparar_validacao_codigo_ipasgo(db, cart_temp, user)

    mock_criar.assert_not_called()


def test_dispara_op20_nao_falha_save_sem_credenciais():
    db = MagicMock()
    cart = SimpleNamespace(id=42, id_convenio=6, is_temporary=False, carteirinha="1234567890", user_id=15)
    user = SimpleNamespace(id=15, is_admin=False)

    with patch(
        "services.carteirinha_codigo_service.criar_jobs_validacao_codigo_beneficiario",
        side_effect=ValueError("Credenciais do IPASGO não cadastradas"),
    ):
        _disparar_validacao_codigo_ipasgo(db, cart, user)


def test_update_carteirinha_status_only_nao_dispara_op20_mas_edicao_dispara():
    cart = SimpleNamespace(
        id=99,
        id_convenio=6,
        is_temporary=False,
        carteirinha="1234567890",
        paciente="Maria",
        id_paciente="1",
        codigo_beneficiario="040473-0",
        cid=None,
        status="ativo",
        user_id=15,
    )
    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = cart
    user = SimpleNamespace(id=15, is_admin=False)

    with patch("routes.carteirinhas._disparar_validacao_codigo_ipasgo") as mock_auto, \
         patch("routes.carteirinhas.validate_carteirinha_format"):
        update_carteirinha(99, {"status": "inativo"}, db=db, user=user)
        mock_auto.assert_not_called()

        update_carteirinha(99, {"carteirinha": "1234567890", "paciente": "Maria"}, db=db, user=user)
        mock_auto.assert_called_once_with(db, cart, user)

import os
import sys
import importlib.util
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

IPASGO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "Local_worker", "Worker", "6-ipasgo"))
OP18_PATH = os.path.join(IPASGO_ROOT, "op", "op18_conferir_faturamento.py")


def _load_op18():
    spec = importlib.util.spec_from_file_location("op18_conferir_faturamento", OP18_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_op18_renews_session_on_401_and_retries_item():
    op18 = _load_op18()

    scraper = MagicMock()
    scraper.driver = MagicMock()
    scraper.cod_prestador = "01889-2"

    fake_op17 = SimpleNamespace(
        CONFERENCIA_BASE_URL="https://novowebplanipasgo.facilinformatica.com.br/ConferenciaFaturamento/Index",
        bootstrap_conferencia_context=MagicMock(),
    )

    fake_client = MagicMock()
    fake_client.post_conferir_item.side_effect = [
        ValueError("Sessão Rejeitada no ConferirItem (Retornou HTML). Status: 401."),
        {"HasError": False},
    ]

    with patch.object(op18, "_load_op17_module", return_value=fake_op17), \
         patch.object(op18, "WebPlanClient", return_value=fake_client), \
         patch.object(op18.time, "sleep"):
        result = op18.run(scraper, {
            "job_id": 31132,
            "protocolo": "899116",
            "itens": [{"idServico": 102445733, "status": "Aceito"}],
        })

    assert result["status"] == "success"
    assert result["sucesso_count"] == 1
    assert result["erro_count"] == 0
    assert result["itens_sucesso"] == [102445733]
    scraper.login.assert_called_once()
    assert fake_op17.bootstrap_conferencia_context.call_count == 2
    fake_client.refresh_session.assert_called_once()

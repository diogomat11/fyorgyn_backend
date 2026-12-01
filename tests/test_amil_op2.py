"""
QA — OP2 AMIL (Elegibilidade): lógica pura, sem Selenium/banco.
Contrato confirmado por HAR (2026-11-25). Fixtures sintéticas (sem dados reais).
"""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

_WORKER_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "Local_worker", "Worker"))
_OP2_PATH = os.path.join(_WORKER_ROOT, "9-amil", "op", "op2_elegibilidade.py")


def _carregar(path, nome):
    import importlib.util
    mods_antes, paths_antes = set(sys.modules), list(sys.path)
    spec = importlib.util.spec_from_file_location(nome, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    for k in set(sys.modules) - mods_antes:
        if k != nome:
            sys.modules.pop(k, None)
    sys.path[:] = paths_antes
    return mod


@pytest.fixture(scope="module")
def op2():
    return _carregar(_OP2_PATH, "op2_amil_test")


def _payload(status="ATIVO", elegivel=True, motivos=None):
    return {
        "elegibilidade": {
            "beneficiario": {
                "numeroAssociado": "000123456",
                "nome": "FULANA DE TAL",
                "dataNascimento": "2014-04-03T00:00:00",
                "cpf": 12345678900,
                "status": status,
                "dataInclusao": "2014-05-03T00:00:00",
                "carencias": [],
                "plano": {"plano": "PLANO X", "codigoPlano": "1", "rede": "REDE Y",
                          "operadora": "AMIL", "acomodacao": "INDIVIDUAL", "segmento": "Ambulatorial"},
                "contrato": {"numero": "999", "beneficiarios": [{"nome": "OUTRO", "cpf": 1}]},
                "enderecos": [{"logradouro": "RUA"}],
                "telefones": [{"telefone": "9"}],
            },
            "elegivel": elegivel,
            "motivosNegativa": motivos or [],
        },
        "beneficiarios": [],
    }


def test_normalizar_preserva_zeros_a_esquerda(op2):
    assert op2.normalizar_carteirinha("000123456") == "000123456"
    assert op2.normalizar_carteirinha(" 0001.234-56 ") == "000123456"


@pytest.mark.parametrize("vazio", [None, "", "  ", "abc"])
def test_normalizar_sem_digitos_levanta(op2, vazio):
    with pytest.raises(ValueError, match="AMIL_OP2_SEM_CARTEIRINHA"):
        op2.normalizar_carteirinha(vazio)


def test_montar_url(op2):
    assert op2.montar_url("67628788", "104831847").endswith(
        "/elegibilidade/credenciado/67628788/beneficiario/104831847/1"
    )


def test_classificar_ok_e_corpo_nao_json(op2):
    assert op2.classificar_resposta(200, json.dumps(_payload()))[0] == "ok"
    assert op2.classificar_resposta(200, "<html>")[0] == "transiente"


def test_classificar_nao_encontrado(op2):
    body = json.dumps({"messageKey": "elegibilidade.contrato.nao.encontrado"})
    assert op2.classificar_resposta(400, body) == ("nao_encontrado", None)


def test_classificar_sessao_e_transiente(op2):
    assert op2.classificar_resposta(401, "")[0] == "sessao"
    assert op2.classificar_resposta(403, "Acesso Negado")[0] == "sessao"
    assert op2.classificar_resposta(500, "")[0] == "transiente"
    assert op2.classificar_resposta(0, "network error")[0] == "transiente"
    assert op2.classificar_resposta(400, json.dumps({"messageKey": "outra.chave"}))[0] == "transiente"


def test_mapear_ativo_elegivel(op2):
    r = op2.mapear_elegibilidade("000123456", _payload())
    assert r["elegivel"] is True and r["situacao"] == "ATIVO" and r["encontrado"] is True
    assert r["plano"] == "PLANO X" and r["data_nascimento"] == "2014-04-03"
    assert r["carteirinha"] == "000123456"


def test_mapear_nao_expoe_dados_sensiveis(op2):
    r = op2.mapear_elegibilidade("000123456", _payload())
    texto = json.dumps(r)
    for proibido in ("cpf", "enderecos", "telefones", "OUTRO", "RUA"):
        assert proibido not in texto


def test_mapear_inelegivel_com_motivos(op2):
    r = op2.mapear_elegibilidade("1", _payload(status="INATIVO", elegivel=False, motivos=["Cancelado"]))
    assert r["elegivel"] is False and r["motivos_negativa"] == ["Cancelado"]


def test_mapear_fallback_sem_campo_elegivel(op2):
    p = _payload()
    del p["elegibilidade"]["elegivel"]
    assert op2.mapear_elegibilidade("1", p)["elegivel"] is True
    p["elegibilidade"]["beneficiario"]["status"] = "SUSPENSO"
    assert op2.mapear_elegibilidade("1", p)["elegivel"] is False


def test_resultado_nao_encontrado(op2):
    r = op2.resultado_nao_encontrado("0")
    assert r["encontrado"] is False and r["elegivel"] is False


def test_extrair_parametros_op2_quando_params_eh_json_string(op2):
    """Regressão Job #29079: job_data['params'] chega como JSON string no dispatcher."""
    job_data = {
        "job_id": 29079,
        "Carteira": "097991220",
        "params": '{"Carteira": "097991220", "Paciente": "CRISTIANO MORAIS CORDEIRO LINS"}',
    }
    p = op2.extrair_parametros_op2(job_data)
    assert isinstance(p, dict)
    assert p.get("Carteira") == "097991220"


"""
QA — OP6 AMIL (Enviar Digitação Faturamento SADT): lógica pura, sem Selenium/banco.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

_WORKER_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "Local_worker", "Worker"))
_OP6_PATH = os.path.join(_WORKER_ROOT, "9-amil", "op", "op6_enviar_digitacao.py")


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
def op6():
    return _carregar(_OP6_PATH, "op6_amil_test")


def test_extrair_info_item_medico_e_valor(op6):
    resp = [{
        "codigo": "91000200",
        "nome": "PCT TEA SESSÃO PSICOLOGIA",
        "tabela": {"codigo": "98"},
        "indicadorDeObrigatoriedadeEquipeExecutante": True,
    }]
    tab, desc, obg = op6.extrair_info_item_medico(resp, "91000200")
    assert tab == 98
    assert desc == "PCT TEA SESSÃO PSICOLOGIA"
    assert obg is True
    assert op6.extrair_valor_item({"valorItemMedico": 114.85}) == 114.85


def test_montar_payload_sadt_put_completo(op6):
    detalhe = {
        "codigo": 324322944,
        "numeroPedido": "540307286",
        "senha": "TR2026011783815",
        "numeroGuiaPrincipal": None,
        "dataAtendimento": "2026-11-25T00:00:00",
        "motivoEncerramentoObito": None,
        "procedimentos": [{
            "id": 721307573,
            "codigo": "60101504",
            "tabela": 22,
            "quantidadeSolicitada": 1,
            "quantidadeAutorizada": 1,
            "profissionais": [{"id": 98546522, "codigoTipoClassificacaoEquipe": 1, "indCadastrado": "N"}],
        }],
    }
    item_envio = {
        "senha": "TR2026011783815",
        "data_realizacao": "2026-11-25",
        "hora_inicio": "17:00",
        "hora_fim": "18:00",
        "cod_procedimento_fat": "91000200",
        "profissional": {
            "nome": "PROFISSIONAL TESTE",
            "cpf": "111.222.333-44",
            "cbo": "251510",
            "conselho": "CRP",
            "registro": "20165",
            "uf": "GO",
            "codigo_amil": "857954",
            "grau_participacao": 12,
        },
    }
    body = op6.montar_payload_sadt_put(
        detalhe, item_envio, 114.85, (98, "PCT TEA", True), "67628788"
    )
    assert body["numeroGuiaPrincipal"] == "TR2026011783815"
    assert body["codigoUsuario"] == "67628788"
    assert body["motivoEncerramentoObito"] == {}
    proc = body["procedimentos"][0]
    assert proc["codigo"] == "91000200"
    assert proc["tabela"] == 98
    assert proc["valorUnitario"] == 114.85
    assert proc["valorTotal"] == 114.85
    assert proc["horaInicio"] == "17:00"
    assert proc["horaFim"] == "18:00"
    prof = proc["profissionais"][0]
    assert prof["id"] == 98546522
    assert prof["identificacao"] == "11122233344"
    assert prof["idEquipeClinicaOperadora"] == 857954
    assert prof["grauParticipacao"] == {"codigo": 12, "descricao": "12 - Clínico"}
    # Código alterado (60101504 -> 91000200) preenche justificativa automática em observacao
    assert body["observacao"] == op6.JUSTIFICATIVA_ALTERACAO_CODIGO_PADRAO


def test_montar_payload_sadt_put_observacao_mesmo_codigo_e_custom(op6):
    detalhe_base = {
        "codigo": 324365546,
        "numeroPedido": "540062160",
        "observacao": None,
        "procedimentos": [{
            "id": 721307573,
            "codigo": "50001213",
            "tabela": 22,
            "quantidadeAutorizada": 1,
            "profissionais": [],
        }],
    }
    # 1. Mesmo código: mantém observacao=None
    body_igual = op6.montar_payload_sadt_put(
        detalhe_base,
        {"cod_procedimento_fat": "50001213", "profissional": {}},
        80.0,
        (22, "TERAPIA", True),
        "67628788",
    )
    assert body_igual["observacao"] is None

    # 2. Observação explícita no item_envio prevalece
    body_custom = op6.montar_payload_sadt_put(
        detalhe_base,
        {"cod_procedimento_fat": "91000499", "observacao": "Justificativa manual", "profissional": {}},
        1200.0,
        (98, "PCT", True),
        "67628788",
    )
    assert body_custom["observacao"] == "Justificativa manual"

    # 3. Observação já existente no portal não é sobrescrita
    detalhe_com_obs = {**detalhe_base, "observacao": "Obs já gravada no portal"}
    body_preserva = op6.montar_payload_sadt_put(
        detalhe_com_obs,
        {"cod_procedimento_fat": "91000499", "profissional": {}},
        1200.0,
        (98, "PCT", True),
        "67628788",
    )
    assert body_preserva["observacao"] == "Obs já gravada no portal"

    # 4. Toggle desativado (enviar_observacao=False): não preenche observacao mesmo alterando código
    body_desativado = op6.montar_payload_sadt_put(
        detalhe_base,
        {"cod_procedimento_fat": "91000499", "profissional": {}},
        1200.0,
        (98, "PCT", True),
        "67628788",
        enviar_observacao=False,
    )
    assert body_desativado["observacao"] is None

    # 5. Texto editado no lote (observacao_texto) é aplicado quando código muda
    body_editado = op6.montar_payload_sadt_put(
        detalhe_base,
        {"cod_procedimento_fat": "91000499", "profissional": {}},
        1200.0,
        (98, "PCT", True),
        "67628788",
        enviar_observacao=True,
        observacao_texto="Texto editado pelo usuário",
    )
    assert body_editado["observacao"] == "Texto editado pelo usuário"

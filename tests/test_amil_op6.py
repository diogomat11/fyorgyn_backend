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


def test_montar_payload_sadt_put_rejeita_horario_invalido(op6):
    detalhe_base = {
        "codigo": 323061491,
        "numeroPedido": "538800955",
        "procedimentos": [{"id": 1, "codigo": "60101490", "tabela": 22, "quantidadeAutorizada": 1, "profissionais": []}],
    }
    with pytest.raises(ValueError, match="AMIL_HORARIO_INVALIDO"):
        op6.montar_payload_sadt_put(
            detalhe_base,
            {"hora_inicio": "10:28", "hora_fim": "10:28", "cod_procedimento_fat": "91000193", "profissional": {}},
            114.85,
            (98, "PCT", True),
            "67628788",
        )


def test_http_client_loga_corpo_erro_400_sem_retry(monkeypatch):
    http_client = _carregar(
        os.path.join(_WORKER_ROOT, "9-amil", "core", "http_client.py"),
        "http_client_amil_test",
    )

    logs = []
    chamadas = []

    class DummyScraper:
        def log(self, msg, level="INFO", job_id=None):
            logs.append((level, msg))

    def fake_fetch_via_js(driver, url, tokens, accept_header, timeout_s, method="GET", body_payload=None):
        chamadas.append(method)
        return 400, '{"mensagem":"Hora fim deve ser maior que hora início"}'

    monkeypatch.setattr(http_client, "fetch_via_js", fake_fetch_via_js)

    with pytest.raises(ValueError, match="AMIL_API_ERRO_HTTP_400"):
        http_client.fetch_json(
            DummyScraper(),
            driver=None,
            job_id=29247,
            url="https://credenciado.amil.com.br/credenciadomedico/contas-automaticas/guias/sadt/323061491",
            tokens_fn=lambda: {},
            accept_header="application/json",
            method="PUT",
            body_payload={},
            contexto="PUT SADT (323061491)",
        )

    assert len(chamadas) == 1  # HTTP 400 não faz retry
    assert any("Hora fim deve ser maior que hora início" in msg for _, msg in logs)


def test_montar_payload_substitui_procedimento_automatico_e_usa_solicitante(op6):
    detalhe_har = {
        "codigo": 323655623,
        "numeroPedido": "539429995",
        "senha": "TR2026011610677",
        "dataAtendimento": "2026-11-19T00:00:00",
        "procedimentos": [{
            "id": 719838310,
            "codigo": "60101490",
            "tabela": 22,
            "quantidadeSolicitada": 1.0,
            "quantidadeAutorizada": 1.0,
            "automatico": True,
            "horaOrigemAutorizacao": True,
            "profissionais": [],
        }],
    }
    solicitante = op6.extrair_solicitante_amil({
        "equipeClinicaAutorizacaoItens": [{
            "codigoSolicitante": 16338171,
            "codigoTsEquipeClinica": 857480,
            "nomeSolicitante": "ANA BEATRIZ GONCALVES MAGALHAES",
            "siglaConselho": "CRFA",
            "numeroCrm": "13240",
            "numeroInscricaoFiscal": "05229015144",
            "siglaUfConselho": "GO",
            "codigoCbo": "223810",
            "codigoTipoClassificacaoEquipe": "1",
            "indCadastrado": "N",
        }]
    }, {"codigo_amil": "857480"})
    body = op6.montar_payload_sadt_put(
        detalhe_har,
        {
            "data_realizacao": "2026-11-19",
            "hora_inicio": "15:00",
            "hora_fim": "16:00",
            "cod_procedimento_fat": "91000193",
            "profissional": {
                "nome": "ANA BEATRIZ GONCALVES MAGALHAES",
                "cpf": "05229015144",
                "cbo": "223810",
                "conselho": "CREFONO",
                "registro": "13240",
                "uf": "GO",
                "codigo_amil": "857480",
                "grau_participacao": 12,
            },
        },
        114.85,
        (98, "PCT TEA SESSÃO FONOAUDIOLOGIA", True),
        "67628788",
        solicitante_amil=solicitante,
    )
    proc = body["procedimentos"][0]
    assert proc["id"] == 1
    assert "automatico" not in proc
    assert "horaOrigemAutorizacao" not in proc
    assert proc["codigo"] == "91000193"
    assert proc["tabela"] == 98
    prof = proc["profissionais"][0]
    assert prof["id"] == 16338171
    assert prof["conselho"]["tipo"] == "CRFA"
    assert prof["idEquipeClinicaOperadora"] == 857480


def test_extrair_item_atualizado_sadt_pos_put(op6):
    detalhe_pos = {
        "codigo": 323655623,
        "situacao": "DIGITADO",
        "dataAtendimento": "2026-11-19T00:00:00",
        "procedimentos": [{
            "id": 723597998,
            "codigo": "91000193",
            "tabela": 98,
            "valorUnitario": 114.85,
            "valorTotal": 114.85,
            "data": "2026-11-19T00:00:00",
            "horaInicio": "15:00",
            "horaFim": "16:00",
            "profissionais": [{
                "id": 99367168,
                "nome": "ANA BEATRIZ GONCALVES MAGALHAES",
                "identificacao": "05229015144",
                "cbo": "223810",
                "conselho": {"tipo": "CRFA", "numero": "13240", "uf": "GO"},
                "grauParticipacao": {"codigo": 12},
                "idEquipeClinicaOperadora": 857480,
            }],
        }],
    }
    res = op6.extrair_item_atualizado_sadt(detalhe_pos, fallback_valor=0.0)
    assert res["situacao_portal"] == "DIGITADO"
    assert res["data_realizacao"] == "2026-11-19"
    assert res["hora_inicio"] == "15:00"
    assert res["hora_fim"] == "16:00"
    assert res["cod_procedimento_fat"] == "91000193"
    assert res["valor"] == 114.85
    assert res["profissional"]["id_profissional_portal"] == 99367168
    assert res["profissional"]["conselho"] == "CRFA"
    assert res["portal_meta"]["id_procedimento_portal"] == 723597998

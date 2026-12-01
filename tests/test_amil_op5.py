"""
QA — OP5 AMIL (Importar Faturamento / Contas Automáticas): lógica pura, sem Selenium/banco.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

_WORKER_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "Local_worker", "Worker"))
_OP5_PATH = os.path.join(_WORKER_ROOT, "9-amil", "op", "op5_importar_faturamento.py")
_HTTP_PATH = os.path.join(_WORKER_ROOT, "9-amil", "core", "http_client.py")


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
def op5():
    return _carregar(_OP5_PATH, "op5_amil_test")


@pytest.fixture(scope="module")
def http_client():
    return _carregar(_HTTP_PATH, "amil_http_client_test")


def test_extrair_parametros_op5_dict_e_json_str(op5):
    job = {"job_id": 1, "params": '{"data_ini": "2026-11-01", "data_fim": "2026-11-30"}'}
    p = op5.extrair_parametros_op5(job)
    assert p["data_ini"] == "2026-11-01"
    assert p["data_fim"] == "2026-11-30"


def test_validar_filtros_normaliza_datas_e_situacoes_padrao(op5):
    f = op5.validar_filtros_op5({"data_ini": "01/11/2026", "data_fim": "2026-11-30"}, "67628788")
    assert f["data_ini"] == "2026-11-01"
    assert f["data_fim"] == "2026-11-30"
    assert f["situacoes"] == ["NAO_DIGITADO", "DIGITADO"]


def test_validar_filtros_rejeita_periodo_invertido_ou_ausente(op5):
    with pytest.raises(ValueError, match="AMIL_OP5_SEM_PERIODO"):
        op5.validar_filtros_op5({}, "67628788")
    with pytest.raises(ValueError, match="AMIL_OP5_PERIODO_INVALIDO"):
        op5.validar_filtros_op5({"data_ini": "2026-11-30", "data_fim": "2026-11-01"}, "67628788")


def test_calcular_starts_contas_limit_100(op5):
    assert op5.calcular_starts_contas(0, 100) == []
    assert op5.calcular_starts_contas(100, 100) == [1]
    assert op5.calcular_starts_contas(170, 100) == [1, 101]
    assert op5.calcular_starts_contas(201, 100) == [1, 101, 201]


def test_montar_urls_lista_e_detalhe_sadt(op5):
    u_lista = op5.montar_url_contas_lista("2026-11-01", "2026-11-30", "NAO_DIGITADO", start=101, limit=100)
    assert "situacao=NAO_DIGITADO" in u_lista
    assert "start=101" in u_lista
    assert "limit=100" in u_lista

    u_det = op5.montar_url_detalhe_sadt("67628788", "324365546")
    assert u_det.endswith("/credenciados/67628788/guias-medicas/324365546/sadt")


def test_mapear_guia_faturamento_completo_e_zeros_a_esquerda(op5):
    item_lista = {
        "numeroPedido": "540062160",
        "dataConfirmacao": "2026-11-25T00:00:00",
        "codigoGuia": "324365546",
        "numeroGuiaPrestador": "343928862",
        "codigoBeneficiario": "095089148",
        "beneficiario": "PACIENTE TESTE",
        "tipoGuia": "SADT",
        "situacao": "NAO_DIGITADO",
        "valor": 0.0,
    }
    detalhe = {
        "codigo": 324365546,
        "numeroPedido": "540062160",
        "numeroGuia": "343928862",
        "senha": "TR2026011727959",
        "dataAtendimento": "2026-11-25T00:00:00",
        "procedimentos": [
            {
                "id": 721379309,
                "codigo": "60101806",
                "tabela": 22,
                "valorTotal": 150.5,
                "data": "2026-11-25T00:00:00",
                "horaInicio": "17:00",
                "horaFim": "18:00",
                "profissionais": [
                    {
                        "id": 98577935,
                        "nome": "PROFISSIONAL TESTE",
                        "identificacao": "111.222.333-44",
                        "cbo": "251510",
                        "conselho": {"tipo": "CRP", "numero": "16305", "uf": "GO"},
                        "grauParticipacao": {"codigo": 12},
                        "idEquipeClinicaOperadora": 860231,
                    }
                ],
            }
        ],
    }
    recs = op5.mapear_guia_faturamento(item_lista, detalhe)
    assert len(recs) == 1
    r = recs[0]
    assert r["detalhe_id"] == 324365546
    assert r["guia"] == "540062160"
    assert r["numero_guia_prestador"] == "343928862"
    assert r["senha"] == "TR2026011727959"
    assert r["codigo_beneficiario"] == "095089148"
    assert r["hora_inicio"] == "17:00"
    assert r["hora_fim"] == "18:00"
    assert r["cod_procedimento_fat"] == "60101806"
    assert r["valor"] == 150.5
    assert r["situacao_portal"] == "NAO_DIGITADO"
    assert r["profissional"]["codigo_amil"] == "860231"
    assert r["profissional"]["cpf"] == "11122233344"
    assert r["profissional"]["grau_participacao"] == 12
    assert r["portal_meta"]["id_procedimento_portal"] == 721379309


def test_http_client_404_contas_vazio(http_client):
    assert http_client.eh_vazio_negocio(
        404,
        '{"messageKey":"contas.automaticas.nao.encontrada"}',
        "contas.automaticas.nao.encontrada",
    ) is True
    assert http_client.eh_vazio_negocio(500, "{}", "contas.automaticas.nao.encontrada") is False

"""
test_tiss_e7_e8.py — Testes unitários e de contrato para as entregas E7/E8 da
Padronização TISS (independentes de produção; rodam na suíte pytest padrão).
"""
from datetime import date

import pytest
from fastapi import HTTPException

from routes.carteirinhas import _clean_cns, _parse_optional_date
from services.solicitacao_externa_service import _status_autorizacao, datas_saneadas_val


class _DummyGuia:
    def __init__(self, qtde_solicitada, sessoes_autorizadas):
        self.qtde_solicitada = qtde_solicitada
        self.sessoes_autorizadas = sessoes_autorizadas


def test_datas_saneadas_corrige_inversao_portal():
    sol = date(2026, 12, 13)
    aut = date(2026, 12, 10)
    assert datas_saneadas_val(sol, aut) == aut
    assert datas_saneadas_val(date(2026, 12, 9), aut) == date(2026, 12, 9)
    assert datas_saneadas_val(None, aut) is None


def test_status_autorizacao_identifica_parcial():
    assert _status_autorizacao(_DummyGuia(10, 10)) == "AUTORIZADA"
    assert _status_autorizacao(_DummyGuia(10, 4)) == "PARCIAL"
    assert _status_autorizacao(_DummyGuia(0, 0)) == "AUTORIZADA"


def test_clean_cns_valida_15_digitos():
    assert _clean_cns(None) is None
    assert _clean_cns("   ") is None
    assert _clean_cns("700.0012.3456.7890") == "700001234567890"
    with pytest.raises(HTTPException) as exc:
        _clean_cns("1234567")
    assert exc.value.status_code == 400


def test_parse_optional_date_iso_e_br():
    assert _parse_optional_date(None) is None
    assert _parse_optional_date("") is None
    assert _parse_optional_date("2027-05-31") == date(2027, 5, 31)
    assert _parse_optional_date("31/05/2027") == date(2027, 5, 31)
    with pytest.raises(HTTPException) as exc:
        _parse_optional_date("data-invalida")
    assert exc.value.status_code == 400


def test_group_solicitacoes_items_consolida_por_solicitacao():
    from routes.guias import _group_solicitacoes_items

    rows = [
        {
            "id": 101,
            "id_convenio": 6,
            "guia": "28001122",
            "codigo_terapia": "50000179",
            "nome_terapia": "Fonoaudiologia",
            "qtde_solicitada": 10,
            "sessoes_autorizadas": 0,
            "status_guia": "Em análise",
            "origem": "EXTERNA_PORTAL",
        },
        {
            "id": 102,
            "id_convenio": 6,
            "guia": "28001122",
            "codigo_terapia": "50000187",
            "nome_terapia": "Terapia Ocupacional",
            "qtde_solicitada": 8,
            "sessoes_autorizadas": 0,
            "status_guia": "Em análise",
            "origem": "PLATAFORMA",
        },
        {
            "id": "job-999",
            "id_convenio": 6,
            "guia": "Solicitação #999",
            "codigo_terapia": "50000179",
            "nome_terapia": "Fonoaudiologia",
            "qtde_solicitada": 5,
            "sessoes_autorizadas": 0,
            "status_guia": "Pendente (Fila)",
            "origem": "PLATAFORMA",
        },
    ]

    grouped = _group_solicitacoes_items(rows)
    assert len(grouped) == 2
    first = grouped[0]
    assert first["guia"] == "28001122"
    assert first["qtd_itens"] == 2
    assert first["qtde_solicitada"] == 18
    assert first["origem"] == "PLATAFORMA"
    assert len(first["itens"]) == 2
    assert grouped[1]["id"] == "job-999"
    assert grouped[1]["qtd_itens"] == 1


def test_rotas_autorizacoes_itens_detalhe_e_execucoes_local():
    import os
    from fastapi.testclient import TestClient
    import database
    from dependencies import get_current_user
    from main import app
    from models import User

    if os.getenv("ENV_FILE") != ".env_local" and "5433" not in str(getattr(database, "DB_PORT", "")):
        pytest.skip("Teste de contrato local requer ENV_FILE=.env_local (porta 5433)")

    db = database.SessionLocal()
    try:
        admin_user = db.query(User).filter(User.is_admin == True).first() or db.query(User).first()
        assert admin_user is not None
        _ = admin_user.convenio_rel

        app.dependency_overrides[get_current_user] = lambda: admin_user
        client = TestClient(app)

        # 1. Solicitações agrupadas (1 linha por solicitação + itens)
        r_sol = client.get("/api/guias/", params={"aba": "solicitacoes", "agrupar": True, "limit": 10})
        assert r_sol.status_code == 200
        body_sol = r_sol.json()
        assert "data" in body_sol and "total" in body_sol
        if body_sol["data"]:
            assert "itens" in body_sol["data"][0]
            assert body_sol["data"][0]["qtd_itens"] >= 1

        # 2. Autorizações agrupadas (1 linha por guia/senha autorizada + itens)
        r_aut = client.get("/api/guias/", params={"aba": "autorizadas", "agrupar": True, "limit": 10})
        assert r_aut.status_code == 200
        body_aut = r_aut.json()
        assert body_aut["total"] > 0
        sample_aut = body_aut["data"][0]
        assert "itens" in sample_aut and sample_aut["qtd_itens"] >= 1

        # 3. Autorização Itens (agrupar=False -> 1 linha por item autorizado)
        r_itens = client.get("/api/guias/", params={"aba": "autorizadas", "agrupar": False, "limit": 10})
        assert r_itens.status_code == 200
        body_itens = r_itens.json()
        assert body_itens["total"] >= body_aut["total"]

        # 4. Detalhe dos itens da Guia / Autorização
        r_det = client.get(
            "/api/guias/detalhe",
            params={
                "tipo": "autorizacao",
                "id_convenio": sample_aut["id_convenio"],
                "guia": sample_aut["guia"],
                "id_registro": str(sample_aut["id"]),
            },
        )
        assert r_det.status_code == 200
        det = r_det.json()
        assert det["tipo"] == "autorizacao"
        assert "cabecalho" in det and len(det["itens"]) >= 1

        # 5. Execuções (listagem + KPIs + exportação xlsx)
        r_exec = client.get("/api/execucoes/", params={"limit": 10})
        assert r_exec.status_code == 200
        exec_body = r_exec.json()
        assert exec_body["total"] > 0
        assert "kpis" in exec_body and exec_body["kpis"]["total_executadas"] == exec_body["total"]
        assert "itens_procedimento" in exec_body["data"][0]

        # 6. Detalhe resiliente para guia histórica órfã presente apenas em agendamentos
        from sqlalchemy import text
        orfa = db.execute(
            text("""
                SELECT a.numero_guia, a.id_convenio
                FROM agendamentos a
                WHERE a.numero_guia IS NOT NULL AND trim(a.numero_guia) <> ''
                  AND NOT EXISTS (SELECT 1 FROM base_guias b WHERE b.guia = a.numero_guia)
                  AND NOT EXISTS (SELECT 1 FROM solicitacoes s WHERE s.guia = a.numero_guia)
                LIMIT 1
            """)
        ).first()
        if orfa:
            r_orf = client.get(
                "/api/guias/detalhe",
                params={"tipo": "autorizacao", "guia": orfa[0], "id_convenio": orfa[1]},
            )
            assert r_orf.status_code == 200
            assert len(r_orf.json()["itens"]) >= 1

        r_exp = client.get("/api/execucoes/export", params={"guia": sample_aut["guia"] or "0000"})
        assert r_exp.status_code == 200
        assert "spreadsheetml" in r_exp.headers.get("content-type", "")
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        db.close()

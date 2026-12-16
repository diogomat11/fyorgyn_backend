"""
QA — Anexos das guias no regulador IPASGO (OP11 / OP22).
"""
import os
import sys
from datetime import date, datetime
from types import SimpleNamespace
from unittest.mock import MagicMock

_CORE_DIR = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "..",
                 "Local_worker", "Worker", "6-ipasgo", "core")
)
_BACKEND_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
for _p in (_CORE_DIR, _BACKEND_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from anexos_guia import (  # noqa: E402
    TIPOS_ANEXO_GUIA,
    montar_upload_id,
    montar_url_download_anexo,
    normalizar_anexos_guia,
)


FILES_CRU = [
    {
        "Id": 0,
        "Data": "2026-12-07T11:52:02.0000000",
        "Excluido": False,
        "Nome": "27741200-AI-667374204-BENJAMINKAMIFARIADENORONHA-FONO.pdf",
        "Tamanho": 100,
        "Usuario": "14895501",
        "IdTipoAnexo": None,
        "DescTipoAnexoGuia": "JUSTIFICATIVA CLINICA",
        "DataExclusao": None,
    },
    {
        "Id": 0,
        "Data": "2026-12-07T11:52:02.0000000",
        "Excluido": True,
        "Nome": "27741200-RM-667374204-BENJAMINKAMIFARIADENORONHA.pdf",
        "Tamanho": 95,
        "Usuario": "14895501",
        "IdTipoAnexo": None,
        "DescTipoAnexoGuia": "PEDIDO MEDICO",
        "DataExclusao": None,
    },
    {
        "Id": 0,
        "Data": "2026-12-08T13:21:47.0000000",
        "Excluido": False,
        "Nome": "27741200-RC-667374204-BENJAMINKAMIFARIADENORONHA-FONO.pdf",
        "Tamanho": 100,
        "Usuario": "WEB_HOSP",
        "IdTipoAnexo": 33,
        "DescTipoAnexoGuia": "RELATÓRIO CLÍNICO",
        "DataExclusao": None,
    },
]


class TestTiposAnexoGuia:
    def test_tipos_obrigatorios(self):
        assert TIPOS_ANEXO_GUIA[1] == "PEDIDO MEDICO"
        assert TIPOS_ANEXO_GUIA[33] == "RELATÓRIO CLÍNICO"
        assert TIPOS_ANEXO_GUIA[72] == "JUSTIFICATIVA CLINICA"


class TestNormalizarAnexosGuia:
    def test_filtra_excluidos_e_normaliza(self):
        res = normalizar_anexos_guia(FILES_CRU)
        assert len(res) == 2
        assert res[0]["nome"] == "27741200-AI-667374204-BENJAMINKAMIFARIADENORONHA-FONO.pdf"
        assert res[0]["desc_tipo_anexo"] == "JUSTIFICATIVA CLINICA"
        assert res[0]["url_portal"] == (
            "https://novowebplanipasgo.facilinformatica.com.br/Download/File/"
            "27741200-AI-667374204-BENJAMINKAMIFARIADENORONHA-FONO!pdf"
        )
        assert res[1]["id_tipo_anexo"] == 33
        assert res[1]["desc_tipo_anexo"] == "RELATÓRIO CLÍNICO"

    def test_url_download_exemplo_portal(self):
        url = montar_url_download_anexo("27650781-AI-667203926-SAMMUELFERNANDESDACRUZ-PSI.pdf")
        assert url == (
            "https://novowebplanipasgo.facilinformatica.com.br/Download/File/"
            "27650781-AI-667203926-SAMMUELFERNANDESDACRUZ-PSI!pdf"
        )

    def test_entrada_invalida_retorna_lista_vazia(self):
        assert normalizar_anexos_guia(None) == []
        assert normalizar_anexos_guia({}) == []


class TestMontarUploadId:
    def test_prefixa_guia_e_prestador_e_remove_uuid(self):
        uuid_prefix = "a" * 32 + "_"
        res = montar_upload_id("27741200", "00631207122640956801", f"{uuid_prefix}RM-teste.pdf")
        assert res == "27741200-00631207122640956801-RM-teste.pdf"

    def test_nao_duplica_prefixo(self):
        res = montar_upload_id(
            "27741200",
            "00631207122640956801",
            "27741200-00631207122640956801-RM-teste.pdf",
        )
        assert res == "27741200-00631207122640956801-RM-teste.pdf"


class TestSyncESerializacaoAnexos:
    def test_bulk_upsert_persiste_anexos_em_solicitacao(self):
        from services.guias_sync_service import bulk_upsert_guias_from_json

        db = MagicMock()
        db.query.return_value.filter.return_value.all.return_value = []
        db.query.return_value.filter.return_value.first.return_value = None

        anexos = normalizar_anexos_guia(FILES_CRU)
        items = [
            {
                "numero_guia": "27741200",
                "guia_prestador": "00631207122640956801",
                "codigo_beneficiario": "023918-6",
                "codigo_terapia": "00011185",
                "nome_terapia": "SESSAO FONO",
                "status_guia": "Aguardando documentação",
                "qtde_solicitada": 15,
                "sessoes_autorizadas": 0,
                "data_solicitacao": date(2026, 12, 7),
                "anexos_guia": anexos,
            }
        ]

        bulk_upsert_guias_from_json(db, items, id_convenio=6, user_id=1, job_id=99)

        added_objs = [call.args[0] for call in db.add.call_args_list]
        sols = [o for o in added_objs if hasattr(o, "anexos_guia")]
        assert len(sols) == 1
        assert sols[0].anexos_guia == anexos

    def test_serialize_solicitacao_expoe_anexos_guia(self):
        from routes.guias import _serialize_solicitacao_row

        anexos = normalizar_anexos_guia(FILES_CRU)
        sol = SimpleNamespace(
            id=1,
            user_id=1,
            carteirinha_id=10,
            id_convenio=6,
            guia="27741200",
            guia_prestador="00631207122640956801",
            codigo_terapia="00011185",
            nome_terapia="SESSAO FONO",
            qtde_solicitada=15,
            sessoes_autorizadas=0,
            data_solicitacao=date(2026, 12, 7),
            data_autorizacao=None,
            senha=None,
            validade=None,
            status_solicitacao="Aguardando documentação",
            historico_observacoes=None,
            anexos_guia=anexos,
            id_profissional=None,
            id_medico=None,
            observacao=None,
            paciente_CID=None,
            anexo_RM=None,
            anexo_AI=None,
            anexo_RC=None,
            job_id=None,
            base_guia_id=None,
            # colunas TISS 0125/0128 (E6.1) expostas pela serialização
            origem="PLATAFORMA",
            pedido_id=None,
            autorizacao_id=None,
            created_at=datetime(2026, 12, 8, 12, 0),
            updated_at=datetime(2026, 12, 8, 12, 0),
        )
        res = _serialize_solicitacao_row(sol, "BENJAMIN", "667374204")
        assert res["anexos_guia"] == anexos

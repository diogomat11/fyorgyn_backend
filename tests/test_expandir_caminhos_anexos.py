"""
QA — lotes/anexos (OP19): expansão de caminhos de anexo.

Usuário cola a pasta do MÊS (ex. IPASGO-OUTUBRO\\IPASGO-10-OUTPUT), cujo nível
só tem subpastas (LISTAGEM/UNIFICADO) — a varredura precisa descer até a 1ª
camada com PDFs, colapsar cópias irmãs ("… - Copia") por senha (1 anexo por
guia) e manter o comportamento da pasta folha colada direto (regressão).
"""
import os

import pytest

from routes.lotes import (
    _expandir_caminhos_anexos,
    ANEXO_EXPANSAO_PROFUNDIDADE,
)


def _mkpdf(pasta, nome, conteudo=b"%PDF-1.4\n"):
    os.makedirs(pasta, exist_ok=True)
    with open(os.path.join(pasta, nome), "wb") as f:
        f.write(conteudo)


class TestPastaFolhaNivelProprio:
    def test_pasta_com_pdfs_no_nivel_nao_desce(self, tmp_path):
        folha = tmp_path / "unificado"
        _mkpdf(folha, "joao12345678901.pdf")
        _mkpdf(folha, "maria98765432109.pdf")
        _mkpdf(folha, "planilha.xlsx")  # não-PDF: ignorado

        arquivos, resumo, ignorados = _expandir_caminhos_anexos([str(folha)])

        assert len(arquivos) == 2
        assert resumo[0]["subnivel"] is None
        assert ignorados == 1

    def test_pasta_vazia_sem_subpastas_nada_a_lista(self, tmp_path):
        vazia = tmp_path / "vazia"
        vazia.mkdir()
        arquivos, _resumo, _ign = _expandir_caminhos_anexos([str(vazia)])
        assert arquivos == []


class TestDescidaSubpastas:
    def test_pasta_do_mes_soh_com_subpasta_desce_ate_os_pdfs(self, tmp_path):
        # mês -> LISTAGEM (pdfs 1 nível abaixo)
        _mkpdf(tmp_path / "output" / "LISTAGEM", "joao12345678901.pdf")

        arquivos, resumo, _ign = _expandir_caminhos_anexos([str(tmp_path / "output")])

        assert len(arquivos) == 1
        assert resumo[0]["subnivel"] == 1

    def test_desce_ate_o_limite_de_profundidade(self, tmp_path):
        # pdf exatamente no último nível permitido: 3 descidas (n1 -> n2 -> n3 -> n4)
        fundo = tmp_path / "n1" / "n2" / "n3" / "n4"
        _mkpdf(fundo, "joao12345678901.pdf")
        arquivos, resumo, _ign = _expandir_caminhos_anexos([str(tmp_path / "n1")])
        assert len(arquivos) == 1
        assert resumo[0]["subnivel"] == ANEXO_EXPANSAO_PROFUNDIDADE

        # pdf 1 nível além do limite (4 descidas): não alcança
        fundo_mais = tmp_path / "m1" / "m2" / "m3" / "m4" / "m5"
        _mkpdf(fundo_mais, "joao12345678901.pdf")
        arquivos, _r, _i = _expandir_caminhos_anexos([str(tmp_path / "m1")])
        assert arquivos == []

    def test_pasta_oculta_do_sistema_nao_e_varrida(self, tmp_path):
        _mkpdf(tmp_path / "drive" / "$RECYCLE.BIN", "joao12345678901.pdf")
        _mkpdf(tmp_path / "drive" / "~$lock", "joao12345678901.pdf")
        arquivos, _r, _ign = _expandir_caminhos_anexos([str(tmp_path / "drive")])
        assert arquivos == []


class TestColapsoDeCopias:
    def test_copias_irmaas_colapsam_por_senha(self, tmp_path):
        # cenário real: IPASGO-NOVEMBRO com UNIFICADO e "UNIFICADO - Copia"
        _mkpdf(tmp_path / "mes" / "UNIFICADO", "joao12345678901.pdf")
        _mkpdf(tmp_path / "mes" / "UNIFICADO", "maria98765432109.pdf")
        _mkpdf(tmp_path / "mes" / "UNIFICADO - Copia", "joao12345678901.pdf")
        _mkpdf(tmp_path / "mes" / "UNIFICADO - Copia", "maria98765432109.pdf")

        arquivos, resumo, _ign = _expandir_caminhos_anexos([str(tmp_path / "mes")])

        senhas = [os.path.basename(c) for c in arquivos]
        assert len(arquivos) == 2
        assert sorted(senhas) == ["joao12345678901.pdf", "maria98765432109.pdf"]
        assert resumo[0]["duplicados"] == 2

    def test_pastas_diferentes_mesma_senha_colapsam(self, tmp_path):
        _mkpdf(tmp_path / "a", "joao12345678901.pdf")
        _mkpdf(tmp_path / "b", "joao12345678901.pdf")

        arquivos, resumo, _ign = _expandir_caminhos_anexos([str(tmp_path / "a"), str(tmp_path / "b")])

        assert len(arquivos) == 1
        assert sum(e["duplicados"] for e in resumo) == 1


class TestAvulsos:
    def test_avulso_com_aspas_e_repetido_deduplica_por_caminho(self, tmp_path):
        _mkpdf(tmp_path, "joao12345678901.pdf")
        caminho = str(tmp_path / "joao12345678901.pdf")

        arquivos, _r, _i = _expandir_caminhos_anexos([f'"{caminho}"', caminho])

        assert len(arquivos) == 1
        assert arquivos[0] == caminho

    def test_avulso_nao_pdf_mantido_para_validacao_mostrar_motivo(self, tmp_path):
        _mkpdf(tmp_path, "planilha.xlsx", conteudo=b"xx")
        arquivos, _r, _i = _expandir_caminhos_anexos([str(tmp_path / "planilha.xlsx")])
        assert len(arquivos) == 1  # validação (senha/nome) é papel do endpoint

    def test_entradas_vazias_e_aspas_solas_sao_ignoradas(self):
        arquivos, resumo, _ign = _expandir_caminhos_anexos(["", '""', "   "])
        assert arquivos == []
        assert resumo == []


class TestTruncamento:
    def test_freio_de_seguranca_marcado_no_resumo(self, tmp_path, monkeypatch):
        import routes.lotes as lotes_mod
        monkeypatch.setattr(lotes_mod, "ANEXO_EXPANSAO_MAX_ARQUIVOS", 3)
        pasta = tmp_path / "lote"
        for i in range(5):
            _mkpdf(pasta, f"pac{i:02d}1234567890{i}.pdf")

        arquivos, resumo, _ign = _expandir_caminhos_anexos([str(pasta)])

        assert len(arquivos) == 3
        assert resumo[0].get("truncado") is True


@pytest.mark.parametrize("caminho_relativo", [
    pytest.param("OUTPUT", id="pasta-pai-outubro"),
    pytest.param("OUTPUT/LISTAGEM", id="pasta-folha"),
])
def test_expansao_caminhos_validos(caminho_relativo, tmp_path):
    """Pasta pai e pasta folha produzem o MESMO conjunto de PDFs."""
    _mkpdf(tmp_path / "OUTPUT" / "LISTAGEM", "joao12345678901.pdf")
    _mkpdf(tmp_path / "OUTPUT" / "LISTAGEM", "maria98765432109.pdf")

    arquivos, _r, _ign = _expandir_caminhos_anexos([str(tmp_path / caminho_relativo)])

    assert len(arquivos) == 2

"""
QA — Backend Faturamento AMIL:
  - Regressão _rotina_nao_importavel (op5_importar_faturamento não pode ser descartada pelo prefixo op5_)
  - AmilPeriodoLoteStrategy (tipo_formulario, rotina_sync, cancelamento_local)
  - Validação de horário em routes/lotes._validar_hora_hhmm
  - Código AMIL por CBO (multi-CBO: um código por CBO no portal — migration 0122)
"""
import os
import sys
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from services.guias_sync_service import _rotina_nao_importavel
from services.lote_strategy import get_lote_strategy, AmilPeriodoLoteStrategy
from services.amil_faturamento_service import codigo_amil_para_cbo, merge_codigo_por_cbo
from routes.lotes import _validar_hora_hhmm


def test_rotina_op5_amil_nao_eh_descartada_como_impressao():
    assert _rotina_nao_importavel("op5_importar_faturamento") is False
    assert _rotina_nao_importavel("op5_faturamento") is False
    # Legado IPASGO de impressão continua ignorado
    assert _rotina_nao_importavel("op5_impress_guia") is True
    assert _rotina_nao_importavel("op5_imprimir_guia") is True


def test_strategy_lote_amil_resolucao():
    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = (9,)
    strat = get_lote_strategy(db, 9)
    assert isinstance(strat, AmilPeriodoLoteStrategy)
    assert strat.tipo_formulario == "periodo"
    assert strat.rotina_sync == "op5_importar_faturamento"
    assert strat.cancelamento_local is True


def test_validar_hora_hhmm():
    assert _validar_hora_hhmm("08:30", "hora_inicio") == "08:30"
    assert _validar_hora_hhmm("", "hora_inicio") is None
    with pytest.raises(HTTPException):
        _validar_hora_hhmm("25:99", "hora_inicio")
    with pytest.raises(HTTPException):
        _validar_hora_hhmm("8:30", "hora_inicio")


def test_codigo_amil_para_cbo_prefere_par_do_item():
    """Multi-CBO: o código enviado é o do CBO do contexto do item, não o da linha."""
    mapa = {"251545": "857475", "239425": "861300"}
    assert codigo_amil_para_cbo("857475", mapa, "239425") == "861300"
    assert codigo_amil_para_cbo("857475", mapa, "251545") == "857475"
    # CBO com zero à esquerda preservado (chave texto)
    assert codigo_amil_para_cbo(None, {"223605": "76635"}, "223605") == "76635"


def test_codigo_amil_para_cbo_fallback():
    """Sem par no mapa (ou mapa ausente/inválido) → codigo_amil da linha."""
    mapa = {"239425": "861300"}
    assert codigo_amil_para_cbo("857475", mapa, "251545") == "857475"  # CBO fora do mapa
    assert codigo_amil_para_cbo("857475", mapa, "") == "857475"         # sem CBO do item
    assert codigo_amil_para_cbo("857475", None, "251545") == "857475"   # sem mapa
    assert codigo_amil_para_cbo("857475", "não-dict", "251545") == "857475"
    assert codigo_amil_para_cbo(None, {}, "251545") is None             # nada conhecido
    # pós-normalização AMIL (código único): mapa com 1 par → casa qualquer CBO novo? NÃO —
    # fallback é SEMPRE o codigo_amil (único) quando o par exato não existe
    assert codigo_amil_para_cbo("999999", {"251545": "857475"}, "251545") == "857475"


def test_merge_codigo_por_cbo():
    base = {"251545": "857475"}
    m = merge_codigo_por_cbo(base, "239425", "861300")
    assert m == {"251545": "857475", "239425": "861300"}
    assert base == {"251545": "857475"}  # não muta o mapa original
    # sobrescreve par do mesmo CBO
    assert merge_codigo_por_cbo(base, "251545", "111222") == {"251545": "111222"}
    # par sem CBO ou sem código → devolve CÓPIA do mapa atual (reatribuição inofensiva)
    assert merge_codigo_por_cbo(base, "", "1") == base
    assert merge_codigo_por_cbo(base, "223605", None) == base
    assert merge_codigo_por_cbo(None, "223605", "76635") == {"223605": "76635"}


def test_verificar_job_sync_lote_ativo_bloqueia_duplicidade():
    import pytest
    from fastapi import HTTPException
    from types import SimpleNamespace
    from routes.jobs import _verificar_job_sync_lote_ativo

    class FakeQuery:
        def __init__(self, rows):
            self._rows = rows

        def filter(self, *args, **kwargs):
            return self

        def all(self):
            return self._rows

    class FakeDB:
        def __init__(self, rows):
            self._rows = rows

        def query(self, *args):
            return FakeQuery(self._rows)

    # 1. Job ativo para o mesmo lote -> 409
    db_bloqueado = FakeDB([
        SimpleNamespace(id=29272, status="processing", attempts=1, params='{"id_lote_interno": 309}'),
    ])
    with pytest.raises(HTTPException) as exc:
        _verificar_job_sync_lote_ativo(
            db_bloqueado, user_id=1, id_convenio=9,
            rotina="op5_importar_faturamento",
            params_raw='{"id_lote_interno": 309}',
        )
    assert exc.value.status_code == 409
    assert "29272" in exc.value.detail

    # 2. Job de outro lote -> permitido
    db_outro_lote = FakeDB([
        SimpleNamespace(id=29272, status="pending", attempts=0, params='{"id_lote_interno": 999}'),
    ])
    _verificar_job_sync_lote_ativo(
        db_outro_lote, user_id=1, id_convenio=9,
        rotina="op5_importar_faturamento",
        params_raw='{"id_lote_interno": 309}',
    )

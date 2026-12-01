"""
QA — Backend Faturamento AMIL:
  - Regressão _rotina_nao_importavel (op5_importar_faturamento não pode ser descartada pelo prefixo op5_)
  - AmilPeriodoLoteStrategy (tipo_formulario, rotina_sync, cancelamento_local)
  - Validação de horário em routes/lotes._validar_hora_hhmm
"""
import os
import sys
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from services.guias_sync_service import _rotina_nao_importavel
from services.lote_strategy import get_lote_strategy, AmilPeriodoLoteStrategy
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

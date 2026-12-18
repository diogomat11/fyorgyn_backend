"""Estratégia do integrador Evoluir (id_integrador=100, espaço W).

Domínio pacientes/PTS/faturamento: OPs canônicas registradas no catálogo
(op1/op4/op5/op6/op7). Onda 2: `importar_catalogo` ativa (areas/profissionais/
pacientes → fila de de-para, D5/DEV-10). OPs do domínio AGENDA (sincronizar/
confirmar/faltar) seguem 403 — o portal não expõe endpoints de agenda
(backlog E1–E4 do plano_integradores_agendamento §12.2).
"""
from models import Job
from services.integrador_strategy.base import IntegradorAgendamentoStrategy


class EvoluirStrategy(IntegradorAgendamentoStrategy):
    id_integrador = 100
    sigla = "EVOLUIR"

    # OPs de escrita (confirmar/faltar): base já responde 403 — endpoints de
    # escrita da agenda ainda a mapear (mapa_agenda_2026-12.md, fase seguinte).

    def importar_catalogo(self, user_id: int, dias_passados: int = 90,
                          dias_futuros: int = 90, **kw) -> Job:
        """Estágio 1 do de-para (D5/DEV-10): catálogo areas/profissionais/pacientes."""
        params_dict = {"max_pacientes_paginas": kw.get("max_pacientes_paginas", 10)}
        return self._criar_job("importar_catalogo", user_id, params_dict)

    def sincronizar_agendamentos(self, user_id: int, data_inicio=None, data_fim=None,
                                 id_paciente: str = "0") -> Job:
        """Onda 2 (DEV-11): sincroniza a grade do Evoluir — OP9, nasce no de-para (D8)."""
        params_dict = {
            "data_inicio": data_inicio.strftime("%Y-%m-%d") if data_inicio else None,
            "data_fim": data_fim.strftime("%Y-%m-%d") if data_fim else None,
            "id_paciente": id_paciente or "0",
        }
        return self._criar_job("sincronizar_agendamentos", user_id, params_dict)

    def consumir_resultado(self, job: Job, synced_counts: dict = None) -> None:
        from services.guias_sync_service import _consume_evoluir
        _consume_evoluir(self.db, job, synced_counts or {"jobs_processed": 0, "inserted": 0,
                                                         "updated": 0, "skipped": 0})

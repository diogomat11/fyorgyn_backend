"""Estratégia do integrador Evoluir (id_integrador=100, espaço W).

Domínio pacientes/PTS/faturamento: OPs canônicas registradas no catálogo
(op1/op4/op5/op6/op7 + importar_catalogo, D5/DEV-10). Onda Fase 2 do plano
Evoluir (E-20..E-43): escrita na agenda — falta (OP11), remover falta (OP12) e
confirmar (OP10), sobre os endpoints validados ao vivo em
Local_worker/docs/fluxos/100-evoluir/mapa_agenda_escrita_2026-12.md. A
identidade para o portal é a CHAVE COMPLETA (D-E1): o job leva os descritores
do agendamento e o worker casa com a grade do dia.

De-para do motivo (D-E4): o hub conhece `motivos_faltas.id` (canônico); o UUID
do tipo de falta no portal vem do vínculo ativo em `integracao_mapeamentos`
(entidade `motivo_falta`) — sem vínculo → 422 orientado (fila do de-para).
"""
from fastapi import HTTPException

from models import Agendamento, Job
from services.integrador_strategy.base import IntegradorAgendamentoStrategy


class EvoluirStrategy(IntegradorAgendamentoStrategy):
    id_integrador = 100
    sigla = "EVOLUIR"

    # OP10/OP12 (confirmar/remover falta): E-32/E-42 — base segue 403 até lá.

    def _descritores_ou_400(self, user_id: int, portal_ids: list) -> list:
        """Agendamentos do tenant e DESTE integrador, na ordem pedida (D-E7: nunca 101)."""
        if not portal_ids:
            raise HTTPException(status_code=400, detail="Nenhum agendamento selecionado.")
        ags = self.db.query(Agendamento).filter(
            Agendamento.user_id == user_id,
            Agendamento.id_integrador == self.id_integrador,
            Agendamento.id_agendamento.in_(portal_ids),
        ).all()
        por_id = {ag.id_agendamento: ag for ag in ags}
        faltando = [pid for pid in portal_ids if pid not in por_id]
        if faltando:
            raise HTTPException(
                status_code=400,
                detail=f"Agendamento(s) {faltando[:5]} não encontrados para este tenant/integrador."
            )
        descritores = []
        for pid in portal_ids:
            ag = por_id[pid]
            descritores.append({
                "id": ag.id,
                "Nome_Paciente": ag.Nome_Paciente,
                "data": ag.data.strftime("%Y-%m-%d") if ag.data else "",
                "hora_inicio": ag.hora_inicio.strftime("%H:%M") if ag.hora_inicio else "",
                "sala": ag.sala or "",
                "Nome_profissional": ag.Nome_profissional or "",
            })
        return descritores

    def _tipo_falta_ou_422(self, user_id: int, motivo_canonico_id) -> str:
        """UUID do tipo de falta no portal via de-para (D-E4). Sem vínculo → 422 orientado."""
        if not motivo_canonico_id:
            raise HTTPException(
                status_code=422,
                detail="Informe o motivo da falta (motivo_falta_id)."
            )
        from services.mapeamento_service import id_externo_do_canonico
        id_externo = id_externo_do_canonico(self.db, user_id, self.id_integrador,
                                            "motivo_falta", motivo_canonico_id)
        if not id_externo:
            raise HTTPException(
                status_code=422,
                detail="Este motivo de falta não está vinculado ao Evoluir no de-para "
                       "(Gestão de Mapeamentos → entidade motivo_falta). Vincule-o e tente novamente."
            )
        return id_externo

    def importar_catalogo(self, user_id: int, dias_passados: int = 90,
                          dias_futuros: int = 90, **kw) -> Job:
        """Estágio 1 do de-para (D5/DEV-10): catálogo areas/profissionais/pacientes."""
        params_dict = {"max_pacientes_paginas": kw.get("max_pacientes_paginas", 10)}
        return self._criar_job("importar_catalogo", user_id, params_dict)

    def sincronizar_agendamentos(self, user_id: int, data_inicio=None, data_fim=None,
                                 id_paciente: str = "0") -> Job:
        """Onda 2 (DEV-11): sincroniza a grade do Evoluir — OP9, nasce no de-para (D8).

        V5.2: passa `plano_detalhe_ids` — os id_externo das linhas da janela que estão
        SEM convênio (pendentes no de-para) — para o worker buscar o plano deles no
        detalhe do portal (o heal progride sem repetir sempre os mesmos itens).
        Particionamento (diretriz PO 30/12): janela > 1 dia vira **um job por dia**
        — progresso visível, distribuição na frota e jobs ~minutos em vez de horas.
        Retorna o ÚLTIMO job criado (o primeiro a concluir é o dia mais recente)."""
        from datetime import datetime, timedelta

        di = data_inicio.strftime("%Y-%m-%d") if data_inicio else None
        df = data_fim.strftime("%Y-%m-%d") if data_fim else None

        fatias = []
        if di and df:
            try:
                d_ini = datetime.strptime(di, "%Y-%m-%d").date()
                d_fim = datetime.strptime(df, "%Y-%m-%d").date()
                dia = d_ini
                while dia <= d_fim:
                    fatias.append(dia.strftime("%Y-%m-%d"))
                    dia += timedelta(days=1)
            except ValueError:
                fatias = []

        if not fatias:  # datas ausentes/inválidas: job único (worker aplica o default)
            params_dict = {"data_inicio": di, "data_fim": df, "id_paciente": id_paciente or "0"}
            return self._criar_job("sincronizar_agendamentos", user_id, params_dict)

        ultimo = None
        for fatia in fatias:
            params_dict = {
                "data_inicio": fatia,
                "data_fim": fatia,
                "id_paciente": id_paciente or "0",
                "plano_detalhe_ids": self._ids_pendentes_de_plano(user_id, fatia),
            }
            ultimo = self._criar_job("sincronizar_agendamentos", user_id, params_dict)
        return ultimo

    def _ids_pendentes_de_plano(self, user_id: int, dia: str, limite: int = 500) -> list:
        """id_externo (chave composta nome|data|sala|prof) das linhas do dia SEM
        convênio (pendentes no de-para) — o worker busca o plano delas no detalhe do
        portal e o próximo sync resolve o convênio. Mais recentes primeiro (teto
        `limite` por job; id desempata na partição diária, mesma data)."""
        q = self.db.query(Agendamento.id_externo).filter(
            Agendamento.user_id == user_id,
            Agendamento.id_integrador == self.id_integrador,
            Agendamento.id_convenio.is_(None),
            Agendamento.id_externo.isnot(None),
            Agendamento.data == dia,
        ).order_by(Agendamento.data.desc(), Agendamento.id.desc())
        ids = [r[0] for r in q.all() if r[0]]
        return ids[:limite]

    # ── OP11 registrar_falta (E-22/D-E4) ─────────────────────────────────────
    def registrar_falta(self, user_id: int, portal_ids: list, id_paciente=None,
                        motivo_mapeado=None, doc_justificativa=None, **kw) -> Job:
        """Falta no Evoluir — OP11 (`op11_registrar_falta`).

        `motivo_mapeado` é CLMF (101) e é ignorado aqui: o Evoluir resolve o UUID
        do tipo de falta pelo de-para `motivo_falta`, usando o ID canônico que a
        rota passa em `kw["motivo_canonico_id"]` (motivos_faltas.id). Sem vínculo
        ativo → 422 orientado (fila do de-para). `id_paciente` não é usado
        (identidade = chave completa dos descritores)."""
        self._rotina_para("registrar_falta")  # gate do catálogo PRIMEIRO: 403 se inativa (D-E5)
        tipo_falta_id = self._tipo_falta_ou_422(user_id, kw.get("motivo_canonico_id"))
        params_dict = {
            "agendamentos": self._descritores_ou_400(user_id, portal_ids),
            "tipo_falta_id": tipo_falta_id,
            "confirmar": True,
            "justificativa": doc_justificativa or None,
        }
        return self._criar_job("registrar_falta", user_id, params_dict)

    # ── OP12 remover_falta (E-32/D-E6: par obrigatório da OP11) ─────────────
    def remover_falta(self, user_id: int, portal_ids: list, id_paciente=None,
                      data_inicial=None, data_final=None, **kw) -> Job:
        """Remove falta no Evoluir — OP12 (`op12_remover_falta`).

        `data_inicial`/`data_final`/`id_paciente` são parâmetros do contrato CLMF
        (101) e são ignorados aqui (identidade = chave completa dos descritores;
        o portal devolve o item para `nova`, validado ao vivo)."""
        self._rotina_para("remover_falta")  # gate do catálogo PRIMEIRO: 403 se inativa (D-E5)
        params_dict = {
            "agendamentos": self._descritores_ou_400(user_id, portal_ids),
            "confirmar": True,
        }
        return self._criar_job("remover_falta", user_id, params_dict)

    # ── OP10 confirmar_agendamento (E-42) ────────────────────────────────────
    def confirmar_agendamentos(self, user_id: int, portal_ids: list, remover: bool = False, **kw) -> Job:
        """Confirma (ou desfaz a confirmação com `remover=True`) no Evoluir —
        OP10 (`op10_confirmar_agendamento`). A OP escolhe o endpoint pela flag
        (confirmar → `confirmada`; remover → `remover-confirmacao` → `nova`)."""
        self._rotina_para("confirmar_agendamento")  # gate do catálogo PRIMEIRO: 403 se inativa (D-E5)
        params_dict = {
            "agendamentos": self._descritores_ou_400(user_id, portal_ids),
            "confirmar": True,
            "remover": bool(remover),
        }
        return self._criar_job("confirmar_agendamento", user_id, params_dict)

    def consumir_resultado(self, job: Job, synced_counts: dict = None) -> None:
        from services.guias_sync_service import _consume_evoluir
        _consume_evoluir(self.db, job, synced_counts or {"jobs_processed": 0, "inserted": 0,
                                                         "updated": 0, "skipped": 0})

"""E-22 (plano_evoluir_implantacao_ops.md §5) — estratégia OP11 + consumer de escrita.

Cobre: EvoluirStrategy.registrar_falta monta o job com descritores (chave completa)
e o UUID do de-para (D-E4); sem vínculo → 422 orientado; ids de outro
tenant/integrador → 400; consumer _sync_evoluir_escrita_agenda aplica só itens ok
efetivos (Falta desvincula guia e zera evolucao_registrada), ignora simulacao/erro/
outro tenant, faz unwrap do envelope do dispatcher e dispara workflow.
Padrão da suíte: db stub (MagicMock), sem banco real; CLMF (101) intocado.
"""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from fastapi import HTTPException

import services.guias_sync_service as gss
from models import Agendamento, IntegracaoMapeamento, Integrador, WorkerIntegrador, WorkerIntegradorOperacao
from services.integrador_strategy.evoluir import EvoluirStrategy

MOTIVO_UUID = "74790d5e-8ec8-4f95-8718-ac83268e88c1"


def _op1100():
    return SimpleNamespace(id_integrador=100, rotina="op11_registrar_falta",
                           operacao_canonica="registrar_falta", ativo=True)


def _ag(id_hub, id_agendamento, user_id=7, integrador=100):
    return SimpleNamespace(
        id=id_hub, id_agendamento=id_agendamento, user_id=user_id, id_integrador=integrador,
        Nome_Paciente="Teste De Orelhinha E Linguinha", data=SimpleNamespace(strftime=lambda f: "2026-12-28"),
        hora_inicio=SimpleNamespace(strftime=lambda f: "08:00"), sala="Sala 12A",
        Nome_profissional="Bruna Ferreira Lima",
    )


def _db(mapeamento_first=None, agendamentos=None, op_first=None):
    """db stub: rotina ativa do 100, integrador 100→convenio 100, motivo vinculado e ags."""
    db = MagicMock()

    def query(q):
        model = getattr(q, "class_", q)  # coluna (ex.: Integrador.id_convenio) → classe
        m = MagicMock()
        if model is WorkerIntegrador:
            m.filter.return_value.first.return_value = SimpleNamespace(
                id_integrador=100, nome="Evoluir", sigla="EVOLUIR",
                tipo_operacao="agendamento", ativo=True)
        elif model is WorkerIntegradorOperacao:
            m.filter.return_value.first.return_value = op_first or _op1100()
            m.filter.return_value.all.return_value = [op_first or _op1100()]
        elif model is Integrador:
            m.filter.return_value.first.return_value = (100,)
        elif model is IntegracaoMapeamento:
            m.filter.return_value.first.return_value = mapeamento_first
        elif model is Agendamento:
            m.filter.return_value.all.return_value = agendamentos or []
        return m

    db.query.side_effect = query
    return db


class TestEstrategiaRegistrarFalta:

    def test_monta_job_com_descritores_e_uuid_do_depara(self):
        ags = [_ag(501, 10), _ag(502, 11)]
        db = _db(mapeamento_first=SimpleNamespace(id_externo=MOTIVO_UUID), agendamentos=ags)
        job = EvoluirStrategy(db).registrar_falta(
            user_id=7, portal_ids=[10, 11], id_paciente=5,
            motivo_mapeado="2", motivo_canonico_id=33)
        assert job.rotina == "op11_registrar_falta"
        assert job.id_convenio == 100 and job.user_id == 7 and job.status == "pending"
        assert job.params["tipo_falta_id"] == MOTIVO_UUID
        assert job.params["confirmar"] is True
        assert [d["id"] for d in job.params["agendamentos"]] == [501, 502]
        assert job.params["agendamentos"][0] == {
            "id": 501, "Nome_Paciente": "Teste De Orelhinha E Linguinha",
            "data": "2026-12-28", "hora_inicio": "08:00",
            "sala": "Sala 12A", "Nome_profissional": "Bruna Ferreira Lima"}

    def test_sem_vinculo_no_depara_422_orientado(self):
        db = _db(mapeamento_first=None, agendamentos=[_ag(501, 10)])
        with pytest.raises(HTTPException) as exc:
            EvoluirStrategy(db).registrar_falta(7, [10], motivo_canonico_id=33)
        assert exc.value.status_code == 422
        assert "motivo_falta" in exc.value.detail and "Vincule-o" in exc.value.detail

    def test_sem_motivo_canonico_422(self):
        db = _db(agendamentos=[_ag(501, 10)])
        with pytest.raises(HTTPException) as exc:
            EvoluirStrategy(db).registrar_falta(7, [10])
        assert exc.value.status_code == 422

    def test_agendamento_de_outro_tenant_400(self):
        db = _db(mapeamento_first=SimpleNamespace(id_externo=MOTIVO_UUID), agendamentos=[_ag(501, 10)])
        with pytest.raises(HTTPException) as exc:
            EvoluirStrategy(db).registrar_falta(7, [10, 999], motivo_canonico_id=33)
        assert exc.value.status_code == 400
        assert "999" in exc.value.detail


class TestEstrategiaRemoverFalta:
    """E-32 — OP12 (par reverso da OP11; consumer já mapeia nova → A Confirmar)."""

    def test_monta_job_sem_motivo(self):
        op12 = SimpleNamespace(id_integrador=100, rotina="op12_remover_falta",
                               operacao_canonica="remover_falta", ativo=True)
        db = _db(agendamentos=[_ag(501, 10)], op_first=op12)
        job = EvoluirStrategy(db).remover_falta(7, [10], id_paciente=5,
                                                data_inicial="2026-12-28", data_final="2026-12-28")
        assert job.rotina == "op12_remover_falta"
        assert job.id_convenio == 100
        assert job.params["confirmar"] is True
        assert [d["id"] for d in job.params["agendamentos"]] == [501]
        assert "motivo" not in job.params and "tipo_falta_id" not in job.params
        # parâmetros CLMF ignorados sem quebrar
        assert "data_inicial" not in job.params and "id_paciente" not in job.params

    def test_agendamento_fora_do_tenant_400(self):
        db = _db(agendamentos=[_ag(501, 10)])
        with pytest.raises(HTTPException) as exc:
            EvoluirStrategy(db).remover_falta(7, [999])
        assert exc.value.status_code == 400

    def test_403_com_catalogo_inativo(self):
        db = MagicMock()

        def query(q):
            model = getattr(q, "class_", q)
            m = MagicMock()
            if model is WorkerIntegrador:
                m.filter.return_value.first.return_value = SimpleNamespace(
                    id_integrador=100, nome="Evoluir", sigla="EVOLUIR",
                    tipo_operacao="agendamento", ativo=True)
            elif model is WorkerIntegradorOperacao:
                m.filter.return_value.first.return_value = None  # op12 inativa/ausente
            return m

        db.query.side_effect = query
        with pytest.raises(HTTPException) as exc:
            EvoluirStrategy(db).remover_falta(7, [10])
        assert exc.value.status_code == 403


class TestEstrategiaConfirmarAgendamentos:
    """E-42 — OP10 (duas ações: confirmar / remover confirmação via `remover`)."""

    def test_monta_job_confirmar(self):
        op10 = SimpleNamespace(id_integrador=100, rotina="op10_confirmar_agendamento",
                               operacao_canonica="confirmar_agendamento", ativo=True)
        db = _db(agendamentos=[_ag(501, 10)], op_first=op10)
        job = EvoluirStrategy(db).confirmar_agendamentos(7, [10], remover=False)
        assert job.rotina == "op10_confirmar_agendamento"
        assert job.params["confirmar"] is True and job.params["remover"] is False
        assert [d["id"] for d in job.params["agendamentos"]] == [501]

    def test_monta_job_remover(self):
        op10 = SimpleNamespace(id_integrador=100, rotina="op10_confirmar_agendamento",
                               operacao_canonica="confirmar_agendamento", ativo=True)
        db = _db(agendamentos=[_ag(501, 10)], op_first=op10)
        job = EvoluirStrategy(db).confirmar_agendamentos(7, [10], remover=True)
        assert job.params["remover"] is True
        assert job.params["confirmar"] is True  # confirmar aqui = "executar efetivo", não a ação

    def test_agendamento_fora_do_tenant_400(self):
        op10 = SimpleNamespace(id_integrador=100, rotina="op10_confirmar_agendamento",
                               operacao_canonica="confirmar_agendamento", ativo=True)
        db = _db(agendamentos=[_ag(501, 10)], op_first=op10)
        with pytest.raises(HTTPException) as exc:
            EvoluirStrategy(db).confirmar_agendamentos(7, [999])
        assert exc.value.status_code == 400

    def test_403_com_catalogo_inativo(self):
        db = MagicMock()

        def query(q):
            model = getattr(q, "class_", q)
            m = MagicMock()
            if model is WorkerIntegrador:
                m.filter.return_value.first.return_value = SimpleNamespace(
                    id_integrador=100, nome="Evoluir", sigla="EVOLUIR",
                    tipo_operacao="agendamento", ativo=True)
            elif model is WorkerIntegradorOperacao:
                m.filter.return_value.first.return_value = None  # op10 inativa/ausente
            return m

        db.query.side_effect = query
        with pytest.raises(HTTPException) as exc:
            EvoluirStrategy(db).confirmar_agendamentos(7, [10])
        assert exc.value.status_code == 403


class TestParticionamentoSync:
    """Diretriz PO 30/12: janela > 1 dia → um job por dia (progresso visível,
    distribuição na frota); cada partição leva o plano_detalhe_ids do próprio dia."""

    def _db_sync(self, ids_pendentes):
        op9 = SimpleNamespace(id_integrador=100, rotina="op9_sincronizar_agendamento",
                              operacao_canonica="sincronizar_agendamentos", ativo=True)
        db = MagicMock()

        def query(q):
            model = getattr(q, "class_", q)
            m = MagicMock()
            if model is WorkerIntegrador:
                m.filter.return_value.first.return_value = SimpleNamespace(
                    id_integrador=100, nome="Evoluir", sigla="EVOLUIR",
                    tipo_operacao="agendamento", ativo=True)
            elif model is WorkerIntegradorOperacao:
                m.filter.return_value.first.return_value = op9
            elif model is Agendamento:
                # a estratégia consulta Agendamento.id_externo → linhas vêm como tupla
                m.filter.return_value.order_by.return_value.all.return_value = [(i,) for i in ids_pendentes]
                m.filter.return_value.all.return_value = [(i,) for i in ids_pendentes]
            return m

        db.query.side_effect = query
        return db

    def _jobs_criados(self, db):
        return [c.args[0] for c in db.add.call_args_list
                if c.args and c.args[0].__class__.__name__ == "Job"]

    def test_janela_3_dias_cria_3_jobs_diarios(self):
        from datetime import date as _date
        db = self._db_sync(["u1", "u2"])
        ultimo = EvoluirStrategy(db).sincronizar_agendamentos(
            7, data_inicio=_date(2026, 12, 1), data_fim=_date(2026, 12, 3))
        jobs = self._jobs_criados(db)
        assert len(jobs) == 3
        assert [j.params["data_inicio"] for j in jobs] == ["2026-12-01", "2026-12-02", "2026-12-03"]
        assert all(j.params["data_fim"] == j.params["data_inicio"] for j in jobs)
        assert all(j.params["plano_detalhe_ids"] == ["u1", "u2"] for j in jobs)
        assert ultimo is jobs[-1]  # retorna o ÚLTIMO criado (dia mais recente conclui por último)

    def test_janela_1_dia_cria_job_unico(self):
        from datetime import date as _date
        db = self._db_sync([])
        EvoluirStrategy(db).sincronizar_agendamentos(
            7, data_inicio=_date(2026, 12, 5), data_fim=_date(2026, 12, 5))
        jobs = self._jobs_criados(db)
        assert len(jobs) == 1 and jobs[0].params["plano_detalhe_ids"] == []

    def test_sem_datas_job_unico_sem_particao(self):
        db = self._db_sync([])
        EvoluirStrategy(db).sincronizar_agendamentos(7)
        assert len(self._jobs_criados(db)) == 1


class TestConsumerEscritaAgenda:

    def _job(self, resultados, wrapper=False):
        dados = {"status": "ok", "confirmar": True, "resultados": resultados}
        result_data = {"status": "success", "data": dados} if wrapper else dados
        return SimpleNamespace(id=9, user_id=7, rotina="op11_registrar_falta", result_data=result_data)

    def _db_ag(self, ag_ou_none):
        db = MagicMock()

        def query(model):
            m = MagicMock()
            if model is Agendamento:
                m.filter.return_value.first.side_effect = [ag_ou_none]
            return m

        db.query.side_effect = query
        return db

    def test_aplica_falta_desvincula_guia_e_zera_evolucao(self):
        ag = _ag(501, 10)
        ag.Status = "Confirmado"
        ag.execucao_status = "processando"
        ag.evolucao_registrada = True
        ag.numero_guia = "650001"
        db = self._db_ag(ag)
        job = self._job([{"id": 501, "ok": True, "status_antes": "nova", "status_depois": "falta"}])
        with patch.object(gss, "_unlink_guia_if_eligible") as unlink, \
             patch.object(gss, "_trigger_next_workflow_node") as trigger:
            counts = {}
            gss._sync_evoluir_escrita_agenda(db, job, counts)
        assert ag.Status == "Falta" and ag.evolucao_registrada is False
        assert ag.execucao_status == "concluido"
        unlink.assert_called_once()
        trigger.assert_called_once()
        assert counts["escrita_agenda"]["aplicados"] == 1
        db.commit.assert_called_once()

    def test_ignora_simulacao_erro_e_status_desconhecido(self):
        ag = _ag(501, 10)
        db = self._db_ag(ag)
        job = self._job([
            {"id": 501, "ok": True, "status": "simulacao", "payload": {"motivo": MOTIVO_UUID}},
            {"id": 502, "ok": False, "erro": "não encontrado"},
            {"id": 503, "ok": True, "status_depois": "substituida"},
        ])
        with patch.object(gss, "_unlink_guia_if_eligible") as unlink, \
             patch.object(gss, "_trigger_next_workflow_node"):
            counts = {}
            gss._sync_evoluir_escrita_agenda(db, job, counts)
        unlink.assert_not_called()
        assert counts["escrita_agenda"]["aplicados"] == 0
        assert counts["escrita_agenda"]["ignorados"] == 1

    def test_ignora_agendamento_de_outro_tenant(self):
        db = self._db_ag(None)  # query (tenant+integrador) não acha
        job = self._job([{"id": 501, "ok": True, "status_depois": "falta"}])
        with patch.object(gss, "_unlink_guia_if_eligible"), \
             patch.object(gss, "_trigger_next_workflow_node"):
            counts = {}
            gss._sync_evoluir_escrita_agenda(db, job, counts)
        assert counts["escrita_agenda"]["aplicados"] == 0
        assert counts["escrita_agenda"]["ignorados"] == 1

    def test_envelope_do_dispatcher_e_desembrulhado(self):
        ag = _ag(501, 10)
        db = self._db_ag(ag)
        job = self._job([{"id": 501, "ok": True, "status_depois": "nova"}], wrapper=True)
        with patch.object(gss, "_unlink_guia_if_eligible"), \
             patch.object(gss, "_trigger_next_workflow_node"):
            counts = {}
            gss._sync_evoluir_escrita_agenda(db, job, counts)
        assert ag.Status == "A Confirmar"
        assert counts["escrita_agenda"]["aplicados"] == 1

    def test_sem_resultados_so_loga_warn(self):
        db = MagicMock()
        job = self._job([])
        gss._sync_evoluir_escrita_agenda(db, job, {})
        logs = [c.args[0] for c in db.add.call_args_list]
        assert any(getattr(l, "level", "") == "WARN" for l in logs)
        db.commit.assert_not_called()

    def test_consume_evoluir_roteia_op11_para_escrita(self):
        job = SimpleNamespace(id=9, user_id=7, rotina="op11_registrar_falta", result_data={})
        db = MagicMock()
        with patch.object(gss, "_sync_evoluir_escrita_agenda") as escrita:
            gss._consume_evoluir(db, job, {})
        escrita.assert_called_once()

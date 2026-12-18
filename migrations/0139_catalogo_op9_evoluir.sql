-- ============================================================
-- Migration 0139: OP canônica sincronizar_agendamentos para o Evoluir (100)
-- Plano: backend/docs/plano_estrategia_mapeamento_integracoes.md (onda 2, mapa_agenda_2026-12.md)
-- Depende de: 0103 (catálogo canônico), 0135 (id_convenio nullable)
--
-- Rotina física op9_sincronizar_agendamentos (op8 já é relatórios médicos).
-- O espelho public NASCE SEM id_convenio — primeiro uso prático do relax da 0135 (D10):
-- integrador tipo agendamento não precisa de convênio de fachada.
--
-- Idempotente: NOT EXISTS guards. Rollback: DELETE das 2 linhas (N3).
-- Política D11: aplicar NO LOCAL primeiro; produção só com autorização expressa do PO.
-- ============================================================

INSERT INTO worker.integrador_operacoes
    (id_integrador, rotina, operacao_canonica, descricao, tipo_processamento, ativo, modo_execucao)
SELECT 100, 'op9_sincronizar_agendamentos', 'sincronizar_agendamentos',
       'Sincroniza agendamentos da grade do Evoluir (listagem -> detalhe) para o HUB via de-para',
       'local', TRUE, 'automatico'
WHERE NOT EXISTS (
    SELECT 1 FROM worker.integrador_operacoes
    WHERE id_integrador = 100 AND rotina = 'op9_sincronizar_agendamentos'
);

INSERT INTO public.integrador_operacoes
    (id_integrador, rotina, operacao_canonica, descricao, tipo_processamento, ativo, ordem)
SELECT 100, 'op9_sincronizar_agendamentos', 'sincronizar_agendamentos',
       'Espelho público: OP9 de sincronização de agendamentos do Evoluir (sem convênio de fachada — D10)',
       'local', TRUE, 9
FROM public.integradores i
WHERE i.id_integrador = 100
  AND NOT EXISTS (
    SELECT 1 FROM public.integrador_operacoes
    WHERE id_integrador = 100 AND rotina = 'op9_sincronizar_agendamentos'
);

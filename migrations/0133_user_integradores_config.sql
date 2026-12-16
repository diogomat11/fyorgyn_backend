-- ============================================================
-- Migration 0133: config JSONB por tenant×integrador (comportamento por tenant)
-- Plano: backend/docs/plano_estrategia_mapeamento_integracoes.md (D6, DEV-02)
-- Depende de: 0085/0102 (user_integradores, espaços de ID)
--
-- Chaves sugeridas (§D6): auto_criar_jobs, cron_habilitado, cron_horario, cron_fuso,
-- unidades_permitidas, janela_agendamento_dias, acoes_desabilitadas.
-- O tenant só REDUZ a janela de capacidades (catálogo ∩ habilitado ∩ config).
--
-- Idempotente: IF NOT EXISTS (aditivo).
-- Rollback: ALTER TABLE public.user_integradores DROP COLUMN config (após validar que nenhum fluxo depende dela).
-- Política D11: aplicar NO LOCAL primeiro; produção só com autorização expressa do PO.
-- ============================================================

ALTER TABLE public.user_integradores
    ADD COLUMN IF NOT EXISTS config JSONB NOT NULL DEFAULT '{}'::jsonb;

COMMENT ON COLUMN public.user_integradores.config IS
    'Config de comportamento por tenant×integrador (D6): auto_criar_jobs, cron_habilitado, unidades_permitidas, acoes_desabilitadas...';

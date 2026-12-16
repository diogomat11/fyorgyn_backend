-- ============================================================
-- Migration 0138: identidade do agendamento por (tenant, integrador, id externo)
-- Plano: backend/docs/plano_estrategia_mapeamento_integracoes.md (D8, Fase 3 passo 1)
-- Depende de: 0029 (agendamentos), 0102 (espaços de ID)
--
-- HOJE a PK é o schedule_id externo GLOBAL — colide assim que um 2º integrador
-- sincronizar agendamentos (Evoluir onda 2 / sistema próprio). Este passo prepara
-- o terreno SEM trocar a PK (troca de PK fica para o passo final de D8, quando os
-- consumers forem migrados):
--   1. `id` BIGSERIAL  = surrogate do HUB (consumers migram gradualmente);
--   2. `id_integrador` = origem do agendamento (backfill 101: hoje só o CLMF escreve;
--      o Evoluir setará o próprio quando DEV-11 destravar);
--   3. unique composto (COALESCE(user_id,0), id_integrador, id_agendamento) =
--      guard visível contra colisão (IntegrityError explícito em vez de sobrescrita silenciosa).
--
-- Idempotente: IF NOT EXISTS / WHERE NOT EXISTS. Rollback (N3): DROP INDEX ux; DROP COLUMN id, id_integrador.
-- Política D11: aplicar NO LOCAL primeiro; produção só com autorização expressa do PO.
-- ============================================================

ALTER TABLE public.agendamentos ADD COLUMN IF NOT EXISTS id_integrador INTEGER;

-- Backfill: única origem de agendamentos hoje é o CLMF (101, espaço W)
UPDATE public.agendamentos SET id_integrador = 101 WHERE id_integrador IS NULL;

ALTER TABLE public.agendamentos ADD COLUMN IF NOT EXISTS id BIGSERIAL;

CREATE INDEX IF NOT EXISTS ix_agendamentos_hub_id ON public.agendamentos (id);

CREATE UNIQUE INDEX IF NOT EXISTS ux_agendamentos_tenant_integrador_externo
    ON public.agendamentos (COALESCE(user_id, 0), id_integrador, id_agendamento);

COMMENT ON COLUMN public.agendamentos.id IS
    'Surrogate do HUB (D8). PK continua id_agendamento até a consolidação final.';
COMMENT ON COLUMN public.agendamentos.id_integrador IS
    'Integrador de origem (espaço W). Backfill 101 = CLMF; Evoluir setará o próprio na onda 2.';

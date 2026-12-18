-- ============================================================
-- Migration 0140: D8 passo FINAL — PK do agendamento vira o surrogate do HUB
-- Plano: backend/docs/plano_estrategia_mapeamento_integracoes.md (D8)
-- Depende de: 0138 (surrogate id + id_integrador + guard)
--
-- Motivação imediata: agendamentos do EVOLUIR têm id UUID (string) — não cabem
-- no id_agendamento INTEGER. Com a PK no surrogate `id`:
--   - CLMF continua usando id_agendamento (INT) espelhado em id_externo;
--   - Evoluir usa id_externo = UUID com id_agendamento = surrogate (chave do frontend);
--   - identidade única universal: (user_id, id_integrador, id_externo).
--
-- FKs que referenciam agendamentos(id_agendamento) — derrubadas e recriadas
-- para rebind na nova UNIQUE constraint:
--   faturamento_lotes_agendamento_id_fkey   (agendamento_id) ON DELETE SET NULL
--   lote_agendamento_itens_id_agendamento_fkey (id_agendamento) ON DELETE CASCADE
--   protocolo_itens_agendamento_id_fkey     (agendamento_id) ON DELETE SET NULL
--
-- Idempotente: guards DO $$ / IF NOT EXISTS / WHERE NOT EXISTS / IF EXISTS.
-- Rollback (N3): recriar PK em id_agendamento (requer dedup prévia) — documentado,
-- não esperado: o estado final do D8 é este.
-- Política D11: aplicar NO LOCAL primeiro; produção só com autorização expressa do PO.
-- ============================================================

-- 1. Coluna de identidade externa universal (TEXT aceita INT-espelho e UUID)
ALTER TABLE public.agendamentos ADD COLUMN IF NOT EXISTS id_externo TEXT;

-- 2. Backfill: CLMF espelha o schedule_id numérico
UPDATE public.agendamentos
   SET id_externo = id_agendamento::text
 WHERE id_externo IS NULL AND id_agendamento IS NOT NULL;

-- 3. UNIQUE constraint em id_agendamento (substitui a PK como âncora das FKs;
--    NULLs ficam permitidos — multiple NULLs em UNIQUE no Postgres)
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'uq_agendamentos_id_agendamento'
          AND conrelid = 'public.agendamentos'::regclass
    ) THEN
        ALTER TABLE public.agendamentos
            ADD CONSTRAINT uq_agendamentos_id_agendamento UNIQUE (id_agendamento);
    END IF;
END $$;

-- 4. Derruba as FKs que dependem da PK antiga (recriadas no fim, rebinding na UNIQUE)
ALTER TABLE public.faturamento_lotes   DROP CONSTRAINT IF EXISTS faturamento_lotes_agendamento_id_fkey;
ALTER TABLE public.lote_agendamento_itens DROP CONSTRAINT IF EXISTS lote_agendamento_itens_id_agendamento_fkey;
ALTER TABLE public.protocolo_itens     DROP CONSTRAINT IF EXISTS protocolo_itens_agendamento_id_fkey;

-- 5. Troca da PK: id_agendamento (INT) -> id (BIGINT surrogate)
DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'agendamentos_pkey'
          AND conrelid = 'public.agendamentos'::regclass
          AND pg_get_constraintdef(oid) LIKE '%id_agendamento%'
    ) THEN
        ALTER TABLE public.agendamentos DROP CONSTRAINT agendamentos_pkey;
    END IF;
END $$;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'agendamentos_pkey'
          AND conrelid = 'public.agendamentos'::regclass
    ) THEN
        ALTER TABLE public.agendamentos ADD CONSTRAINT agendamentos_pkey PRIMARY KEY (id);
    END IF;
END $$;

-- 6. Recria as FKs (agora rebind na uq_agendamentos_id_agendamento)
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'faturamento_lotes_agendamento_id_fkey') THEN
        ALTER TABLE public.faturamento_lotes
            ADD CONSTRAINT faturamento_lotes_agendamento_id_fkey
            FOREIGN KEY (agendamento_id) REFERENCES public.agendamentos(id_agendamento) ON DELETE SET NULL;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'lote_agendamento_itens_id_agendamento_fkey') THEN
        ALTER TABLE public.lote_agendamento_itens
            ADD CONSTRAINT lote_agendamento_itens_id_agendamento_fkey
            FOREIGN KEY (id_agendamento) REFERENCES public.agendamentos(id_agendamento) ON DELETE CASCADE;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'protocolo_itens_agendamento_id_fkey') THEN
        ALTER TABLE public.protocolo_itens
            ADD CONSTRAINT protocolo_itens_agendamento_id_fkey
            FOREIGN KEY (agendamento_id) REFERENCES public.agendamentos(id_agendamento) ON DELETE SET NULL;
    END IF;
END $$;

ALTER TABLE public.agendamentos ALTER COLUMN id_agendamento DROP NOT NULL;

-- 7. Identidade universal nova (fonte primária a partir de agora):
--    (user_id, id_integrador, id_externo) — CLMF espelha o schedule_id;
--    Evoluir usa o UUID do portal. Substitui o guard de expressão da 0138.
--    Não-parcial: NULLs são distintos entre si e o ON CONFLICT da OP9 infere
--    o índice diretamente (sem index_where) — ajuste local 2026-12-17.
DROP INDEX IF EXISTS ux_agendamentos_tenant_integrador_externo;

CREATE UNIQUE INDEX IF NOT EXISTS ux_agendamentos_integrador_externo
    ON public.agendamentos (user_id, id_integrador, id_externo);

COMMENT ON COLUMN public.agendamentos.id_externo IS
    'Identidade no portal de origem (D8): espelho do schedule_id (CLMF) ou UUID (Evoluir). Único por (user_id, id_integrador).';
COMMENT ON CONSTRAINT agendamentos_pkey ON public.agendamentos IS
    'D8 final: PK = surrogate id do HUB; id_agendamento (INT) é legado/CLMF ou espelho do surrogate (portal-UUID).';

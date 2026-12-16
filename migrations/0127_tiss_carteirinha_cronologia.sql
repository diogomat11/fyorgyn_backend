-- Migration 0127: TISS — campos de beneficiário (CNS/validade) + cronologia NOT VALID
-- ═════════════════════════════════════════════════════════════════════════════
-- Objetivo (diagnóstico F0 P-03/P-04):
--   1. `carteirinhas.cns` + `validade_carteirinha` — campos TISS ausentes
--      (E-13: colunas inexistentes; nullable, captura gradual pela aplicação).
--   2. CHECKs de cronologia em `base_guias` e `solicitacoes`
--      (Solicitação ≤ Autorização ≤ Validade — auditoria anti-glosa TISS).
--      Criados **NOT VALID** (N2/Norma E5: proibir linhas novas inválidas sem
--      tocar as 3.260 históricas — saneamento e VALIDATE são da E8/E9, com
--      backfill documentado). NOT VALID: valida só linhas novas/atualizadas.
-- Dependências: carteirinhas (0001), base_guias (0001+), solicitacoes (0068).
-- Rollback: aditivo; reversão = ignorar (N2).
-- Idempotente: ADD COLUMN IF NOT EXISTS + DO $$ por nome de constraint.
-- Em produção (E9): cria colunas/CHECKs; as 3.260 linhas históricas continuam
-- legíveis (NOT VALID) até o saneamento de E9 com validação posterior.

-- ── 1. Beneficiário TISS ────────────────────────────────────────────────────
ALTER TABLE public.carteirinhas ADD COLUMN IF NOT EXISTS cns TEXT;
ALTER TABLE public.carteirinhas ADD COLUMN IF NOT EXISTS validade_carteirinha DATE;

-- ── 2. Cronologia (NOT VALID → saneamento E8/E9 → VALIDATE) ────────────────
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint
                   WHERE conrelid = 'public.base_guias'::regclass
                     AND conname = 'chk_base_guias_cronologia') THEN
        ALTER TABLE public.base_guias
        ADD CONSTRAINT chk_base_guias_cronologia
        CHECK (
            data_autorizacao IS NULL OR data_solicitacao IS NULL
            OR data_autorizacao >= data_solicitacao
        ) NOT VALID;
    END IF;

    IF NOT EXISTS (SELECT 1 FROM pg_constraint
                   WHERE conrelid = 'public.base_guias'::regclass
                     AND conname = 'chk_base_guias_validade') THEN
        ALTER TABLE public.base_guias
        ADD CONSTRAINT chk_base_guias_validade
        CHECK (
            validade IS NULL OR data_autorizacao IS NULL
            OR validade >= data_autorizacao
        ) NOT VALID;
    END IF;

    IF NOT EXISTS (SELECT 1 FROM pg_constraint
                   WHERE conrelid = 'public.solicitacoes'::regclass
                     AND conname = 'chk_solicitacoes_cronologia') THEN
        ALTER TABLE public.solicitacoes
        ADD CONSTRAINT chk_solicitacoes_cronologia
        CHECK (
            data_autorizacao IS NULL OR data_solicitacao IS NULL
            OR data_autorizacao >= data_solicitacao
        ) NOT VALID;
    END IF;

    IF NOT EXISTS (SELECT 1 FROM pg_constraint
                   WHERE conrelid = 'public.solicitacoes'::regclass
                     AND conname = 'chk_solicitacoes_validade') THEN
        ALTER TABLE public.solicitacoes
        ADD CONSTRAINT chk_solicitacoes_validade
        CHECK (
            validade IS NULL OR data_autorizacao IS NULL
            OR validade >= data_autorizacao
        ) NOT VALID;
    END IF;
END $$;

-- Migration 0129: Normaliza FKs de procedimentos ao catálogo de produção
-- ═════════════════════════════════════════════════════════════════════════════
-- Objetivo (decisão E5, diagnóstico P-10/§16.3): o ARQUIVO da 0030 foi editado
-- pós-apply para ON DELETE SET NULL, mas a PRODUÇÃO tem a FK simples (plain) —
-- o catálogo de produção é a fonte de verdade (E2/E2.2b). Esta migration
-- alinha o banco local (e qualquer re-deploy da cadeia) ao comportamento real
-- de produção, fechando o item de whitelist do diff_schema_local_prod.py.
-- Idempotente: guarda por definição — se a FK já está na forma de produção
-- (sem ON DELETE), nada acontece; sobre produção (E9) = no-op comprovado.
-- Rollback: aditivo (constraint swap); reversão = ignorar.

DO $$
BEGIN
    -- FK id_area: plain (sem ação) = forma de produção
    IF EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conrelid = 'public.procedimentos'::regclass
          AND conname = 'procedimentos_id_area_fkey'
          AND pg_get_constraintdef(oid) LIKE '%ON DELETE%'
    ) THEN
        ALTER TABLE public.procedimentos DROP CONSTRAINT procedimentos_id_area_fkey;
        ALTER TABLE public.procedimentos
        ADD CONSTRAINT procedimentos_id_area_fkey
        FOREIGN KEY (id_area) REFERENCES public.areas_atuacao(id_area);
    END IF;

    -- FK id_convenio: plain (sem ação) = forma de produção
    IF EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conrelid = 'public.procedimentos'::regclass
          AND conname = 'procedimentos_id_convenio_fkey'
          AND pg_get_constraintdef(oid) LIKE '%ON DELETE%'
    ) THEN
        ALTER TABLE public.procedimentos DROP CONSTRAINT procedimentos_id_convenio_fkey;
        ALTER TABLE public.procedimentos
        ADD CONSTRAINT procedimentos_id_convenio_fkey
        FOREIGN KEY (id_convenio) REFERENCES public.convenios(id_convenio);
    END IF;
END $$;

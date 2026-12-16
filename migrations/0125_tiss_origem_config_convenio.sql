-- Migration 0125: TISS — origem da solicitação + configuração TISS por convênio
-- ═════════════════════════════════════════════════════════════════════════════
-- Objetivo (diagnóstico F0 P-01/P-02, plano §0.2/§8):
--   1. `solicitacoes.origem` — rastreia PLATAFORMA × EXTERNA_PORTAL × IMPORTACAO.
--      Backfill no próprio migration (padrão 0058/0068 de correção de dados):
--      linhas criadas pelo sync do portal (sem job) = EXTERNA_PORTAL; demais =
--      PLATAFORMA (legado default do plano rev. 3).
--   2. `config_tiss_convenio` — versão TISS/TUSS + política de guia com
--      vigência por convênio (planos rev. 3/E5). Seed: IPASGO = 3.05.00
--      (validado hoje, docs/xml_tiss_ipasgo.md). Alvo ANS 4.03.00 entra como
--      NOVA VIGÊNCIA quando um convênio exigir — nunca sobrescrevendo.
-- Dependências: solicitacoes (0068), convenios (PK id_convenio).
-- Rollback: colunas/tabelas aditivas; reversão = ignorar (N2 proíbe drop).
-- Idempotente: IF NOT EXISTS / ON CONFLICT DO NOTHING / backfill com WHERE origem IS NULL.
-- Em produção (E9): cria os objetos e executa o backfill de origem (idempotente).

-- ── 1. solicitacoes.origem ──────────────────────────────────────────────────
ALTER TABLE public.solicitacoes ADD COLUMN IF NOT EXISTS origem TEXT;

UPDATE public.solicitacoes
SET origem = 'EXTERNA_PORTAL'
WHERE origem IS NULL
  AND job_id IS NULL;              -- criadas pelo sync (bulk_upsert), sem job da plataforma

UPDATE public.solicitacoes
SET origem = 'PLATAFORMA'
WHERE origem IS NULL;              -- legado default (inclui linhas com job da plataforma)

ALTER TABLE public.solicitacoes ALTER COLUMN origem SET DEFAULT 'PLATAFORMA';

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint
                   WHERE conrelid = 'public.solicitacoes'::regclass
                     AND conname = 'chk_solicitacoes_origem') THEN
        ALTER TABLE public.solicitacoes
        ADD CONSTRAINT chk_solicitacoes_origem
        CHECK (origem IN ('PLATAFORMA', 'EXTERNA_PORTAL', 'IMPORTACAO'));
    END IF;
END $$;
CREATE INDEX IF NOT EXISTS idx_solicitacoes_origem ON public.solicitacoes (origem);

-- ── 2. config_tiss_convenio ─────────────────────────────────────────────────
-- Uma linha por convênio×vigência. A vigência vigente = maior vigencia_inicio
-- <= hoje com vigencia_fim nulo ou >= hoje (resolver em ordem).
CREATE TABLE IF NOT EXISTS public.config_tiss_convenio (
    id SERIAL PRIMARY KEY,
    id_convenio INTEGER NOT NULL REFERENCES public.convenios(id_convenio) ON DELETE CASCADE,
    versao_tiss TEXT NOT NULL,                 -- ex.: '3.05.00' (IPASGO hoje) / '4.03.00' (ANS 2026)
    versao_tuss TEXT,
    politica_guia TEXT
        CHECK (politica_guia IN ('INDIVIDUAL', 'PACIENTE_DIA', 'SENHA_DIA', 'PROFISSIONAL_DIA')),
    opcoes JSONB,                              -- campos opcionais por perfil de versão (extensão flexível)
    vigencia_inicio DATE NOT NULL DEFAULT CURRENT_DATE,
    vigencia_fim DATE,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW(),
    CONSTRAINT uq_config_tiss_convenio_vigencia UNIQUE (id_convenio, vigencia_inicio),
    CONSTRAINT chk_config_tiss_vigencia CHECK (vigencia_fim IS NULL OR vigencia_fim >= vigencia_inicio)
);
CREATE INDEX IF NOT EXISTS idx_config_tiss_convenio_vigencia
    ON public.config_tiss_convenio (id_convenio, vigencia_inicio DESC);

-- Seed: IPASGO valida tissV3_05_00 hoje (E-18 do diagnóstico).
INSERT INTO public.config_tiss_convenio (id_convenio, versao_tiss, politica_guia, vigencia_inicio)
VALUES (6, '3.05.00', 'SENHA_DIA', CURRENT_DATE)
ON CONFLICT (id_convenio, vigencia_inicio) DO NOTHING;

-- Migration 0128: TISS — headers do pipeline canônico (§0.2 do plano) + execução derivada
-- ═════════════════════════════════════════════════════════════════════════════
-- Objetivo (diagnóstico F0 P-06/P-05): formalizar o pipeline
--   SOLICITACOES → ITENS → AUTORIZACOES (inclusive negada) → AUTORIZACAO_ITENS
--   → EXECUCOES → GUIA_ITENS → GUIAS → LOTES
-- como ENRIQUECIMENTO OPCIONAL sobre o modelo item-first vigente (99,5% dos
-- casos têm 1 procedimento — E-04). Headers com FKs nullable nas linhas
-- atuais: nenhum fluxo existente muda; o XML/diagnóstico passam a ter âncoras
-- formais. População: serviço idempotente da E6 (novas guias) + backfill
-- opcional dedicado (E6.2); esta migration é SÓ estrutura.
--
--   1. `solicitacao_pedidos`  — header do pedido (1 por guia operadora×convênio);
--      `solicitacoes.pedido_id` FK nullable.
--   2. `autorizacoes`         — header da autorização (inclusive NEGADA);
--      `autorizacoes.pedido_id` FK nullable (1:0..1 por pedido);
--      `base_guias.autorizacao_id` FK nullable (item de autorização);
--      `solicitacoes.autorizacao_id` FK nullable (item solicitado ↔ resultado).
--   3. `guias`                — documento TISS como entidade (senha/nº prestador/
--      nº operadora/principal); `base_guias.guia_documento_id` e
--      `faturamento_lotes.guia_documento_id` FKs nullable (item de apresentação
--      ↔ documento).
--   4. `execucoes_por_guia`   — VIEW derivada (P-05): `base_guias.sessoes_realizadas`
--      está congelado/zerado (E-07); a execução real vive nos agendamentos
--      vinculados — a view é a fonte de leitura única, sem coluna escrita à mão.
--
-- Restrição §0.3 (agendamento_itens futuro): nenhum FK aposta em 1:1
-- agendamento↔procedimento; `agendamentos` permanece intocado.
-- Dependências: users, convenios, solicitacoes (0068), base_guias (0001+),
-- faturamento_lotes (0046).
-- Rollback: aditivo; reversão = ignorar (N2).
-- Idempotente: IF NOT EXISTS + DO $$ por nome de constraint.
-- Em produção (E9): cria estruturas vazias (FKs nullable validam trivialmente).

-- ── 1. Header de pedido de solicitação ─────────────────────────────────────
CREATE TABLE IF NOT EXISTS public.solicitacao_pedidos (
    id SERIAL PRIMARY KEY,
    user_id INTEGER REFERENCES public.users(id) ON DELETE SET NULL,
    id_convenio INTEGER REFERENCES public.convenios(id_convenio) ON DELETE SET NULL,
    guia_operadora TEXT,
    guia_prestador TEXT,
    senha TEXT,
    data_pedido DATE,
    data_resposta DATE,
    status TEXT,                                -- cabeçalho (resumo); item continua em solicitacoes
    origem TEXT NOT NULL DEFAULT 'PLATAFORMA'
        CHECK (origem IN ('PLATAFORMA', 'EXTERNA_PORTAL', 'IMPORTACAO')),
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW()
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_solicitacao_pedido_guia
    ON public.solicitacao_pedidos (id_convenio, guia_operadora)
    WHERE guia_operadora IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_solicitacao_pedidos_senha
    ON public.solicitacao_pedidos (senha) WHERE senha IS NOT NULL;

ALTER TABLE public.solicitacoes ADD COLUMN IF NOT EXISTS pedido_id INTEGER;

-- ── 2. Header de autorização (criada inclusive quando NEGADA) ──────────────
CREATE TABLE IF NOT EXISTS public.autorizacoes (
    id SERIAL PRIMARY KEY,
    pedido_id INTEGER REFERENCES public.solicitacao_pedidos(id) ON DELETE SET NULL,
    user_id INTEGER REFERENCES public.users(id) ON DELETE SET NULL,
    id_convenio INTEGER REFERENCES public.convenios(id_convenio) ON DELETE SET NULL,
    senha TEXT,
    guia_operadora TEXT,
    guia_prestador TEXT,
    data_autorizacao DATE,
    data_negacao DATE,
    validade DATE,
    status TEXT NOT NULL
        CHECK (status IN ('AUTORIZADA', 'PARCIAL', 'NEGADA', 'CANCELADA')),
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW()
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_autorizacoes_guia
    ON public.autorizacoes (id_convenio, guia_operadora)
    WHERE guia_operadora IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS uq_autorizacoes_pedido
    ON public.autorizacoes (pedido_id) WHERE pedido_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_autorizacoes_senha
    ON public.autorizacoes (senha) WHERE senha IS NOT NULL;

ALTER TABLE public.base_guias ADD COLUMN IF NOT EXISTS autorizacao_id INTEGER;
ALTER TABLE public.solicitacoes ADD COLUMN IF NOT EXISTS autorizacao_id INTEGER;

-- ── 3. Header do documento TISS (GUIAS) ───────────────────────────────────
CREATE TABLE IF NOT EXISTS public.guias (
    id SERIAL PRIMARY KEY,
    user_id INTEGER REFERENCES public.users(id) ON DELETE SET NULL,
    id_convenio INTEGER REFERENCES public.convenios(id_convenio) ON DELETE SET NULL,
    senha TEXT,
    guia_operadora TEXT,
    guia_prestador TEXT,
    guia_principal TEXT,                         -- nº da guia principal quando referenciada
    data_emissao DATE,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW()
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_guias_documento
    ON public.guias (id_convenio, senha) WHERE senha IS NOT NULL;

ALTER TABLE public.base_guias ADD COLUMN IF NOT EXISTS guia_documento_id INTEGER;
ALTER TABLE public.faturamento_lotes ADD COLUMN IF NOT EXISTS guia_documento_id INTEGER;

-- ── 4. FKs nullable das linhas para os headers (uma vez, por nome) ─────────
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint
                   WHERE conrelid = 'public.solicitacoes'::regclass
                     AND conname = 'fk_solicitacoes_pedido') THEN
        ALTER TABLE public.solicitacoes
        ADD CONSTRAINT fk_solicitacoes_pedido
        FOREIGN KEY (pedido_id) REFERENCES public.solicitacao_pedidos(id)
        ON DELETE SET NULL;
    END IF;

    IF NOT EXISTS (SELECT 1 FROM pg_constraint
                   WHERE conrelid = 'public.solicitacoes'::regclass
                     AND conname = 'fk_solicitacoes_autorizacao') THEN
        ALTER TABLE public.solicitacoes
        ADD CONSTRAINT fk_solicitacoes_autorizacao
        FOREIGN KEY (autorizacao_id) REFERENCES public.autorizacoes(id)
        ON DELETE SET NULL;
    END IF;

    IF NOT EXISTS (SELECT 1 FROM pg_constraint
                   WHERE conrelid = 'public.base_guias'::regclass
                     AND conname = 'fk_base_guias_autorizacao') THEN
        ALTER TABLE public.base_guias
        ADD CONSTRAINT fk_base_guias_autorizacao
        FOREIGN KEY (autorizacao_id) REFERENCES public.autorizacoes(id)
        ON DELETE SET NULL;
    END IF;

    IF NOT EXISTS (SELECT 1 FROM pg_constraint
                   WHERE conrelid = 'public.base_guias'::regclass
                     AND conname = 'fk_base_guias_guia_documento') THEN
        ALTER TABLE public.base_guias
        ADD CONSTRAINT fk_base_guias_guia_documento
        FOREIGN KEY (guia_documento_id) REFERENCES public.guias(id)
        ON DELETE SET NULL;
    END IF;

    IF NOT EXISTS (SELECT 1 FROM pg_constraint
                   WHERE conrelid = 'public.faturamento_lotes'::regclass
                     AND conname = 'fk_faturamento_lotes_guia_documento') THEN
        ALTER TABLE public.faturamento_lotes
        ADD CONSTRAINT fk_faturamento_lotes_guia_documento
        FOREIGN KEY (guia_documento_id) REFERENCES public.guias(id)
        ON DELETE SET NULL;
    END IF;
END $$;

-- ── 5. Execução derivada (fonte de leitura única — P-05) ───────────────────
-- sessoes_realizadas permanece CONGELADO (decisão E5: não reativar escrita
-- manual); a execução real conta os agendamentos vinculados válidos e compara
-- com o que foi apresentado ao faturamento.
CREATE OR REPLACE VIEW public.execucoes_por_guia AS
SELECT
    bg.id AS base_guia_id,
    bg.user_id,
    bg.id_convenio,
    bg.guia,
    bg.senha,
    COALESCE(bg.sessoes_autorizadas, 0) AS sessoes_autorizadas,
    (SELECT count(*) FROM public.agendamentos a
      WHERE a.numero_guia = bg.guia
        AND COALESCE(a."Status", '') NOT IN ('Falta', 'Excluído', 'Cancelado')
    ) AS sessoes_agendadas_validas,
    (SELECT count(*) FROM public.agendamentos a
      WHERE a.numero_guia = bg.guia
    ) AS sessoes_agendadas_total,
    (SELECT count(*) FROM public.faturamento_lotes fl
      WHERE fl.agendamento_id IS NOT NULL
        AND EXISTS (SELECT 1 FROM public.agendamentos a
                    WHERE a.id_agendamento = fl.agendamento_id
                      AND a.numero_guia = bg.guia)
    ) AS sessoes_apresentadas,
    bg.sessoes_realizadas AS sessoes_realizadas_historico_congelado,
    COALESCE(bg.saldo, 0) AS saldo
FROM public.base_guias bg;

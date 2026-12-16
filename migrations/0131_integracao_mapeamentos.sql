-- ============================================================
-- Migration 0131: De-para genérico de integrações (integracao_mapeamentos)
-- Plano: backend/docs/plano_estrategia_mapeamento_integracoes.md (D2/D5, DEV-01, §4.1/§4.3)
-- Depende de: 0103 (catálogo canônico de operações), 0078 (unidades), 0102 (espaços de ID)
--
-- Cria a tabela genérica de bindings (tenant, integrador, entidade, id_externo) ->
-- id_canonico, com fila de revisão (pendente/conflito) e snapshot do portal.
-- Seeds de paridade: KNOWN_IDS de convenios (guias_sync_service.py:2488-2495) para os
-- tenants CLMF (unidades {1,3,5}) e unidades CLMF existentes — o comportamento atual
-- passa a viver em dados, não em código.
-- Seed de OP: importar_catalogo (op_catalogo_importar) para o integrador 101 (worker + espelho public).
--
-- Idempotente: IF NOT EXISTS / ON CONFLICT DO NOTHING / NOT EXISTS guards.
-- Rollback: DROP TABLE public.integracao_mapeamentos; DELETE das OPs seed; DROP EXTENSION pg_trgm (opcional).
-- Política D11: aplicar NO LOCAL primeiro; produção só com autorização expressa do PO.
-- ============================================================

CREATE TABLE IF NOT EXISTS public.integracao_mapeamentos (
    id              BIGSERIAL PRIMARY KEY,
    user_id         INTEGER NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
    id_integrador   INTEGER NOT NULL REFERENCES public.integradores(id_integrador) ON DELETE CASCADE,
    entidade        TEXT NOT NULL CHECK (entidade IN
                      ('convenio','procedimento','area','unidade','profissional','paciente')),
    id_externo      TEXT NOT NULL,
    nome_externo    TEXT,
    payload_externo JSONB,
    id_canonico     BIGINT,
    metodo          TEXT CHECK (metodo IN ('auto','exato','manual')),
    status          TEXT NOT NULL DEFAULT 'pendente'
                      CHECK (status IN ('pendente','ativo','inativo','conflito')),
    observacao      TEXT,
    vinculado_em    TIMESTAMPTZ,
    criado_em       TIMESTAMPTZ NOT NULL DEFAULT now(),
    atualizado_em   TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_integracao_mapeamento UNIQUE (user_id, id_integrador, entidade, id_externo)
);

-- Reparo idempotente: em produção a tabela já existia (criada antes por create_all
-- do SQLAlchemy, sem a constraint). Garante a UNIQUE exigida pelos ON CONFLICT abaixo.
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'uq_integracao_mapeamento'
          AND conrelid = 'public.integracao_mapeamentos'::regclass
    ) THEN
        ALTER TABLE public.integracao_mapeamentos
            ADD CONSTRAINT uq_integracao_mapeamento
            UNIQUE (user_id, id_integrador, entidade, id_externo);
    END IF;
END $$;

CREATE INDEX IF NOT EXISTS ix_mapeamento_pendentes
    ON public.integracao_mapeamentos (user_id, id_integrador, entidade)
    WHERE status IN ('pendente','conflito');

CREATE INDEX IF NOT EXISTS ix_mapeamento_canonico
    ON public.integracao_mapeamentos (entidade, id_canonico)
    WHERE id_canonico IS NOT NULL;

CREATE EXTENSION IF NOT EXISTS pg_trgm;

CREATE INDEX IF NOT EXISTS ix_mapeamento_nome_externo_trgm
    ON public.integracao_mapeamentos USING gin (nome_externo gin_trgm_ops);

-- ── Seeds de paridade (§4.3): KNOWN_IDS {3,6,8,9,21,31} para tenants CLMF ──
INSERT INTO public.integracao_mapeamentos
    (user_id, id_integrador, entidade, id_externo, nome_externo, id_canonico, metodo, status, observacao)
SELECT DISTINCT u.user_id, 101, 'convenio', CAST(c.id_convenio AS TEXT), c.nome, c.id_convenio,
       'exato', 'ativo', 'seed KNOWN_IDS (paridade guias_sync_service)'
FROM public.unidades u
JOIN public.convenios c ON c.id_convenio IN (3, 6, 8, 9, 21, 31)
WHERE u.id_unidade IN (1, 3, 5)
ON CONFLICT (user_id, id_integrador, entidade, id_externo) DO NOTHING;

-- ── Seeds de paridade: unidades CLMF já cadastradas ──
INSERT INTO public.integracao_mapeamentos
    (user_id, id_integrador, entidade, id_externo, nome_externo, id_canonico, metodo, status, observacao)
SELECT u.user_id, 101, 'unidade', CAST(u.id_unidade AS TEXT), u.nome, u.id,
       'exato', 'ativo', 'seed unidades CLMF'
FROM public.unidades u
WHERE u.id_unidade IN (1, 3, 5)
ON CONFLICT (user_id, id_integrador, entidade, id_externo) DO NOTHING;

-- ── OP canônica importar_catalogo (catálogo worker + espelho public) ──
INSERT INTO worker.integrador_operacoes
    (id_integrador, rotina, operacao_canonica, descricao, tipo_processamento, ativo, modo_execucao)
SELECT 101, 'op_catalogo_importar', 'importar_catalogo',
       'Importa catálogo do portal (unidades/areas/convenios/procedimentos/profissionais) para a fila de mapeamento',
       'local', TRUE, 'manual'
WHERE NOT EXISTS (
    SELECT 1 FROM worker.integrador_operacoes
    WHERE id_integrador = 101 AND rotina = 'op_catalogo_importar'
);

INSERT INTO public.integrador_operacoes
    (id_integrador, id_convenio, rotina, operacao_canonica, descricao, tipo_processamento, ativo, ordem)
SELECT 101, i.id_convenio, 'op_catalogo_importar', 'importar_catalogo',
       'Espelho público do OP de importação de catálogo (de-para)', 'local', TRUE, 7
FROM public.integradores i
WHERE i.id_integrador = 101
  AND NOT EXISTS (
    SELECT 1 FROM public.integrador_operacoes
    WHERE id_integrador = 101 AND rotina = 'op_catalogo_importar'
);

COMMENT ON TABLE public.integracao_mapeamentos IS
    'De-para genérico tenant×integrador×entidade: id_externo (portal) -> id_canonico (HUB). Plano docs/plano_estrategia_mapeamento_integracoes.md D2/D5.';

-- Migration 0100b: [RECONSTRUÇÃO 2026-12-12] Âncora relatorios_clinicos (pré-0101)
-- ═════════════════════════════════════════════════════════════════════════════
-- Fechamento de lacuna da cadeia (mesmo espírito da 0043/0073b/0077b/0084b):
-- a 0101 adiciona is_active + índice em public.relatorios_clinicos, mas
-- NENHUMA migration cria a tabela — em produção ela nasceu do
-- Base.metadata.create_all do ORM (models.py: class RelatorioClinico) e de
-- ALTERs manuais (nome_profissional veio depois: em prod é a coluna ordinal
-- 14, após updated_at). Sem a âncora, a cadeia 0001→0123 interrompe na 0101
-- (execução local 2026-12-12: "relation public.relatorios_clinicos does not
-- exist").
--
-- Forma = produção ANTES da 0101 (read-only 2026-12-12), 14 colunas:
-- id..updated_at (13, create_all) + nome_profissional (14, ALTER manual).
-- A 0101 então acrescenta is_active como ordinal 15 — exatamente como em
-- produção. Defaults de created_at/updated_at = timezone('utc', now()),
-- como observado no catálogo de produção. Índices em produção: apenas PK +
-- unique uq_relatorio_clinico_pac_rel_tipo (o idx_..._active vem na 0101) —
-- os index=True do ORM NÃO existem no catálogo de produção e não são
-- reproduzidos.
--
-- Posicionamento: "0100b" ordena entre 0100_vincula_guia_multiprestador.sql e
-- 0101_create_relatorios_medicos.sql — imediatamente antes da primeira
-- necessidade. Sem slot numérico livre; migrations aplicadas não são editadas (N3).
--
-- IDEMPOTÊNCIA/ROLLBACK: IF NOT EXISTS + DO $$ com guard por nome de
-- constraint. Aplicada sobre produção (E9) = no-op. Rollback local: recriar o banco.

CREATE TABLE IF NOT EXISTS public.relatorios_clinicos (
    id SERIAL PRIMARY KEY,
    user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
    id_paciente TEXT,
    nome_paciente TEXT,
    tipo_relatorio TEXT NOT NULL,
    id_relatorio TEXT,
    url_arquivo TEXT,
    carga TEXT,
    tipo_carga_horaria TEXT,
    id_area INTEGER,
    data DATE,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT timezone('utc'::text, now()),
    updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT timezone('utc'::text, now()),
    nome_profissional TEXT
);

-- Unique por paciente/relatório/tipo (mesmo nome de constraint observado em produção)
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint WHERE conname = 'uq_relatorio_clinico_pac_rel_tipo'
    ) THEN
        ALTER TABLE public.relatorios_clinicos
        ADD CONSTRAINT uq_relatorio_clinico_pac_rel_tipo
        UNIQUE (id_paciente, id_relatorio, tipo_relatorio);
    END IF;
END $$;

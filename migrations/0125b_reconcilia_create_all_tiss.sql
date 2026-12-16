-- Migration 0125b: Reconcilia defaults e CHECKs quando Base.metadata.create_all
-- pre-criou as tabelas TISS antes da aplicação formal de 0125–0128 (Gate E9).
-- ═════════════════════════════════════════════════════════════════════════════
-- Contexto: se a aplicação (main.py -> Base.metadata.create_all) inicializar
-- antes das migrations 0125–0128, o SQLAlchemy cria as tabelas sem os
-- server_defaults/CHECKs declarados apenas no DDL SQL, fazendo `CREATE TABLE IF
-- NOT EXISTS` pular o bloco e o seed da 0126 falhar em `tabela38_glosas.ativo`.
--
-- Idempotência total (N3): cada bloco verifica `information_schema.tables` e
-- `pg_constraint`, portanto:
--   * Em banco virgem (0001→0130): tabelas de 0126/0128 ainda não existem aqui
--     → blocos ignorados; 0126/0128 as criam completas logo em seguida.
--   * Em produção / banco onde create_all rodou antes: restaura defaults e
--     CHECKs idênticos aos das migrations 0125, 0126 e 0128.
-- Rollback: aditivo (defaults e CHECKs canônicos); reversão = ignorar (N2).

DO $$
BEGIN
    -- 1. config_tiss_convenio (0125)
    IF EXISTS (SELECT 1 FROM information_schema.tables
               WHERE table_schema = 'public' AND table_name = 'config_tiss_convenio') THEN
        ALTER TABLE public.config_tiss_convenio
            ALTER COLUMN vigencia_inicio SET DEFAULT CURRENT_DATE;

        IF NOT EXISTS (SELECT 1 FROM pg_constraint
                       WHERE conrelid = 'public.config_tiss_convenio'::regclass
                         AND conname = 'config_tiss_convenio_politica_guia_check') THEN
            ALTER TABLE public.config_tiss_convenio
            ADD CONSTRAINT config_tiss_convenio_politica_guia_check
            CHECK (politica_guia IN ('INDIVIDUAL', 'PACIENTE_DIA', 'SENHA_DIA', 'PROFISSIONAL_DIA'));
        END IF;

        IF NOT EXISTS (SELECT 1 FROM pg_constraint
                       WHERE conrelid = 'public.config_tiss_convenio'::regclass
                         AND conname = 'chk_config_tiss_vigencia') THEN
            ALTER TABLE public.config_tiss_convenio
            ADD CONSTRAINT chk_config_tiss_vigencia
            CHECK (vigencia_fim IS NULL OR vigencia_fim >= vigencia_inicio);
        END IF;
    END IF;

    -- 2. tabela38_glosas & cbo_ocupacoes (0126)
    IF EXISTS (SELECT 1 FROM information_schema.tables
               WHERE table_schema = 'public' AND table_name = 'tabela38_glosas') THEN
        ALTER TABLE public.tabela38_glosas
            ALTER COLUMN ativo SET DEFAULT TRUE;
    END IF;

    IF EXISTS (SELECT 1 FROM information_schema.tables
               WHERE table_schema = 'public' AND table_name = 'cbo_ocupacoes') THEN
        ALTER TABLE public.cbo_ocupacoes
            ALTER COLUMN ativo SET DEFAULT TRUE;
    END IF;

    -- 3. solicitacao_pedidos & autorizacoes (0128)
    IF EXISTS (SELECT 1 FROM information_schema.tables
               WHERE table_schema = 'public' AND table_name = 'solicitacao_pedidos') THEN
        ALTER TABLE public.solicitacao_pedidos
            ALTER COLUMN origem SET DEFAULT 'PLATAFORMA';

        IF NOT EXISTS (SELECT 1 FROM pg_constraint
                       WHERE conrelid = 'public.solicitacao_pedidos'::regclass
                         AND conname = 'solicitacao_pedidos_origem_check') THEN
            ALTER TABLE public.solicitacao_pedidos
            ADD CONSTRAINT solicitacao_pedidos_origem_check
            CHECK (origem IN ('PLATAFORMA', 'EXTERNA_PORTAL', 'IMPORTACAO'));
        END IF;
    END IF;

    IF EXISTS (SELECT 1 FROM information_schema.tables
               WHERE table_schema = 'public' AND table_name = 'autorizacoes') THEN
        IF NOT EXISTS (SELECT 1 FROM pg_constraint
                       WHERE conrelid = 'public.autorizacoes'::regclass
                         AND conname = 'autorizacoes_status_check') THEN
            ALTER TABLE public.autorizacoes
            ADD CONSTRAINT autorizacoes_status_check
            CHECK (status IN ('AUTORIZADA', 'PARCIAL', 'NEGADA', 'CANCELADA'));
        END IF;
    END IF;
END $$;

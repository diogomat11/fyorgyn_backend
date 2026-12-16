-- Migration 0124: Reconciliação de drift local × produção (plano TISS E2.2/E2.5.3)
-- ═════════════════════════════════════════════════════════════════════════════
-- ORIGEM: diff semântico de catálogo (backend/scripts/local_db/diff_schema_local_
-- prod.py, produção consultada somente-leitura em 2026-12-12) entre o banco local
-- reconstruído (0001→0123 + âncoras 0043/0073b/0077b/0084b/0100b) e a produção
-- (ourddwzetcbdjnbvamgj). Todo objeto presente em produção e ausente no local
-- (ou divergente) está reconciliado aqui para que o banco local espelhe a
-- produção antes do import de dados (E3) e do diagnóstico F0/E4.
--
-- PRINCÍPIO DE CONSTRUÇÃO — cada statement é NO-OP sobre produção:
--   * ADD COLUMN IF NOT EXISTS / CREATE INDEX IF NOT EXISTS / DROP ... IF EXISTS
--     (objeto já existe em prod → nada acontece);
--   * constraints e triggers em DO $$ com guarda por nome (existem em prod → skip);
--   * ALTER COLUMN DROP/SET DEFAULT com o mesmo valor que prod já tem/não tem;
--   * ALTER COLUMN DROP NOT NULL apenas em colunas já nullable em prod;
--   * ALTER COLUMN TYPE para o tipo que prod já tem (mesmo tipo = sem rewrite);
--   * CREATE OR REPLACE FUNCTION com o corpo exato do catálogo de produção.
-- Validado em cópia do schema de prod (E2.2b, docs/padronizacao_TISS/):
-- pg_dump antes/depois byte-idêntico.
--
-- DIVERGÊNCIAS ACEITAS (NÃO reconciliadas aqui, documentadas em
-- baseline_schema_local.md; N2 proíbe DROP COLUMN):
--   1. justificativas_glosa.created_at/updated_at (só local; nullable; inócuas);
--   2. procedimentos FKs id_area/id_convenio com ON DELETE SET NULL no arquivo
--      vs plain FK em prod (arquivo editado pós-apply; flag para a equipe E5);
--   3. worker.integradores: coluna id legada + convenios_id_seq + PK em coluna
--      distinta (coberto pela UNIQUE(id_integrador) presente nos dois lados).
--
-- IDEMPOTÊNCIA/ROLLBACK: integralmente re-executável. Em produção (E9) = no-op
-- comprovado. Rollback local: recriar o banco (docker compose down -v).

-- ── S1. Colunas presentes em prod e ausentes no local (ALTERs manuais) ───────
ALTER TABLE public.carteirinhas ADD COLUMN IF NOT EXISTS cid TEXT;
ALTER TABLE public.faturamento_lotes ADD COLUMN IF NOT EXISTS cod_procedimento_fat TEXT;
ALTER TABLE public.lotes_agendamento ADD COLUMN IF NOT EXISTS id_lote_convenio INTEGER;
ALTER TABLE public.protocolo_lotes ADD COLUMN IF NOT EXISTS convenio TEXT;
ALTER TABLE public.protocolo_lotes ALTER COLUMN convenio SET DEFAULT 'unimed_goiania'::text;
ALTER TABLE public.relatorios_medicos_extracao ADD COLUMN IF NOT EXISTS carga_nutricao INTEGER;
ALTER TABLE public.relatorios_medicos_extracao ADD COLUMN IF NOT EXISTS data_relatorio DATE;
ALTER TABLE public.user_convenios ADD COLUMN IF NOT EXISTS worker_id_convenio INTEGER;

-- ── S2. worker.worker_api_keys (em prod criadas por ALTER no boot do main.py;
--        aqui viram migration para o baseline local ser completo sem boot) ───
ALTER TABLE worker.worker_api_keys ADD COLUMN IF NOT EXISTS servers JSONB;
ALTER TABLE worker.worker_api_keys ADD COLUMN IF NOT EXISTS priority_rules JSONB;
ALTER TABLE worker.worker_api_keys ADD COLUMN IF NOT EXISTS tipo_operacao TEXT;
ALTER TABLE worker.worker_api_keys ALTER COLUMN tipo_operacao SET DEFAULT 'convenio'::text;

-- ── S3. FK presente em prod e ausente no local ──────────────────────────────
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'lotes_agendamento_id_lote_convenio_fkey')
       AND EXISTS (SELECT 1 FROM information_schema.columns
                   WHERE table_schema = 'public' AND table_name = 'lotes_agendamento'
                     AND column_name = 'id_lote_convenio')
    THEN
        ALTER TABLE public.lotes_agendamento
        ADD CONSTRAINT lotes_agendamento_id_lote_convenio_fkey
        FOREIGN KEY (id_lote_convenio) REFERENCES public.lotes_convenio(id_lote)
        ON DELETE SET NULL;
    END IF;
END $$;

-- ── S4. Constraints com nome auto-gerado no local (0097) e nome explícito
--        uq_* em prod → renomear (renomeia também o índice da constraint) ────
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'corpo_clinico_areas_corpo_clinico_id_id_area_key')
       AND NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'uq_corpo_clinico_area') THEN
        ALTER TABLE public.corpo_clinico_areas
        RENAME CONSTRAINT corpo_clinico_areas_corpo_clinico_id_id_area_key TO uq_corpo_clinico_area;
    END IF;
    IF EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'corpo_clinico_convenios_corpo_clinico_id_id_convenio_key')
       AND NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'uq_corpo_clinico_convenio') THEN
        ALTER TABLE public.corpo_clinico_convenios
        RENAME CONSTRAINT corpo_clinico_convenios_corpo_clinico_id_id_convenio_key TO uq_corpo_clinico_convenio;
    END IF;
    IF EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'corpo_clinico_procedimentos_corpo_clinico_id_id_procediment_key')
       AND NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'uq_corpo_clinico_procedimento') THEN
        ALTER TABLE public.corpo_clinico_procedimentos
        RENAME CONSTRAINT corpo_clinico_procedimentos_corpo_clinico_id_id_procediment_key TO uq_corpo_clinico_procedimento;
    END IF;
    IF EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'corpo_clinico_users_corpo_clinico_id_user_id_key')
       AND NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'uq_corpo_clinico_user') THEN
        ALTER TABLE public.corpo_clinico_users
        RENAME CONSTRAINT corpo_clinico_users_corpo_clinico_id_user_id_key TO uq_corpo_clinico_user;
    END IF;
END $$;

-- ── S5. faturamento_lotes."detalheId": em prod a unicidade é o ÍNDICE
--        ix_faturamento_lotes_detalheId (artefato create_all; a 0046 nunca
--        criou a tabela lá); no local é CONSTRAINT. Equivalência preservada:
--        remove a constraint local e cria o índice único com o nome de prod.
--        Em prod: ambos os statements são no-op (constraint inexistente,
--        índice existente). ─────────────────────────────────────────────────
ALTER TABLE public.faturamento_lotes DROP CONSTRAINT IF EXISTS "faturamento_lotes_detalheId_key";
CREATE UNIQUE INDEX IF NOT EXISTS "ix_faturamento_lotes_detalheId"
    ON public.faturamento_lotes ("detalheId");

-- ── S6. Índices existentes no local e ausentes em prod (0010/0011 criaram
--        contra tabelas que em prod ainda não existiam) → remover para espelhar.
--        Em prod: DROP INDEX IF EXISTS é no-op. ──────────────────────────────
DROP INDEX IF EXISTS public.idx_agendamentos_guia_user;
DROP INDEX IF EXISTS public.idx_agendamentos_user_conv_data;
DROP INDEX IF EXISTS public.idx_agendamentos_user_data_hora;
DROP INDEX IF EXISTS public.idx_agendamentos_user_status;
DROP INDEX IF EXISTS public.idx_base_guias_guia_user;
DROP INDEX IF EXISTS public.idx_patient_pei_user_validade;

-- ── S7. Índices presentes em prod (artefatos create_all do ORM) e ausentes
--        no local → criar com as definições exatas do catálogo de prod ──────
CREATE INDEX IF NOT EXISTS ix_agendamentos_id_agendamento ON public.agendamentos (id_agendamento);
CREATE INDEX IF NOT EXISTS ix_areas_atuacao_id_area ON public.areas_atuacao (id_area);
CREATE INDEX IF NOT EXISTS ix_carteirinha_codigo_benef_auditoria_id ON public.carteirinha_codigo_benef_auditoria (id);
CREATE INDEX IF NOT EXISTS ix_carteirinha_codigo_benef_auditoria_carteirinha_id ON public.carteirinha_codigo_benef_auditoria (carteirinha_id);
CREATE INDEX IF NOT EXISTS ix_carteirinha_codigo_benef_auditoria_user_id ON public.carteirinha_codigo_benef_auditoria (user_id);
CREATE INDEX IF NOT EXISTS ix_conselhos_id_conselho ON public.conselhos (id_conselho);
CREATE INDEX IF NOT EXISTS ix_corpo_clinico_id_profissional ON public.corpo_clinico (id_profissional);
CREATE INDEX IF NOT EXISTS ix_cron_configs_id ON public.cron_configs (id);
CREATE INDEX IF NOT EXISTS "ix_faturamento_lotes_loteId" ON public.faturamento_lotes (id_lote);
CREATE INDEX IF NOT EXISTS ix_justificativas_glosa_id ON public.justificativas_glosa (id);
CREATE INDEX IF NOT EXISTS ix_logs_id ON public.logs (id);
CREATE INDEX IF NOT EXISTS ix_motivos_faltas_id ON public.motivos_faltas (id);
CREATE INDEX IF NOT EXISTS ix_recurso_glosa_itens_id ON public.recurso_glosa_itens (id);
CREATE INDEX IF NOT EXISTS ix_recurso_glosa_itens_carteirinha_id ON public.recurso_glosa_itens (carteirinha_id);
CREATE INDEX IF NOT EXISTS ix_recurso_glosa_itens_codigo_segurado ON public.recurso_glosa_itens (codigo_segurado);
CREATE INDEX IF NOT EXISTS ix_recurso_glosa_itens_guia ON public.recurso_glosa_itens (guia);
CREATE INDEX IF NOT EXISTS ix_recurso_glosa_itens_id_lote ON public.recurso_glosa_itens (id_lote);
CREATE INDEX IF NOT EXISTS ix_recurso_glosa_itens_status ON public.recurso_glosa_itens (status);
CREATE INDEX IF NOT EXISTS ix_recurso_glosa_itens_user_id ON public.recurso_glosa_itens (user_id);
CREATE INDEX IF NOT EXISTS ix_server_configs_id ON public.server_configs (id);
CREATE INDEX IF NOT EXISTS ix_corpo_clinico_areas_id ON public.corpo_clinico_areas (id);
CREATE INDEX IF NOT EXISTS ix_corpo_clinico_areas_corpo_clinico_id ON public.corpo_clinico_areas (corpo_clinico_id);
CREATE INDEX IF NOT EXISTS ix_corpo_clinico_convenios_id ON public.corpo_clinico_convenios (id);
CREATE INDEX IF NOT EXISTS ix_corpo_clinico_convenios_corpo_clinico_id ON public.corpo_clinico_convenios (corpo_clinico_id);
CREATE INDEX IF NOT EXISTS ix_corpo_clinico_procedimentos_id ON public.corpo_clinico_procedimentos (id);
CREATE INDEX IF NOT EXISTS ix_corpo_clinico_procedimentos_corpo_clinico_id ON public.corpo_clinico_procedimentos (corpo_clinico_id);
CREATE INDEX IF NOT EXISTS ix_corpo_clinico_users_id ON public.corpo_clinico_users (id);
CREATE INDEX IF NOT EXISTS ix_corpo_clinico_users_corpo_clinico_id ON public.corpo_clinico_users (corpo_clinico_id);
CREATE UNIQUE INDEX IF NOT EXISTS uq_corpo_clinico_crm_uf
    ON public.corpo_clinico (conselho, registro, "UF")
    WHERE (tipo_profissional = 'medico'::text);

-- ── S8. Funções cujo arquivo foi editado após o apply (corpo divergente do
--        catálogo) → corpo de PRODUÇÃO prevalece (fonte do comportamento real;
--        extraído read-only do catálogo em 2026-12-12) ──────────────────────

-- >>> FUNCOES_PROD (gerado byte-exato do catálogo de produção; não editar à mão) <<<

CREATE OR REPLACE FUNCTION public.func_agendamento_acorda_guia()
 RETURNS trigger
 LANGUAGE plpgsql
AS $function$
        BEGIN
            IF NEW.numero_guia IS NULL AND NEW."Status" NOT IN ('Falta', 'Cancelado') THEN
                UPDATE base_guias 
                SET updated_at = NOW() 
                WHERE carteirinha_id = NEW.id_carteirinha 
                AND id_convenio = NEW.id_convenio
                AND codigo_terapia = NEW.cod_procedimento_aut
                AND data_autorizacao <= NEW.data
                AND validade >= NEW.data
                AND saldo > 0
                AND status_guia NOT IN ('Cancelada', 'Negada');
            END IF;
            RETURN NEW;
        END;
        $function$;
CREATE OR REPLACE FUNCTION public.func_vincula_carteirinha_a_guias_orfas_ipasgo()
 RETURNS trigger
 LANGUAGE plpgsql
AS $function$
BEGIN
    IF NEW.id_convenio = 6 AND NEW.codigo_beneficiario IS NOT NULL THEN
        UPDATE base_guias 
        SET carteirinha_id = NEW.id 
        WHERE id_convenio = 6 
        AND codigo_beneficiario = NEW.codigo_beneficiario 
        AND carteirinha_id IS NULL
        AND (user_id = NEW.user_id OR NEW.user_id IS NULL OR user_id IS NULL);
    END IF;
    RETURN NEW;
END;
$function$;
CREATE OR REPLACE FUNCTION public.func_vincula_guia_a_carteirinha_ipasgo()
 RETURNS trigger
 LANGUAGE plpgsql
AS $function$
DECLARE
    v_carteirinha_id INTEGER;
BEGIN
    IF NEW.id_convenio = 6 AND NEW.codigo_beneficiario IS NOT NULL THEN
        SELECT id INTO v_carteirinha_id 
        FROM carteirinhas 
        WHERE id_convenio = 6 
        AND codigo_beneficiario = NEW.codigo_beneficiario 
        AND (user_id = NEW.user_id OR NEW.user_id IS NULL OR user_id IS NULL)
        LIMIT 1;

        IF v_carteirinha_id IS NOT NULL THEN
            NEW.carteirinha_id := v_carteirinha_id;
        END IF;
    END IF;
    RETURN NEW;
END;
$function$;
-- >>> FIM_FUNCOES_PROD <<<

-- ── S9. Trigger presente em prod e ausente no local ─────────────────────────
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_trigger
        WHERE tgname = 'trg_agendamento_acorda_guia'
          AND tgrelid = 'public.agendamentos'::regclass
    ) THEN
        CREATE TRIGGER trg_agendamento_acorda_guia
        AFTER INSERT OR UPDATE ON public.agendamentos
        FOR EACH ROW EXECUTE FUNCTION public.func_agendamento_acorda_guia();
    END IF;
END $$;

-- ── S10. Defaults divergentes (arquivos editados pós-apply; prod não tem os
--         defaults — DROP DEFAULT é no-op em prod; corpo_clinico.area é o
--         caso inverso: prod TEM default '' e local não — SET do mesmo valor) ─
ALTER TABLE public.agendamentos ALTER COLUMN "Status" DROP DEFAULT;
ALTER TABLE public.areas_atuacao ALTER COLUMN status DROP DEFAULT;
ALTER TABLE public.carteirinha_codigo_benef_auditoria ALTER COLUMN aplicado DROP DEFAULT;
ALTER TABLE public.corpo_clinico ALTER COLUMN status DROP DEFAULT;
ALTER TABLE public.corpo_clinico ALTER COLUMN area SET DEFAULT ''::text;
ALTER TABLE public.cron_configs ALTER COLUMN enabled DROP DEFAULT;
ALTER TABLE public.cron_configs ALTER COLUMN fuso DROP DEFAULT;
ALTER TABLE public.cron_configs ALTER COLUMN horario DROP DEFAULT;
ALTER TABLE public.cron_configs ALTER COLUMN rotina DROP DEFAULT;
ALTER TABLE public.faturamento_lotes ALTER COLUMN "StatusConciliacao" DROP DEFAULT;
ALTER TABLE public.justificativas_glosa ALTER COLUMN status DROP DEFAULT;
ALTER TABLE public.motivos_faltas ALTER COLUMN anexo DROP DEFAULT;
ALTER TABLE public.motivos_faltas ALTER COLUMN status DROP DEFAULT;
ALTER TABLE public.protocolo_arquivos ALTER COLUMN status DROP DEFAULT;
ALTER TABLE public.protocolo_arquivos ALTER COLUMN tamanho_bytes DROP DEFAULT;
ALTER TABLE public.protocolo_lotes ALTER COLUMN status DROP DEFAULT;
ALTER TABLE public.protocolo_lotes ALTER COLUMN total_arquivos DROP DEFAULT;
ALTER TABLE public.protocolo_lotes ALTER COLUMN total_erro DROP DEFAULT;
ALTER TABLE public.protocolo_lotes ALTER COLUMN total_processado DROP DEFAULT;
ALTER TABLE public.protocolo_lotes ALTER COLUMN total_sucesso DROP DEFAULT;
ALTER TABLE public.recurso_glosa_itens ALTER COLUMN status DROP DEFAULT;
ALTER TABLE public.server_configs ALTER COLUMN is_active DROP DEFAULT;
ALTER TABLE public.server_configs ALTER COLUMN preference_bonus DROP DEFAULT;

-- ── S11. Nullability divergente (prod é nullable; DROP NOT NULL é no-op lá;
--         tabelas locais ainda sem dados — sem validação onerosa) ────────────
ALTER TABLE public.carteirinha_codigo_benef_auditoria ALTER COLUMN created_at DROP NOT NULL;
ALTER TABLE public.carteirinhas ALTER COLUMN carteirinha DROP NOT NULL;
ALTER TABLE public.cron_configs ALTER COLUMN enabled DROP NOT NULL;

-- ── S12. Tipos divergentes (prod: TEXT/JSON; ALTER TYPE para o mesmo tipo em
--         prod é no-op sem rewrite; local reescreve tabelas pequenas) ─────────
ALTER TABLE public.agendamentos ALTER COLUMN "Id_profissional" TYPE TEXT USING "Id_profissional"::TEXT;
ALTER TABLE public.corpo_clinico ALTER COLUMN id_profissional TYPE TEXT USING id_profissional::TEXT;
ALTER TABLE public.protocolo_arquivos ALTER COLUMN atendimentos TYPE JSON USING atendimentos::JSON;

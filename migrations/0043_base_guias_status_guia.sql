-- Migration 0043: [RECONSTRUÇÃO 2026-12-12] Lacunas da cadeia de migrations
-- ═════════════════════════════════════════════════════════════════════════════
-- Esta é uma RECONSTRUÇÃO: o arquivo 0043 original nunca existiu no git (git
-- log --all vazio; past_fixes tem run_migration_42.py e run_migration_44.py,
-- sem 43) e não há registro 0043 na public.migrations_log de produção.
-- O arquivo fecha as lacunas comprovadas por evidência: objetos que EXISTEM em
-- produção, são REQUERIDOS por migrations posteriores e que NENHUMA migration
-- cria — sem eles, a cadeia 0001→0123 interrompe. Drift não-quebrante (sem
-- dependência de migration) vai para 0124_reconcilia_drift_producao.sql.
-- Detalhes: docs/padronizacao_TISS/historico_migrations.md.
--
-- IDEMPOTÊNCIA/ROLLBACK (N2/N3): tudo com IF NOT EXISTS. Aplicada sobre
-- produção (E9) = no-op (objetos já existem). Rollback local: recriar o banco
-- (docker compose -f docker-compose.db-local.yml down -v).
--
-- NOTA COSMÉTICA: em produção base_guias.status_guia ocupa a posição ordinal
-- 14 (criada antes da 0031); nesta reconstrução é acrescentada ao final
-- (Postgres não reordena colunas). O diff semântico local×produção ignora
-- ordem ordinal; diferença cosmética documentada no baseline_schema_local.md.

-- ── SEÇÃO 1: base_guias.status_guia (lacuna do intervalo 0042–0044) ─────────
-- EVIDÊNCIA 1: a migration 0044 usa base_guias.status_guia (função
--   func_preenche_validade_ipasgo e trigger trg_preenche_validade_ipasgo) e
--   nenhuma migration cria a coluna: cadeia interrompida em 0044 (execução
--   local 2026-12-12: "column status_guia of relation base_guias does not
--   exist").
-- EVIDÊNCIA 2: produção tem base_guias.status_guia TEXT NULL DEFAULT
--   'Autorizado' (information_schema.columns, somente-leitura 2026-12-12),
--   posição ordinal 14 — entre id_convenio (0017) e saldo (0031): ALTER
--   direto em produção, fora da linhagem.
-- EVIDÊNCIA 3: past_fixes/deployment_full.sql (referência) NÃO contém
--   status_guia: descarta aplicação em lote conhecida.

ALTER TABLE base_guias ADD COLUMN IF NOT EXISTS status_guia TEXT DEFAULT 'Autorizado';

-- ── SEÇÃO 2: public.logs (lacuna pré-0058; tabela legada vazia) ─────────────
-- EVIDÊNCIA 1: a 0058 faz ALTER TABLE logs ADD COLUMN user_id, a 0066 habilita
--   RLS em logs e cria idx_logs_job, e os schedules da 0012 citam "DELETE FROM
--   logs": sem a tabela, a cadeia interrompe na 0058 (execução local
--   2026-12-12: "relation logs does not exist").
-- EVIDÊNCIA 2: produção tem public.logs com 7 colunas e ZERO linhas (legada; a
--   aplicação usa worker.logs desde a 0067) — user_id está na posição ordinal
--   7, ou seja: as 6 primeiras colunas existiam antes da 0058, que acrescentou
--   user_id. Exatamente o que esta reconstrução reproduz.
-- EVIDÊNCIA 3: forma confirmada em produção (read-only 2026-12-12): PK
--   logs_pkey, FKs logs_job_id_fkey→jobs(id) e logs_carteirinha_id_fkey→
--   carteirinhas(id) ON DELETE SET NULL, created_at default now(). Nascida
--   fora da linhagem (padrão create_all do ORM no boot do main.py).
-- Nota: o índice ix_logs_id (artefato de create_all, sem proveniência em
--   migration) é drift NÃO-quebrante → 0124, não aqui.

CREATE TABLE IF NOT EXISTS logs (
    id SERIAL PRIMARY KEY,
    job_id INTEGER REFERENCES jobs(id) ON DELETE SET NULL,
    carteirinha_id INTEGER REFERENCES carteirinhas(id) ON DELETE SET NULL,
    level TEXT,
    message TEXT,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
);

-- ── SEÇÃO 3: base_guias.data_solicitacao (lacuna pré-0068) ──────────────────
-- EVIDÊNCIA 1: a 0068 (criação de solicitacoes) copia data_solicitacao de
--   base_guias (INSERT ... SELECT, linha 57) e nenhuma migration cria a coluna
--   em base_guias — cadeia interrompida em 0068 (execução local 2026-12-12).
-- EVIDÊNCIA 2: produção tem base_guias.data_solicitacao DATE NULL (ordinal
--   21, entre cod_prestador/0056 e user_id/0058): ALTER manual anterior ao
--   lote de 2026-05-21, fora da linhagem de migrations.

ALTER TABLE base_guias ADD COLUMN IF NOT EXISTS data_solicitacao DATE;



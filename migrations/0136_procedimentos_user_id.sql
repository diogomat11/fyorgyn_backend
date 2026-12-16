-- ============================================================
-- Migration 0136: procedimentos por tenant (user_id) — Evoluir onda 2
-- Plano: backend/docs/plano_estrategia_mapeamento_integracoes.md (D4, DEV-12)
-- Depende de: 0001.. (tabela procedimentos), 0001.. (users)
--
-- Semântica: user_id NULL = linha do catálogo LEGADO compartilhado (escopo por
-- id_convenio, comportamento atual preservado); user_id NOT NULL = catálogo
-- próprio do tenant (criado pelo importar_catalogo/de-para da onda 2).
-- Sem backfill: duplicar linhas por tenant criaria colisão de catálogo sem
-- ganho — a resolução continua por (id_convenio) nas linhas NULL.
--
-- Idempotente: IF NOT EXISTS (aditivo). Rollback: DROP COLUMN user_id (após
-- validar que nenhum procedimento de tenant depende dela — N3).
-- Política D11: aplicar NO LOCAL primeiro; produção só com autorização expressa do PO.
-- ============================================================

ALTER TABLE public.procedimentos
    ADD COLUMN IF NOT EXISTS user_id INTEGER REFERENCES public.users(id) ON DELETE CASCADE;

CREATE INDEX IF NOT EXISTS ix_procedimentos_user_id ON public.procedimentos (user_id);

COMMENT ON COLUMN public.procedimentos.user_id IS
    'Tenant dono do catálogo (D4). NULL = linha legada compartilhada por convenio.';

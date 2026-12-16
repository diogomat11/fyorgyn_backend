-- Migration 0130: Índices ORM (`ix_*`) das tabelas TISS 0125–0128
-- ═════════════════════════════════════════════════════════════════════════════
-- Objetivo: alinhar formalmente em migration os índices `index=True` declarados
-- em `backend/models.py` (ConfigTissConvenio, SolicitacaoPedido,
-- AutorizacaoHeader, GuiaDocumento) que `Base.metadata.create_all` materializa
-- no boot do `main.py`, mantendo identidade 100% entre banco local e produção
-- (`diff_schema_local_prod.py` exit 0).
-- Idempotente: CREATE INDEX IF NOT EXISTS. Rollback: aditivo (N2).

CREATE INDEX IF NOT EXISTS ix_config_tiss_convenio_id ON public.config_tiss_convenio (id);
CREATE INDEX IF NOT EXISTS ix_config_tiss_convenio_id_convenio ON public.config_tiss_convenio (id_convenio);

CREATE INDEX IF NOT EXISTS ix_solicitacao_pedidos_id ON public.solicitacao_pedidos (id);
CREATE INDEX IF NOT EXISTS ix_solicitacao_pedidos_user_id ON public.solicitacao_pedidos (user_id);
CREATE INDEX IF NOT EXISTS ix_solicitacao_pedidos_id_convenio ON public.solicitacao_pedidos (id_convenio);
CREATE INDEX IF NOT EXISTS ix_solicitacao_pedidos_senha ON public.solicitacao_pedidos (senha);

CREATE INDEX IF NOT EXISTS ix_autorizacoes_id ON public.autorizacoes (id);
CREATE INDEX IF NOT EXISTS ix_autorizacoes_pedido_id ON public.autorizacoes (pedido_id);
CREATE INDEX IF NOT EXISTS ix_autorizacoes_user_id ON public.autorizacoes (user_id);
CREATE INDEX IF NOT EXISTS ix_autorizacoes_id_convenio ON public.autorizacoes (id_convenio);
CREATE INDEX IF NOT EXISTS ix_autorizacoes_senha ON public.autorizacoes (senha);

CREATE INDEX IF NOT EXISTS ix_guias_id ON public.guias (id);
CREATE INDEX IF NOT EXISTS ix_guias_user_id ON public.guias (user_id);
CREATE INDEX IF NOT EXISTS ix_guias_id_convenio ON public.guias (id_convenio);
CREATE INDEX IF NOT EXISTS ix_guias_senha ON public.guias (senha);

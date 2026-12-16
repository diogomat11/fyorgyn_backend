-- ============================================================
-- Migration 0135: desacoplamento integrador↔convenio (D10, Fase 3)
-- Plano: backend/docs/plano_estrategia_mapeamento_integracoes.md (§2.6/D10)
-- Depende de: 0085 (integradores), 0092/0102 (mapping/espaços)
--
-- Papéis dos schemas (definição do PO):
--   worker.integradores      = CADASTRO dos integradores (espaço W; sem id_convenio — já correto)
--   public.user_integradores = RELAÇÃO tenant(user_id) ↔ integrador tipo agendamento
--   public.integradores      = RELAÇÃO convenio ↔ integrador tipo convenio (espelho admin)
--
-- O relax torna o vínculo OPCIONAL: obrigatório apenas para tipo_operacao='convenio'
-- (validado na aplicação); integradores tipo 'agendamento' deixam de exigir convênio
-- de fachada. Placeholders existentes (0073b CLMF, 0084b Evoluir) seguem intactos.
-- worker.jobs.id_convenio continua NOT NULL nesta etapa (migração própria fica para
-- o passo médio do D10, quando os consumers de agenda forem ajustados).
--
-- Idempotente: DROP NOT NULL é no-op se já nullable. Rollback: re-apply NOT NULL
-- (N3 — verificar antes que nenhum NULL existe e que os placeholders continuam mapeados).
-- Política D11: aplicar NO LOCAL primeiro; produção só com autorização expressa do PO.
-- ============================================================

ALTER TABLE public.integradores ALTER COLUMN id_convenio DROP NOT NULL;

ALTER TABLE public.integrador_operacoes ALTER COLUMN id_convenio DROP NOT NULL;

COMMENT ON COLUMN public.integradores.id_convenio IS
    'Vínculo convenio↔integrador (espelho admin). Obrigatório para tipo_operacao=convenio (D10); opcional para agendamento.';

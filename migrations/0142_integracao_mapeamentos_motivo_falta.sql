-- 0142 — E-11 (plano_evoluir_implantacao_ops.md, D-E4): entidade 'motivo_falta'
-- entra no de-para. A CHECK da 0131 whitelistava as 6 entidades originais;
-- motivo_falta é acrescentada sem tocar nas existentes (expand-and-contract —
-- nenhuma linha é apagada ou alterada).
-- Idempotente: re-run não erro.

ALTER TABLE public.integracao_mapeamentos
  DROP CONSTRAINT IF EXISTS integracao_mapeamentos_entidade_check;

ALTER TABLE public.integracao_mapeamentos
  ADD CONSTRAINT integracao_mapeamentos_entidade_check
  CHECK (entidade IN
    ('convenio','procedimento','area','unidade','profissional','paciente','motivo_falta'));

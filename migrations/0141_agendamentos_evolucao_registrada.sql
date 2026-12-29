-- ============================================================
-- Migration 0141: flag de evolução registrada no agendamento (Evoluir OP9)
-- Depende de: 0138/0140 (identidade do agendamento por tenant + integrador)
--
-- No Evoluir, quando o agendamento recebe registro de evolução, o status do
-- portal vai de Confirmado para Concluído — e o agendamento SAI do relatório
-- "em aberto" que a OP9 lia como fonte única (jobs 31980/31981: 18/12 teve 199
-- linhas às 11h24 e 127 às 13h24; dias 14–17 ficaram com 10/11/9/43). A OP9
-- passa a montar a grade completa e a trazer também os concluídos.
-- Para o HUB eles continuam sendo Status = 'Confirmado'; este flag marca que
-- já existe evolução registrada no portal.
--
-- Idempotente: ADD COLUMN IF NOT EXISTS. Aditiva: default FALSE nos 24k+ linhas
-- existentes e nos consumers que não conhecem a coluna (CLMF, upload, CRUD).
-- Rollback (N3): ALTER TABLE public.agendamentos DROP COLUMN evolucao_registrada;
-- Política D11: aplicar NO LOCAL primeiro; produção só com autorização expressa do PO.
-- ============================================================

ALTER TABLE public.agendamentos
    ADD COLUMN IF NOT EXISTS evolucao_registrada BOOLEAN NOT NULL DEFAULT FALSE;

COMMENT ON COLUMN public.agendamentos.evolucao_registrada IS
    'Evoluir OP9: TRUE quando o agendamento está Concluído no portal (recebeu registro de evolução). No HUB o Status segue Confirmado.';

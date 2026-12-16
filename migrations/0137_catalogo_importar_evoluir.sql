-- ============================================================
-- Migration 0137: OP importar_catalogo para o integrador Evoluir (100) — onda 2
-- Plano: backend/docs/plano_estrategia_mapeamento_integracoes.md (D5/DEV-10)
-- Depende de: 0103 (catálogo canônico), 0085/0102 (integradores/espaços)
--
-- Cataloga a rotina op_catalogo_importar (canônica importar_catalogo) para o 100,
-- espelhando o padrão já seedado para o 101 na 0131. As OPs de AGENDA do Evoluir
-- (sincronizar_agendamentos/confirmar/registrar falta) NÃO são catalogadas — o
-- portal sistemaevoluir.com.br não expõe endpoints de agenda (backlog E1–E4 do
-- plano_integradores_agendamento §12.2; sondagem /api/* pendente).
--
-- Idempotente: NOT EXISTS guards. Rollback: DELETE das 2 linhas seedadas (N3).
-- Política D11: aplicar NO LOCAL primeiro; produção só com autorização expressa do PO.
-- ============================================================

INSERT INTO worker.integrador_operacoes
    (id_integrador, rotina, operacao_canonica, descricao, tipo_processamento, ativo, modo_execucao)
SELECT 100, 'op_catalogo_importar', 'importar_catalogo',
       'Importa catálogo do Evoluir (areas/profissionais/pacientes) para a fila de de-para',
       'local', TRUE, 'manual'
WHERE NOT EXISTS (
    SELECT 1 FROM worker.integrador_operacoes
    WHERE id_integrador = 100 AND rotina = 'op_catalogo_importar'
);

INSERT INTO public.integrador_operacoes
    (id_integrador, id_convenio, rotina, operacao_canonica, descricao, tipo_processamento, ativo, ordem)
SELECT 100, i.id_convenio, 'op_catalogo_importar', 'importar_catalogo',
       'Espelho público do OP de importação de catálogo do Evoluir', 'local', TRUE, 8
FROM public.integradores i
WHERE i.id_integrador = 100
  AND NOT EXISTS (
    SELECT 1 FROM public.integrador_operacoes
    WHERE id_integrador = 100 AND rotina = 'op_catalogo_importar'
);

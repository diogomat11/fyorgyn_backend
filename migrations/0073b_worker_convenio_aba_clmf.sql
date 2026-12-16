-- Migration 0073b: [RECONSTRUÇÃO 2026-12-12] Âncora worker.convenios(101) — ABA CLMF
-- ═════════════════════════════════════════════════════════════════════════════
-- Fechamento de lacuna da cadeia, no mesmo espírito da 0043 (reconstrução
-- evidenciada): a 0074 registra OPs de workflow do ABA CLMF em
-- worker.convenio_operacoes (id_convenio=101) e a 0079 registra a op6 do mesmo
-- integrador — ambas com FK para worker.convenios(id_convenio). A 0072 povoa o
-- worker.convenios apenas com 1, 2, 3, 6 e 100; a 0073 insere 101 apenas no
-- public.convenios. Nenhuma migration insere 101 no worker: sem esta âncora, a
-- cadeia 0001→0123 interrompe na 0074 (execução local 2026-12-12: "Key
-- (id_convenio)=(101) is not present in table convenios", FK
-- convenio_operacoes_id_convenio_fkey).
--
-- Em produção o 101 chegou ao worker fora da linhagem (provável ajuste manual
-- na janela do lote de 2026-05-21): hoje worker.integradores tem
-- (101, 'ABA CLMF', 'ABA_CLMF', ativo, tipo 'agendamento' — setado pela 0086).
-- A 0086 marcará tipo_operacao='agendamento' para 100 e 101; a forma abaixo
-- reproduz o par (nome, sigla) exato observado em produção (read-only
-- 2026-12-12).
--
-- Posicionamento: "0073b" ordena lexicamente entre 0073_aba_clmf_setup.sql e
-- 0074_create_motivos_faltas_and_workflow_ops.sql — precisa executar depois
-- da 0072 (cria worker.convenios) e antes da 0074 (FK). Não há slot numérico
-- livre no intervalo e migrations já aplicadas não são editadas (N3).
--
-- IDEMPOTÊNCIA/ROLLBACK: ON CONFLICT (id_convenio) DO NOTHING. Aplicada sobre
-- produção (E9) = no-op. Rollback local: recriar o banco.

INSERT INTO worker.convenios (id_convenio, nome, sigla, ativo)
VALUES (101, 'ABA CLMF', 'ABA_CLMF', TRUE)
ON CONFLICT (id_convenio) DO NOTHING;

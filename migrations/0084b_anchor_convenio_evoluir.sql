-- Migration 0084b: [RECONSTRUÇÃO 2026-12-12] Âncora convenios(100) exigida pela 0085
-- ═════════════════════════════════════════════════════════════════════════════
-- Fechamento de lacuna da cadeia (mesmo espírito da 0043/0073b/0077b): a 0085
-- (camada integradores no public) semeia public.integradores para os convênios
-- 1, 2, 3, 6, 8, 9, 21, 31, 100 e 101, com FK public.convenios(id_convenio).
-- O convênio 100 ('Evoluir') existe em produção apenas pela aplicação
-- (importação Evoluir cria convênios por nome) — nenhuma migration o cria:
-- sem a âncora, a cadeia 0001→0123 interrompe na 0085 (execução local
-- 2026-12-12: "Key (id_convenio)=(100) is not present in table convenios",
-- FK integradores_id_convenio_fkey).
--
-- Os demais convênios criados via app em produção (10–25, 103–118…) NÃO são
-- exigidos por nenhuma migration e chegam ao local com a importação da E3
-- (truncate + carga do dump real), não por reconstruction.
--
-- Posicionamento: "0084b" ordena lexicamente entre 0084_corpo_clinico_id_
-- profissional_nullable.sql e 0085_integradores_schema.sql — imediatamente
-- antes da primeira necessidade. Sem slot numérico livre; migrations já
-- aplicadas não são editadas (N3).
--
-- IDEMPOTÊNCIA/ROLLBACK: ON CONFLICT (id_convenio) DO NOTHING + setval
-- guardado. Aplicada sobre produção (E9) = no-op. Rollback local: recriar o banco.

INSERT INTO public.convenios (id_convenio, nome)
VALUES (100, 'Evoluir')
ON CONFLICT (id_convenio) DO NOTHING;

SELECT setval(
    'convenios_id_convenio_seq',
    GREATEST((SELECT COALESCE(MAX(id_convenio), 1) FROM public.convenios), 100)
);

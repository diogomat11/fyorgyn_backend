-- Migration 0077b: [RECONSTRUÇÃO 2026-12-12] Âncoras users(14, 15) exigidas pela 0078
-- ═════════════════════════════════════════════════════════════════════════════
-- Fechamento de lacuna da cadeia (mesmo espírito da 0043/0073b): a 0078 semeia
-- public.unidades para os user_id 14 ('Evoluir CDI' — "Evoluir Matriz") e 15
-- ('brincando_aprendendo' — "Evoluir Nerópolis"), com FK users(id) ON DELETE
-- CASCADE. Esses usuários existem em produção apenas pela aplicação (nunca
-- por migration): sem as âncoras, a cadeia 0001→0123 interrompe na 0078
-- (execução local 2026-12-12: "Key (user_id)=(14) is not present in table
-- users", FK unidades_user_id_fkey).
--
-- Posicionamento: "0077b" ordena lexicamente entre 0077_create_user_convenio_
-- workflows.sql e 0078_create_unidades_table.sql — depois da 0058 (que cita o
-- user 15 com guarda IF EXISTS; em produção, na janela da 0058, o user 15
-- ainda não existia e a guarda dispensava os UPDATEs: colocar as âncoras
-- aqui reproduz esse comportamento) e imediatamente antes da primeira
-- necessidade real (0078). Não há slot numérico livre; migrations já
-- aplicadas não são editadas (N3).
--
-- api_key é PLACEHOLDER (estagiário de cadeia): a importação da E3 trunca as
-- tabelas locais e recarrega os usuários reais de produção por cima.
--
-- IDEMPOTÊNCIA/ROLLBACK: ON CONFLICT (id) DO NOTHING + setval guardado.
-- Aplicada sobre produção (E9) = no-op. Rollback local: recriar o banco.

INSERT INTO public.users (id, username, api_key, status, validade, created_at, updated_at)
VALUES
    (14, 'Evoluir CDI', 'CHAIN_ANCHOR_14_SUBSTITUIDO_PELO_IMPORT', 'Ativo', NULL, NOW(), NOW()),
    (15, 'brincando_aprendendo', 'CHAIN_ANCHOR_15_SUBSTITUIDO_PELO_IMPORT', 'Ativo', NULL, NOW(), NOW())
ON CONFLICT (id) DO NOTHING;

-- Mantém a sequence do users.id à frente das âncoras (evita colisão de
-- SERIAL antes da importação E3 realinhar tudo com setval por dados reais).
SELECT setval(
    pg_get_serial_sequence('public.users', 'id'),
    GREATEST((SELECT COALESCE(MAX(id), 1) FROM public.users), 15)
);

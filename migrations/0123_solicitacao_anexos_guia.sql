-- 0123 — Anexos da guia no regulador IPASGO (OP11 / OP22)
--
-- 1) solicitacoes.anexos_guia (JSONB): lista de anexos ativos da guia no
--    regulador do IPASGO, trazida pela OP11 (/File/GetAllFiles) para guias
--    não autorizadas e persistida pelo guias_sync_service.
--    Formato: [{nome, desc_tipo_anexo, id_tipo_anexo, data, tamanho, usuario}].
-- 2) Seeds da OP22 (op22_gerenciar_anexo_guia):
--    - worker.integrador_operacoes: catálogo runtime;
--    - public.integrador_operacoes: espelho admin;
--    - public.convenio_operacoes: seletor de operações.

ALTER TABLE solicitacoes
    ADD COLUMN IF NOT EXISTS anexos_guia JSONB;

-- Catálogo runtime do worker (IPASGO = id_integrador 6)
INSERT INTO worker.integrador_operacoes (id_integrador, rotina, descricao, tipo_processamento, ativo, modo_execucao)
VALUES (6, 'op22_gerenciar_anexo_guia',
        'Gerenciamento de anexos (excluir/anexar/trocar) de guia no regulador IPASGO (FacPlan)',
        'local', TRUE, 'automatico')
ON CONFLICT (id_integrador, rotina) DO UPDATE SET
    descricao = EXCLUDED.descricao,
    ativo = EXCLUDED.ativo;

-- Espelho admin (public)
INSERT INTO public.integrador_operacoes (id_integrador, id_convenio, rotina, descricao, tipo_processamento, ativo)
VALUES (6, 6, 'op22_gerenciar_anexo_guia',
        'Gerenciamento de anexos (excluir/anexar/trocar) de guia no regulador IPASGO (FacPlan)',
        'local', TRUE)
ON CONFLICT (id_integrador, rotina) DO UPDATE SET
    descricao = EXCLUDED.descricao,
    ativo = EXCLUDED.ativo;

-- Seletor público de operações
INSERT INTO public.convenio_operacoes (id_convenio, valor, descricao)
VALUES (6, 'op22_gerenciar_anexo_guia', '22 - Gerenciar Anexos da Guia (Regulador IPASGO)')
ON CONFLICT DO NOTHING;

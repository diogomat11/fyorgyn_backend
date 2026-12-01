-- 0121 — AMIL (convênio 9): Faturamento Parte 1 (Importação em Lote Convênio)
--
-- Decisão D3: migration contém APENAS DDL (seeds das OPs ficam em scripts/seed_amil_ops.py).
--
-- 1. public.corpo_clinico:
--    - codigo_amil TEXT NULL (idEquipeClinicaOperadora na AMIL) + índice parcial.
-- 2. public.faturamento_lotes:
--    - Campos de guia/execução/faturamento necessários para edição em lote antes do envio:
--      senha, numero_guia_prestador, data_confirmacao, situacao_portal,
--      hora_inicio, hora_fim, id_corpo_clinico (FK -> corpo_clinico.id + índice B-tree),
--      profissional_nome, grau_participacao, portal_meta (JSONB).

ALTER TABLE public.corpo_clinico
    ADD COLUMN IF NOT EXISTS codigo_amil TEXT NULL;

CREATE INDEX IF NOT EXISTS ix_corpo_clinico_codigo_amil
    ON public.corpo_clinico (codigo_amil)
    WHERE codigo_amil IS NOT NULL;

COMMENT ON COLUMN public.corpo_clinico.codigo_amil IS
    'AMIL (convênio 9): idEquipeClinicaOperadora do profissional no portal AMIL';

ALTER TABLE public.faturamento_lotes
    ADD COLUMN IF NOT EXISTS senha TEXT NULL,
    ADD COLUMN IF NOT EXISTS numero_guia_prestador TEXT NULL,
    ADD COLUMN IF NOT EXISTS data_confirmacao DATE NULL,
    ADD COLUMN IF NOT EXISTS situacao_portal TEXT NULL,
    ADD COLUMN IF NOT EXISTS hora_inicio TEXT NULL,
    ADD COLUMN IF NOT EXISTS hora_fim TEXT NULL,
    ADD COLUMN IF NOT EXISTS id_corpo_clinico INTEGER NULL REFERENCES public.corpo_clinico(id) ON DELETE SET NULL,
    ADD COLUMN IF NOT EXISTS profissional_nome TEXT NULL,
    ADD COLUMN IF NOT EXISTS grau_participacao INTEGER NULL,
    ADD COLUMN IF NOT EXISTS portal_meta JSONB NULL;

CREATE INDEX IF NOT EXISTS ix_faturamento_lotes_id_corpo_clinico
    ON public.faturamento_lotes (id_corpo_clinico)
    WHERE id_corpo_clinico IS NOT NULL;

COMMENT ON COLUMN public.faturamento_lotes.situacao_portal IS
    'Situação no portal de Contas Automáticas (ex.: NAO_DIGITADO, DIGITADO, ENVIADO, CANCELADO)';
COMMENT ON COLUMN public.faturamento_lotes.portal_meta IS
    'Metadados técnicos do item no portal AMIL (codigo_guia, id_procedimento_portal, id_profissional_portal, tabela, cbo, editado_local)';

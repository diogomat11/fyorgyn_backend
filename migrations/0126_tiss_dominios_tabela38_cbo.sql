-- Migration 0126: TISS — domínios versionados: Tabela 38 (glosas) + CBO
-- ═════════════════════════════════════════════════════════════════════════════
-- Objetivo (diagnóstico F0 P-07): a glosa hoje é texto livre (2 registros em
-- justificativas_glosa) — sem código da Tabela 38 é impossível relatório de
-- glosa padronizado e recurso estruturado (skill TISS §glosas).
--   1. `tabela38_glosas` — domínio de motivos de glosa (código único; seeds
--      fiéis da skill do projeto: causa + descrição resumida).
--   2. `justificativas_glosa.codigo_tabela38` — coluna nullable + FK.
--   3. `cbo_ocupacoes` — domínio CBO (estrutura; carga de dados é script
--      dedicado da E6, não migration).
-- Dependências: justificativas_glosa (0114).
-- Rollback: aditivo; reversão = ignorar (N2).
-- Idempotente: IF NOT EXISTS / ON CONFLICT DO NOTHING.
-- Em produção (E9): cria domínio+coluna; FK valida trivialmente (coluna nasce vazia).

-- ── 1. Domínio Tabela 38 (motivos de glosa) ────────────────────────────────
CREATE TABLE IF NOT EXISTS public.tabela38_glosas (
    codigo TEXT PRIMARY KEY,
    descricao TEXT NOT NULL,
    causa TEXT,
    acao_preventiva TEXT,
    ativo BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW()
);

-- Seeds: skill-cadeia-tiss-ans.md §Tabela 38 (código | motivo | causa | ação)
INSERT INTO public.tabela38_glosas (codigo, descricao, causa, acao_preventiva) VALUES
  ('1001', 'Número da carteira inválido',
           'Digitação errada ou falta de zeros à esquerda',
           'Conferir carteirinha no portal via leitura/cópia'),
  ('1005', 'Atendimento anterior à inclusão do beneficiário',
           'Paciente sem cobertura ativa na data',
           'Validar elegibilidade antes do atendimento'),
  ('1201', 'Atendimento fora da vigência do contrato',
           'Plano suspenso ou cancelado',
           'Checar status ativo no check-in'),
  ('1304', 'Senha de autorização inválida ou inexistente',
           'Senha vencida ou não informada na guia',
           'Validar validade da senha antes da execução'),
  ('1401', 'Procedimento não coberto pelo plano',
           'Segmentação não cobre o exame (ex.: ambulatorial vs. hospitalar)',
           'Verificar cobertura na autorização prévia'),
  ('1705', 'Valor cobrado superior ao contratado',
           'Tabela desatualizada no sistema da clínica',
           'Atualizar tabelas de preços conforme aditivos contratuais'),
  ('1801', 'Procedimento/exame já cobrado anteriormente',
           'Duplicidade de envio de guia ou item',
           'Controlar numeração única de guias por lote'),
  ('2004', 'Ausência de assinatura do beneficiário',
           'Guia enviada sem assinatura do paciente',
           'Conferência física obrigatória antes de fechar o lote'),
  ('3001', 'Procedimento incompatível com o diagnóstico/idade/sexo',
           'Erro no código TUSS ou cadastro do paciente',
           'Revisar código TUSS e cadastro antes do faturamento')
ON CONFLICT (codigo) DO NOTHING;

-- ── 2. justificativas_glosa.codigo_tabela38 ────────────────────────────────
ALTER TABLE public.justificativas_glosa ADD COLUMN IF NOT EXISTS codigo_tabela38 TEXT;

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint
                   WHERE conrelid = 'public.justificativas_glosa'::regclass
                     AND conname = 'fk_justificativas_glosa_tabela38') THEN
        ALTER TABLE public.justificativas_glosa
        ADD CONSTRAINT fk_justificativas_glosa_tabela38
        FOREIGN KEY (codigo_tabela38) REFERENCES public.tabela38_glosas(codigo)
        ON DELETE SET NULL;
    END IF;
END $$;

-- ── 3. Domínio CBO (estrutura; seed por script dedicado na E6) ─────────────
CREATE TABLE IF NOT EXISTS public.cbo_ocupacoes (
    codigo TEXT PRIMARY KEY,
    descricao TEXT NOT NULL,
    ativo BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW()
);

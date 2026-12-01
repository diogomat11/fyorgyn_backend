-- 0122 — AMIL (convênio 9): mapa de código AMIL por CBO em corpo_clinico
--
-- Contexto (2026-11-30): hoje o portal AMIL devolve um código de equipe clínica
-- (idEquipeClinicaOperadora / codigoTsEquipeClinica) POR CBO para profissionais
-- com múltiplos CBOs (ex.: CRP 5773 com 251545→857475 e 239425→861300).
-- A AMIL normalizará no futuro agregando os CBOs no mesmo profissional (um
-- código único); até lá guardamos o mapa completo por CBO.
--
-- 1. public.corpo_clinico:
--    - codigo_amil_por_cbo JSONB NULL: {"<CBO>": "<codigo AMIL>", ...}
--      Chaves SEMPRE texto (CBO tem zero à esquerda, ex.: "223605").
--    - codigo_amil (0121) permanece como o código do CBO da linha (compat).

ALTER TABLE public.corpo_clinico
    ADD COLUMN IF NOT EXISTS codigo_amil_por_cbo JSONB NULL;

COMMENT ON COLUMN public.corpo_clinico.codigo_amil_por_cbo IS
    'AMIL (convênio 9): mapa CBO -> idEquipeClinicaOperadora (chaves texto).codigo_amil mantém o código do CBO da linha; quando a AMIL normalizar (1 código único) o mapa colapsa para 1 par sem quebrar consumidores.';

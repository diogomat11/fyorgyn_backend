# Relatório de QA e Regressão — Gate E8 (Padronização TISS/ANS)

> **Data:** 2026-12-13 · **Ambiente:** Banco Local Docker (`127.0.0.1:5433`, cópia real de produção importada na E3 + migrations `0125`–`0129`) · **Produção:** Somente leitura (N9 preservada, zero conexões `:6543`).
> **Script reproduzível:** `ENV_FILE=.env_local python backend/scripts/qa_e8_tiss.py`

---

## 1. Resumo Executivo

- **QA E8 (`qa_e8_tiss.py`):** **31/31 cenários APROVADOS (`PASS`)** cobrindo `QA_001`–`QA_020` (Prompt Mestre §15), `QA_IPASGO_EXT_01`–`04` (Plano §2 E8), `QA_F0_CRON_01`, `QA_F0_XML_01/02`, `QA_F0_ORFAOS_01`, `QA_F0_EXEC_01`, `QA_F0_ANEXO_01` (Diagnóstico F0 §14) e `QA_E7_CONTRATOS` (novos contratos backend↔frontend).
- **Suíte automatizada (`pytest tests`):** **336 passed, 1 skipped, 0 falhas** (incluindo os novos testes unitários/contrato em `backend/tests/test_tiss_e7_e8.py`).
- **Build do Frontend (`vite build`):** **OK** (`1.938` módulos transformados, `0` erros).
- **Bug crítico de portabilidade corrigido durante o QA E8:** `backend/services/xml_tiss_service.py` possuía caminho hardcoded de Windows (`C:\dev\Facil.Saude.FacTiss\...`) para o XSD `3.05.00`, o que lançaria `OSError` (HTTP 500) em servidores Linux/Render ou containers sem o diretório externo. Corrigido com resolução configurável (`TISS_XSD_3_05_00` → `backend/resources/xsd/V3_05_00/tissV3_05_00.xsd` → espelho local FacTiss) e fallback seguro de validação de XML bem-formado (`lxml.etree.parse`) + hash MD5 quando o XSD externo não está presente no host.

---

## 2. Matriz Completa de Resultados (31/31 PASS)

### 2.1 Cenários do Prompt Mestre (`QA_001`–`QA_020`)

| Código | Cenário | Resultado | Evidência verificada no banco local |
|---|---|---|---|
| `QA_001` | Solicitação com 1 procedimento | **PASS** | `7.504` itens vinculados a `solicitacao_pedidos` + `autorizacoes` |
| `QA_002` | Solicitação multi-procedimento | **PASS** | `40` guias multi-procedimento com itens e saldos individualizados |
| `QA_003` | Autorização parcial | **PASS** | `70` itens em `solicitacoes` com concessão parcial; `69` headers `PARCIAL` |
| `QA_004` | Falha técnica de job ≠ negativa | **PASS** | `28` jobs com `status='error'`, `0` falsos negados de negócio |
| `QA_005` | Job concluído com negativa de negócio | **PASS** | `562` solicitações `Negado` preservadas separadamente do status técnico |
| `QA_006` | Reprocessamento de job | **PASS** | Job real `31718` (`op11_import_guias_api`) reprocessado sem criar duplicatas (`7.412` pedidos/autorizações/documentos estáveis) |
| `QA_007` | Agendamento autorizado | **PASS** | `12.912` agendamentos confirmados vinculados a guias válidas |
| `QA_008` | Execução individual de sessão | **PASS** | `3.724` guias IPASGO com execuções individuais derivadas na view |
| `QA_009` | Faturamento `per_session` | **PASS** | `101.532` itens faturáveis com `detalheId` 100% único |
| `QA_010` | Reapresentação sem recriar execução | **PASS** | `20.728` execuções clínicas (`agendamentos`) preservadas sem duplicação |
| `QA_011` | Reutilização de guia por política | **PASS** | Política vigente IPASGO = `SENHA_DIA` (`TISS 3.05.00`) |
| `QA_012` | Agrupamento parametrizado | **PASS** | Configurado em `config_tiss_convenio` com vigência ativa |
| `QA_013` | Alteração de parâmetro preserva histórico | **PASS** | `PUT /api/tiss/config` encerra vigência anterior em `vigencia_inicio - 1 dia` e cria nova vigência sem sobrescrever histórico |
| `QA_014` | Protocolo de faturamento rastreável | **PASS** | `624` itens de protocolo vinculados a `base_guias` |
| `QA_015` | Retorno, glosa e Tabela 38 ANS | **PASS** | `2.597` itens de glosa rastreados; `9` códigos ativos em `tabela38_glosas` + vínculo em `justificativas_glosa` |
| `QA_016` | Integridade relacional | **PASS** | `0` guias sem `autorizacao_id`, `0` sem `guia_documento_id`, `0` pedidos sem autorização nas `7.504` guias IPASGO |
| `QA_017` | Compatibilidade do Worker | **PASS** | `0` jobs pendentes herdados executáveis no local; schema/contratos `worker` preservados |
| `QA_018` | Rejeição de parâmetros inválidos | **PASS** | `politica_guia` inválida → HTTP `422`; `codigo_tabela38` inexistente → HTTP `422`; `CNS` ≠ 15 dígitos → HTTP `400` |
| `QA_019` | Preservação de dados históricos | **PASS** | Volumes íntegros (`faturamento_lotes=101.532`, `base_guias=10.465`, `solicitacoes=13.360`), zero `DROP`/`TRUNCATE` |
| `QA_020` | Permissões e controle de acesso | **PASS** | Usuário não-admin bloqueado em `PUT /api/tiss/config` com HTTP `403` |

### 2.2 Cenários Específicos IPASGO e Diagnóstico F0

| Código | Cenário | Resultado | Evidência |
|---|---|---|---|
| `QA_IPASGO_EXT_01` | Guia externa cria cadeia uma única vez | **PASS** | Guia externa `#24461` com âncoras zeradas religou exatamente aos mesmos IDs (`aut=7439`, `doc=7439`) |
| `QA_IPASGO_EXT_02` | Reprocessar job OP11 não duplica | **PASS** | Contagens antes/depois idênticas em todas as tabelas da cadeia |
| `QA_IPASGO_EXT_03` | Guia da plataforma não vira externa | **PASS** | Guia `#24511` (`job_id IS NOT NULL`) preservou `origem='PLATAFORMA'` (e `solicitacao_pedidos.origem='PLATAFORMA'`) |
| `QA_IPASGO_EXT_04` | Backfill bate com F0 | **PASS** | `7.504/7.504` guias IPASGO com cadeia completa; partição de autorizadas: `6.862 EXTERNA_PORTAL + 642 PLATAFORMA = 7.504` |
| `QA_F0_CRON_01` | Cronologia saneada + CHECKs validados | **PASS** | `0` invertidas em `base_guias` e `solicitacoes`; `4/4` constraints `0127` com `convalidated=true` |
| `QA_F0_XML_01` | XML lote 94651 no adapter `3.05.00` | **PASS** | `7` arquivos XML gerados (`649` guias, `2.393` itens), MD5 calculado, XSD `3.05.00` validado (`0` erros) |
| `QA_F0_XML_02` | Parametrização `4.03.00` + `centro_custo` | **PASS** | Vigência `4.03.00` com `opcoes.centro_custo` validada pelo checklist `V9` |
| `QA_F0_ORFAOS_01` | Órfãos legados `numero_guia` estáveis | **PASS** | `72` órfãos legados (idêntico ao baseline F0; `0` novos órfãos) |
| `QA_F0_EXEC_01` | View `execucoes_por_guia` concorda com base | **PASS** | `3.724` guias IPASGO na view == `3.724` na contagem direta == referência F0 |
| `QA_F0_ANEXO_01` | Pendências de anexo apontadas no pré-lote | **PASS** | `GET /api/tiss/lote/94651/validar` retorna `pendencias_anexo` (`2.393` itens / `649` guias sem anexo) com atalho de filtro na UI |
| `QA_E7_CONTRATOS` | Contratos REST consumidos pelo frontend E7 | **PASS** | `/tiss/tabela38` (9), `/tiss/cbo` (10), `/guias/` com `origem` e `guia_prestador`, `/convenios/credentials` (`cnes`), `/convenios/integrador-mapping` (`registro_ans=424188`) |

---

## 3. Runbook Pronto para o Gate E9 (Release em Produção — Aguardando Aprovação Expressa do PO)

> **IMPORTANTE (N9/N10):** Nenhuma etapa abaixo foi ou deve ser executada sem autorização explícita do PO para o Gate E9.

1. **Snapshot / Backup pré-release** do banco de produção (`ourddwzetcbdjnbvamgj`).
2. **Correção da sequence `users_id_seq`** em produção: `SELECT setval('public.users_id_seq', (SELECT GREATEST(MAX(id), 1) FROM public.users), true);`.
3. **Registro/aplicação controlada das migrations** (via scripts dedicados com registro em `public.migrations_log`):
   - `0043` e `0124` (no-op estrutural já comprovado em `validate_noop_prod_copy.py` — apenas registro/idempotência);
   - `0125_tiss_origem_config_convenio.sql` → `0129_normaliza_fk_procedimentos.sql`.
4. **Execução do backfill e saneamento em produção**:
   - `python backend/scripts/backfill_cadeia_externa.py --fase todas --apply` (preenche `registro_ans=424188` do IPASGO, seed CBO, saneia cronologias históricas e constrói cadeia TISS para guias externas);
   - `VALIDATE CONSTRAINT` dos 4 CHECKs da `0127`.
5. **Pós-validação de schema**:
   - Esvaziar conjuntos `E5_*` em `diff_schema_local_prod.py` e confirmar `exit 0` (diff local × prod vazio).
6. **Deploy da aplicação**:
   - Backend Hub (Render) → Frontend (Vercel).
7. **Preenchimento operacional na UI pós-deploy** (pelos gestores/PO):
   - Cadastrar `CNES` (e CBO/Conselho opcional) de cada clínica em **Credenciais** (`D2`);
   - Cadastrar `Registro ANS` dos demais convênios (Unimed Goiânia, Amil, Unimed Anápolis) em **Gestão de Convênios → Padrão TISS / ANS** (`D1`).

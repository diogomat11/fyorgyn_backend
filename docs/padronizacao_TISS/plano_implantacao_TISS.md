# Plano de Implantação — Padronização TISS/ANS no FYORGYN

> **STATUS: PROGRAMA COMPLETO E0→E9 EXECUTADO E VALIDADO EM PRODUÇÃO (2026-12-14, rev. 5).**
> Migrations `0043`, `0124` e `0125`–`0130`, saneamento cronológico, backfill da cadeia TISS (`7.504/7.504` guias IPASGO) e `4/4 VALIDATE CONSTRAINT` aplicados em produção com `diff_schema_local_prod.py` = `exit 0`.
> **Continuidade/handoff:** ver `status_execucao_plano.md` e `relatorio_QA_E8_TISS.md` (31/31 PASS + runbook E9).

| Revisão | Data | Mudanças |
|---|---|---|
| 1 | 2026-12-12 | Versão inicial (E0–E9) |
| 2 | 2026-12-12 | Histórico git das migrations; produção = `ourddwzetcbdjnbvamgj`; import com senhas cifradas; Docker; TISS flexível |
| **3** | 2026-12-12 | `.env_local` = cópia do `.env` mudando só o banco; **ops funcionando normalmente** no local (sem bloqueio) + isolamento dos pontos que escrevem em produção; **IPASGO prioritário**; **guias externas** (não solicitadas pela plataforma) geram solicitação/autorização/itens; **criar a migration `0043`** |
| **4** | 2026-12-12 | **Jobs pendentes importados bloqueados no local** (confirmado pelo PO); verificação no código de `BACKEND_WORKER_URL` (já tem default `http://localhost:8001` em `backend/.env`), `Local_worker/.env` (`BACKEND_API_URL`) e `REDIS_URL` (Upstash); esclarecimento da diferença entre jobs importados vs. novos jobs de teste de OPs IPASGO |
| **5** | 2026-12-12 | **§0.2 Modelo lógico alvo (pipeline TISS canônico)** como referência de design da E5 (entidade lógica → estrutura atual → gap); **§0.3 fase futura `agendamento_itens`** com constraints de design; **§0.4 foco por camada** (public/backend/frontend = peso principal; worker/backend_worker/Local_worker = somente adequação); **§0.5 sequenciamento F0** (F0 = entrega da E4); correções factuais (`ENV_FILE` ainda não existe no código e será criado na E0; `cron_configs` é do schema `public`, migration 0098; Redis local = compose atual + `REDIS_URL=` vazio); **decisões do PO: escopo do 1º bloco = E0→E3 e `USE_SUPABASE_STORAGE=false`** |

Fontes: `Prmpt_estruturacao_TISS.md` (prompt mestre v2.0), `skill-cadeia-tiss-ans.md`, `docs/plano_*.md`,
`DEPLOY.md`, `backend/migrations/` (última: `0123`), `backend/services/guias_sync_service.py`.

---

## 0. Normas do projeto

| # | Norma | Origem |
|---|---|---|
| N1 | Foco no schema `public`; `worker` só com ajustes pontuais e justificados; sem desacoplar schemas, sem renomear/mover tabelas, sem alterar FKs public↔worker | Prompt §1–2 |
| N2 | Proibido `DROP TABLE/COLUMN`, `TRUNCATE`, apagar histórico, desabilitar RLS; evolução *expand-and-contract* | Prompt §12 |
| N3 | Mudança estrutural = migration versionada em `backend/migrations/`, idempotente (`IF NOT EXISTS`/`DO $$`), com validação posterior e rollback documentado; migrations já aplicadas não são editadas | Prompt §12, padrão `0109/0110` |
| N4 | Aplicação por script dedicado (padrão `apply_migration_*.py`) com registro em `public.migrations_log`; nunca automática | Padrão CAESAN |
| N5 | Segredos (senhas Fernet, `api_key`, `mfa_code`, `FERNET_SECRET`) nunca impressos, versionados, logados ou citados em relatório | Prompt DB-006 |
| N6 | Constants, modularidade, Clean/DRY/KISS, lean; validação crítica no backend | Planos existentes |
| N7 | Documentação por etapa em `docs/` + `CHANGELOG.md` + `fluxos.md` (e `Local_worker/docs/fluxos/` quando mexer em OP) | Padrão CAESAN |
| N8 | Após alterar código: `graphify update .` | Regra do projeto |
| N9 | **Banco de produção: somente leitura** (dump) até a E9 | Pedido do PO |
| N10 | Gate de aprovação por etapa | Pedido do PO |

---

## 0.1 Migrations faltantes — levantamento git (já feito, somente leitura)

| Item | Evidência | Ação (rev. 3) |
|---|---|---|
| **`0043` ausente** | `git log --all -- migrations/0043*` vazio; nenhuma referência em `*.py`; `past_fixes/` tem `run_migration_42.py` e `run_migration_44.py`, sem 43; vizinhas: `0042_ipasgo_guide_linking.sql`, `0044_ipasgo_regras_validade_terapia.sql` | **Criar a migration `0043`** (decisão do PO) — procedimento na E2.5 |
| **`0024` triplicada** | `0024_add_job_params`, `0024_domain_schema`, `0024_fix_pei_all_unimed`; git só mostra `ca57d39` (2026-02-24) | Manter arquivos; fixar ordem lexical; documentar quais estão em `migrations_log` prod |
| **`0002_seed_data`, `0028_seed_operacoes`** | removidos no commit `d279a82`, existem hoje no disco | Comparar com `d279a82^`; documentar |
| `past_fixes/` | `apply_migration_18…37.py`, `deployment_full.sql`, `migrate_runner.py`, `restore_data.py` | `deployment_full.sql` como referência de comparação |
| Outros repos | `backend_worker/`, `Local_worker/` | Revisar na E2 |

---

## 0.2 Modelo lógico alvo (pipeline TISS) — referência de design para a E5

Pipeline canônico TISS (formato de referência):

```mermaid
flowchart TD
  SOL[SOLICITACOES<br/>1 registro por pedido] -- "1 : N" --> SOLI[SOLICITACAO_ITENS<br/>procedimentos solicitados]
  SOLI -- "1 : 0..1" --> AUT[AUTORIZACOES<br/>uma por solicitação, inclusive quando negada]
  AUT -- "1 : N" --> AUTI[AUTORIZACAO_ITENS<br/>procedimentos e quantidades concedidas]
  AUTI -- "1 : N" --> EXE[EXECUCOES<br/>uma linha por sessão realizada]
  EXE -- "1 : 0..N" --> GUI[GUIA_ITENS<br/>apresentações individuais das sessões]
  GUI -- "N : 1" --> GUIA[GUIAS<br/>documento TISS]
  GUIA -- "N : N via tabela associativa" --> LOTE[LOTES_FATURAMENTO<br/>transmissões/apresentações à operadora]
  AUT -. "opcional (documento da autorização<br/>reaproveitado no faturamento)" .-> GUIA
```

Mapeamento **entidade lógica → estrutura atual (fato verificado) → gap / candidato E5**:

| Entidade lógica | Estrutura atual | Gap / candidato E5 |
|---|---|---|
| SOLICITACOES (header) | Não existe como header. `public.solicitacoes` (migration `0068`) já é **1 linha por guia×procedimento** (nível item), UNIQUE `uq_solicitacao_guia_terapia` | Header `solicitacao_pedidos` + FK opcional `pedido_id` nas linhas atuais (expand-and-contract; uniques atuais preservadas) |
| SOLICITACAO_ITENS | Nível item já coberto por `solicitacoes` (`codigo_terapia`, `qtde_solicitada`) | Formalização apenas; sem nova tabela se o F0/E4 não justificar |
| AUTORIZACOES (header) | Não existe como entidade. Guia autorizada = linha em `base_guias` (`status_guia`, `senha`, `validade`, `data_autorizacao`); guia negada = status em `solicitacoes` | `autorizacoes` (header, criada **inclusive quando negada**) + FK `autorizacao_id` em `base_guias` |
| AUTORIZACAO_ITENS | `base_guias.sessoes_autorizadas` (nível item; índice funcional `0047`) | FK `autorizacao_id` em `base_guias` |
| EXECUCOES | `agendamentos` (1 linha por sessão; vínculo via `numero_guia` TEXT **sem FK** — DB-009) + `base_guias.sessoes_realizadas/saldo` (triggers `0036`/`0095`/`0100`) | Formalizar vínculo execução↔item autorizado; itens de agendamento ficam para a fase futura (§0.3) |
| GUIA_ITENS | `faturamento_lotes` já é item de apresentação por sessão (`detalheId` UNIQUE = idempotência) | Coberto como item; normalizar referências aos identificadores canônicos |
| GUIAS (documento) | Não existe como entidade; senha/nº prestador (`0049`)/nº operadora espalhados por `base_guias`, `faturamento_lotes`, `protocolo_itens` | Header `guias` (senha, nº guia prestador, nº guia operadora, principal/referenciada) |
| LOTES_FATURAMENTO | `lotes_convenio` (`0050`) + `faturamento_lotes.id_lote` = tabela associativa N:N **já existente** | Coberto; apenas ajustes pontuais |

**Regra:** a decisão final do modelo (quais headers criar) é da **E5, validada pelos números do F0/E4** — ex.: o volume de guias multi-procedimento determina se headers de solicitação/autorização/gua valem o custo de manutenção. Guias seguem **workflow pipeline fluido** com relacionamentos entre todas as etapas; nenhuma mudança quebre o vínculo legado `solicitacoes.base_guia_id` ↔ `agendamentos.numero_guia` ↔ `faturamento_lotes.agendamento_id`.

## 0.3 Fase futura: `agendamento_itens`

Um agendamento (assim como uma senha) poderá ter **múltiplos códigos de procedimento**, cada um facilmente relacionável a itens de autorização (`AUTORIZACAO_ITENS`):
- Candidato: `agendamento_itens (id, agendamento_id FK, código TUSS/procedimento, qtde, autorizacao_item_id FK nullable, ...)`.
- **Constraints de design — devem ser respeitadas já a partir da E5:**
  1. Nenhuma mudança da E5 pode introduzir premissa 1:1 agendamento↔procedimento (a modelagem precisa admitir N itens por agendamento);
  2. As colunas legadas de procedimento em `agendamentos` (`id_procedimento`, `cod_procedimento_fat`, `cod_procedimento_aut`, `valor_procedimento`, `nome_procedimento`) **permanecem** até a fase própria (expand-and-contract);
  3. Chaves de idempotência de itens futuros seguem o padrão existente: upsert por chave de negócio + savepoint (como índice `0047`, `uq_solicitacao_guia_terapia`, `detalheId`).

## 0.4 Foco por camada

| Camada | Peso no programa |
|---|---|
| Schema `public` | **Principal** — migrations TISS, headers, domínios versionados, integridade |
| Backend (hub) | **Principal** — E6: cadeia de guias externas, validações pré-faturamento, XML por versão |
| Frontend | **Principal** — E7: origem da solicitação, itens/status por item, identificadores de guia, pendências |
| Schema `worker` | Pontual — apenas parâmetros/payload/retorno de jobs (QA_017) |
| `backend_worker` / `Local_worker` | **Somente adequação de ambiente** (`.env_local`) neste bloco; zero código de negócio |

## 0.5 Sequenciamento F0

**F0 (Discovery, prompt mestre §14/§19) = entrega da E4** (`diagnostico_F0_TISS.md`, formato §18). A execução começa em E0–E3 porque o diagnóstico precisa do banco local com dados reais para **quantificar** os gaps (guias externas sem solicitação, guias multi-procedimento, órfãos de `numero_guia`, nulos TISS). **Escopo do 1º bloco aprovado pelo PO (rev. 5): E0→E3** — o bloco termina com o banco local pronto; E4/F0 é o gate seguinte.

---

## 1. Visão geral

```mermaid
flowchart LR
  E0[E0 Preparação e .env_local] --> E1[E1 Postgres local Docker]
  E1 --> E2[E2 Migrations 0001-0123 + criar 0043]
  E2 --> E3[E3 Import produção]
  E3 --> E4[E4 Discovery TISS foco IPASGO]
  E4 --> E5[E5 Desenho + migrations 0124+]
  E5 --> E6[E6 Backend e ops]
  E6 --> E7[E7 Frontend]
  E7 --> E8[E8 Testes e regressão]
  E8 --> E9[E9 Release produção]
```
Cada seta = gate de aprovação. Subagentes (após aprovação): *DB* (E1–E3, E5), *Discovery* (E4), *Backend* (E6), *Frontend* (E7), *QA* (E8); escrita paralela só em arquivos disjuntos.

---

## 2. Etapas

### E0 — Preparação e `.env_local`
1. **`backend/.env_local`** = cópia fiel do `backend/.env`, mesmo padrão e mesmas variáveis; **muda só o banco**: `SUPABASE_DB_HOST`, `SUPABASE_DB_PORT`, `SUPABASE_DB_NAME`, `SUPABASE_DB_USER`, `SUPABASE_PASSWORD`, `DATABASE_URL` → `localhost:5433`. Mesmo procedimento para `backend_worker/` e `Local_worker/` (cada um com seu `.env_local`).
2. Carregamento: **o suporte a `ENV_FILE` ainda não existe no código** (fato verificado: `backend/database.py:12` carrega `.env` com caminho fixo; idem `backend_worker` e `Local_worker`) — a E0 o cria: `load_dotenv(os.getenv("ENV_FILE") or <caminho .env atual>)` em `backend/database.py`, `backend_worker/database.py` e `Local_worker/Worker/database.py`. Com `ENV_FILE` ausente (produção), nada muda. `.env_local` incluído no `.gitignore` de cada repo.
3. Branch `feat/padronizacao-tiss` em cada repo (`backend`, `backend_worker`, `frontend`, `Local_worker`).
4. Verificar que o banco do dump é o projeto **`ourddwzetcbdjnbvamgj`** (o comentário no topo do `.env` cita `sutmrxreyfgsgofslrjj` — legado).

#### E0.1 — Isolamento do ambiente local e funcionamento das OPs
Verificação direta nos arquivos `.env` e no código atual:

| Componente / Variável | Situação verificada no código / `.env` | Ação no `.env_local` |
|---|---|---|
| `BACKEND_WORKER_URL` (`backend`) | **Você está certo:** não está definida em `backend/.env` e o código (`job_service.py:10`, `routes/crm.py:25`) já faz fallback para **`http://localhost:8001`**. | Nenhuma mudança extra; subir `backend_worker` local na porta `8001` com `backend_worker/.env_local` apontando para `localhost:5433`. |
| `BACKEND_API_URL` (`Local_worker`) | Em `Local_worker/.env` está `https://fyorgyn-backend.onrender.com/api` (produção), além do banco apontar para o pooler Supabase. | Em `Local_worker/.env_local`, apontar banco para `localhost:5433` e `BACKEND_API_URL=http://localhost:8000/api` (hub local), para devolver resultados e heartbeats ao local e não ao Render. |
| `REDIS_URL` (`backend`) | Em `backend/.env` está preenchida com `rediss://...@just-goose-109697.upstash.io:6379`, e `cache.py:24` prioriza `REDIS_URL` sobre `REDIS_HOST=localhost`. | Em `backend/.env_local`, deixar `REDIS_URL=` vazio (usa automaticamente `REDIS_HOST=localhost:6379` do `docker-compose.yml` local), evitando compartilhar cache/locks com produção. |
| `USE_SUPABASE_STORAGE` (`backend`) | Aponta para o bucket Supabase de produção. | **Decisão do PO** (§4): manter leitura ou usar `USE_SUPABASE_STORAGE=false` nos testes de escrita local. |

#### E0.2 — Diferença entre Jobs Pendentes Importados vs. Novos Jobs Locais (OPs IPASGO)
1. **Jobs vindos do dump de produção (`pending` / `running` / `scheduled`):** **BLOQUEADOS no local** (confirmado pelo PO). Na carga da E3, todo job não finalizado importado de produção é marcado como `cancelled` (com metadado/motivo `imported_from_prod_blocked`), garantindo que o `Local_worker` local **jamais** execute a fila que veio da produção.
2. **O que significa "executar OPs do IPASGO" nos testes locais:**
   - **Testes sem ir ao portal (padrão e 100% seguro):** reprocessar os payloads/JSONs reais de jobs históricos já concluídos (ou fixtures reais do dump) diretamente no `guias_sync_service.py` / backend local, validando toda a modelagem TISS, criação de solicitação/autorização/itens para guias externas, vínculo com agendamentos, lotes e geração de XML **sem disparar nenhum acesso externo**.
   - **Novos jobs disparados manualmente por nós no ambiente local (OPs ao vivo):** se você quiser testar a integração ponta a ponta clicando na UI local (ex.: criar um *novo* job local de **leitura** como OP2/consulta de guia ou sync de guias IPASGO), o `Local_worker` local consulta o portal e grava no banco local. Já novas OPs de **escrita** no portal (ex.: OP1 solicitar nova guia real na operadora, anexar arquivo real, enviar recurso de glosa real) alterariam dados lá no portal do IPASGO — por isso só seriam disparadas se e quando você pedir explicitamente um teste real.

**Aceite E0:** `.env_local` criados; `backend`, `backend_worker` (`:8001`) e `Local_worker` apontando exclusivamente para `localhost:5433` e Redis local; zero comunicação de escrita com Render/Supabase/Upstash de produção.

### E1 — PostgreSQL local (Docker)
1. `docker-compose.db-local.yml` (separado; `docker-compose.yml` atual não é alterado): **PostgreSQL 17** (prod 17.6), porta **5433** em `127.0.0.1`, volume nomeado.
2. `backend/scripts/local_db/00_supabase_stubs.sql`: roles `anon`/`authenticated`/`service_role`, schemas `auth`/`storage` mínimos (migrations `0087`, `0090`), extensões `pgcrypto`, `uuid-ossp`, `pg_cron` (imagem com pg_cron ou stub documentado).
**Aceite:** conexão em `localhost:5433`, versão 17.x, roles/schemas criados. **Rollback:** `docker compose -f docker-compose.db-local.yml down -v`.

### E2 — Migrations atuais e documentação
1. Ler `public.migrations_log` de **produção** (somente leitura) e cruzar com os arquivos (`historico_migrations.md`: migration × git (autor/data/commit) × `migrations_log` prod × aplicada local).
2. Runner `backend/scripts/local_db/apply_all_migrations.py`: ordem lexical, registra em `migrations_log` local, para no 1º erro; tratamento documentado de seeds (`0002`, `0025`, `0028`) e storage (`0090`).
3. Diff de schema local × produção (`pg_dump --schema-only` dos dois). Todo objeto de prod sem migration = **drift**.
4. `baseline_schema_local.md`: tabelas, FKs, índices, triggers (DB-007), funções, views, RLS, drift.

#### E2.5 — Criar a migration `0043` (decisão do PO)
1. **Origem do conteúdo, nesta ordem:** (a) registro `0043` em `migrations_log` prod (nome/data); (b) objetos que a `0044` ou posteriores **usam e nenhuma migration cria** (funções/colunas/triggers de vínculo de guias IPASGO entre `0042` e `0044`); (c) drift do diff de schema com data/assunto compatíveis com o intervalo 0042–0044.
2. Arquivo `backend/migrations/0043_<descricao_reconstruida>.sql`: cabeçalho explicando que é **reconstrução** (fonte de cada objeto), 100% idempotente (`CREATE OR REPLACE`, `IF NOT EXISTS`, `DO $$ … IF NOT EXISTS`), sem dados sensíveis. Se não houver evidência de conteúdo, a `0043` é criada como **migration documental idempotente sem efeito** (fecha a sequência e registra a lacuna).
3. Drift que **não** pertence ao intervalo 0042–0044 vai para migration separada `0124_reconcilia_drift_producao.sql` (idempotente) — não misturar na `0043`.
4. Validação: (i) banco local do zero com `0001→0124` gera schema **idêntico** ao de produção (diff vazio); (ii) aplicar `0043`/`0124` sobre cópia do schema de prod = **no-op** (nenhum objeto alterado).
5. Em produção (somente na E9): aplicação via script = apenas registro em `migrations_log` (no-op estrutural comprovado no item 4).

**Aceite E2:** runner sem erro; `0043` criada e validada; diff local×prod vazio após `0124`; documentos gerados. **Rollback:** recriar banco local.

### E3 — Importar dados reais de produção
> PO autorizou import real **inclusive senhas, mantendo criptografia** (LGPD: dados ficam só em disco local, banco em `127.0.0.1`, dump em pasta ignorada pelo git e apagado ao fim).
1. Dump **somente leitura** de `ourddwzetcbdjnbvamgj` com a credencial já existente no `.env` (`pg_dump --data-only`, schemas `public` e `worker` + o mínimo de `auth` exigido por FKs), snapshot consistente.
2. **Senhas e segredos copiados como estão** (cifrados Fernet/hash, sem decifrar nem converter). `FERNET_SECRET` igual ao de prod (já vem no `.env_local` copiado) → OPs decifram credenciais normalmente.
3. **Jobs pendentes/em andamento BLOQUEADOS no local (decisão do PO):** todos os registros de `worker.jobs` vindos do dump com status não terminal (`pending`, `running`, `processing`, `scheduled`, `retry`) têm seu status original salvo para auditoria e são convertidos para `cancelled` (`error_message = 'BLOQUEADO_IMPORT_LOCAL'`) **antes** de qualquer serviço/worker subir, além de desativar agendamentos automáticos (`public.cron_configs`, criada na migration `0098`) na carga inicial se necessário. Nenhum job herdado de produção será executado localmente. Histórico concluído (`completed`/`failed`) e seus JSONs de retorno são preservados integralmente para validação das regras TISS. `mfa_code` transitório zerado.
4. Carga em ordem de dependência com `session_replication_role = replica` apenas na sessão de carga; sequences ajustadas (`setval`) ao final.
5. Validação: contagem por tabela local × prod (volumes de referência: `faturamento_lotes` ~101k, `worker.logs` ~90k, `agendamentos` ~20k, `base_guias` ~10k, `solicitacoes` ~7k); 0 FKs violadas; `0` jobs em status pendente/executável após a carga; teste de decifragem Fernet por amostra **sem exibir valor**.
**Rollback:** recriar banco (E1) e reaplicar E2/E3.

### E4 — Discovery TISS (foco IPASGO, somente leitura)
1. **Fluxo IPASGO atual** (convênio 6): solicitação → `base_guias` → agendamento (`0042`, `0095`, `0100` vínculo guia) → execução → `faturamento_lotes`/`lotes_convenio` → protocolo (`0054`, `0069`) → conferência (`0115`) → recurso de glosa (`0114`, `0119`) → anexos (`0116`, `0123`) → XML (`docs/xml_tiss_ipasgo.md`). Mapear OPs IPASGO e o que cada uma grava.
2. **Guias externas (não solicitadas pela plataforma)** — evidência no código: `bulk_upsert_guias_from_json` (`guias_sync_service.py:647`) envia guias autorizadas para `base_guias` e pendentes/negadas para `solicitacoes`; `solicitacao_reconcile_service.py` existe. Quantificar no banco local: `base_guias` IPASGO **sem** `solicitacoes` correspondente; `solicitacoes` sem itens/autorização; regras de casamento atuais (job_id, número de guia, senha, carteirinha+procedimento+data).
3. Campos TISS por entidade (skill §3): registro ANS (`0070`), carteira/validade/CNS, CNES, CBO, conselho/UF/nº, caráter/tipo de atendimento, acidente, tabela TUSS, via/técnica/fator, qtd solicitada × autorizada × executada, datas (cronologia), assinaturas/anexos.
4. Identificadores de guia distintos: senha, nº guia prestador (`0049`), nº guia operadora, principal/referenciada; `agendamentos.numero_guia` (DB-009).
5. **Versão TISS:** última obrigatória como alvo, modelo flexível — versão parametrizada por convênio com vigência; campos opcionais conforme o que a clínica usa (obrigatoriedade validada na geração do XML/lote por perfil de versão, não na digitação); colunas/JSONB de extensão para versões mais novas; XML por *adapter* de versão. Confirmar versão vigente em gov.br/ans (preliminar não verificada: 04.03.00) e a versão que o IPASGO aceita hoje.
6. Profiling de qualidade (nulos, duplicidades, cronologia inválida, TUSS inválido, glosas sem código Tabela 38) e lista de OPs IPASGO de **escrita** no portal (para o aviso da E0.1).
**Entrega:** `diagnostico_F0_TISS.md` (formato do prompt §18), fato × hipótese, achados classificados e priorizados.

### E5 — Desenho e migrations novas (`0125+`; `0124` reservada ao drift)
Menor mudança possível, confirmada pela E4. Candidatas:

| Bloco | Proposta |
|---|---|
| **Origem da solicitação** | `solicitacoes.origem` (`PLATAFORMA` / `EXTERNA_PORTAL` / `IMPORTACAO`) + referência à guia de origem; default `PLATAFORMA` para legado |
| **Itens e autorização** | itens solicitados e resultado por item (autorização parcial; qtd solicitada × autorizada) — reaproveitando estruturas existentes onde houver |
| Identificadores | colunas explícitas senha / guia prestador / guia operadora / principal / referenciada (`ADD COLUMN IF NOT EXISTS` + backfill) |
| Config TISS por convênio | versão TISS/TUSS e política de guia (`INDIVIDUAL/PACIENTE_DIA/SENHA_DIA/PROFISSIONAL_DIA`) com vigência; IPASGO primeiro |
| Domínios | tabelas de referência versionadas (TUSS 22, CBO, conselho, tipo de atendimento, Tabela 38) com seed por script |
| Faturamento | item faturável por sessão, reapresentação sem nova execução, histórico de apresentações/retornos |
| Integridade | FKs/CHECKs `NOT VALID` → saneamento → `VALIDATE`; índices por consulta real |

Cada migration: cabeçalho (objetivo, dependências, rollback), idempotente, `apply_migration_01XX.py`, SQL de validação. Aplicar no local com dados reais e medir antes/depois.
**Referência de design:** o desenho segue o pipeline canônico do §0.2 (entidade lógica → estrutura atual → gap) e respeita as constraints do §0.3 (`agendamento_itens` futuro): nenhuma premissa 1:1 agendamento↔procedimento; colunas legadas permanecem; idempotência por chave de negócio + savepoint.

### E6 — Backend e OPs (IPASGO primeiro)
1. **Guias externas → cadeia completa:** ao consumir resultado de OP (sync/consulta de guia IPASGO), se a guia **não tiver solicitação da plataforma**, criar de forma **idempotente** (chave: convênio + nº guia operadora/senha) a **solicitação** (`origem=EXTERNA_PORTAL`), a **autorização**, os **itens** solicitados/autorizados e o vínculo com `base_guias` (e com `agendamentos` pelas regras atuais de vínculo). Implementado em serviço próprio (ex.: `services/solicitacao_externa_service.py`) chamado por `bulk_upsert_guias_from_json` e reaproveitando `solicitacao_reconcile_service`; reprocessar a mesma guia não duplica (QA_006).
2. **Backfill** histórico: script dedicado (não migration) que cria a cadeia para `base_guias` IPASGO já existentes sem solicitação; executado e validado no local, relatório de contagens; em produção só na E9.
3. Validações pré-faturamento TISS (cronologia, numeração única, TUSS vigente, compatibilidades, valores) e geração/validação de XML por versão (ISO-8859-1, hash MD5, XSD), partindo do que já existe para IPASGO.
4. Worker: só ajuste de parâmetros/payload, com compatibilidade com jobs antigos (QA_017).

### E7 — Frontend
Solicitações com indicação de origem (plataforma × externa), itens e status por item, identificadores de guia distintos, pendências pré-lote TISS. Estados loading/vazio/erro; build ✓.

### E8 — Testes e regressão (banco local com dados reais)
QA_001–QA_020 do prompt + específicos:
- **QA_IPASGO_EXT_01:** guia IPASGO capturada pelo sync sem solicitação → cria solicitação/autorização/itens uma única vez.
- **QA_IPASGO_EXT_02:** reprocessar o mesmo job → nenhuma duplicidade.
- **QA_IPASGO_EXT_03:** guia solicitada pela plataforma → **não** cria solicitação externa (vínculo à existente).
- **QA_IPASGO_EXT_04:** backfill → contagens batem com o diagnóstico da E4.
- **QA_ENV_01:** nenhuma escrita em produção durante os testes locais (conferência de `worker.jobs`/`migrations_log` prod antes/depois).
- OPs IPASGO ponta a ponta no local (leitura livre; escrita no portal com aviso).

### E9 — Release para produção (gate próprio)
Backup/snapshot; diff de schema; aplicar `0043` (registro/no-op), `0124` (no-op validado), `0125+` via script com `migrations_log`; backfill de guias externas; validação pós; rollback testado; `CHANGELOG.md`, `fluxos.md`; deploy backend (Render) → frontend (Vercel).

---

## 3. Riscos

| Risco | Mitigação |
|---|---|
| Ambiente local gravar em produção via `BACKEND_WORKER_URL`/Local_worker/Redis | Isolamento E0.1 + QA_ENV_01 |
| OP de escrita no portal IPASGO a partir do local (efeito real, registrado só no local) | Aviso e execução sob demanda; lista de OPs de escrita (E4) |
| Re-execução de jobs pendentes importados | Marcar como não executáveis no import (E3.3) |
| Credenciais reais em disco local | Banco em `127.0.0.1`, dump fora do git e apagado ao fim, `.env_local` no `.gitignore` |
| `0043` reconstruída divergir do que foi aplicado | Validação "do zero = prod" e "sobre prod = no-op" (E2.5) |
| Duplicidade ao criar solicitações de guias externas | Chave idempotente + QA_IPASGO_EXT_02 |
| Versão TISS errada | Versão parametrizada por convênio; confirmação oficial na E4 |

## 4. Decisões já fechadas

**Fechadas com o PO (rev. 1–4):**
- Produção = `ourddwzetcbdjnbvamgj`; banco local = PostgreSQL 17 em Docker (`localhost:5433`).
- `.env_local` = mesmo padrão do `.env` mudando conexão para banco local (e isolando `BACKEND_API_URL` no `Local_worker` + `REDIS_URL` local; `BACKEND_WORKER_URL` já é `http://localhost:8001` por padrão).
- Import de dados reais **incluindo senhas mantendo criptografia**, com **jobs pendentes/em execução bloqueados no local**.
- Criar a migration faltante `0043` (reconstruída e idempotente).
- Prioridade **IPASGO**, contemplando **guias não solicitadas pela plataforma** (criação idempotente de solicitação, autorização e itens) e versão TISS vigente obrigatória com modelo flexível/retrocompatível.

**Fechadas com o PO (rev. 5, 2026-12-12):**
1. **Storage de anexos no `.env_local`: `USE_SUPABASE_STORAGE=false`** — anexos de teste em disco local (`uploads/`), zero risco de sujar o bucket de produção; flip pontual para `true` apenas se um teste específico precisar ler anexo real.
2. **Escopo do 1º bloco de execução: E0→E3** (base local completa com dados reais), terminando pronto para o diagnóstico F0/E4 (gate seguinte).

---
**Aprovação:** ☑ Plano aprovado (rev. 5) — etapa liberada: **E0→E3** · Data: 2026-12-12 · Responsável: PO (aprovação do plano de execução; E4–E9 seguem com gate próprio)

---

## 5. Registro de execução — bloco E0→E3 (2026-12-13)

> Detalhes completos em `baseline_schema_local.md` (método e evidências),
> `historico_migrations.md` (migration × git × prod × local) e `ambiente_local.md` (uso).

| Etapa | Resultado | Evidência de aceite |
|---|---|---|
| **E0** ✓ | `ENV_FILE` implementado nos 3 services (`backend`/`backend_worker`/`Local_worker`, default `.env` → produção intacta) + `sslmode=prefer` para localhost; `.env_local` gerados por `gerar_env_local.py` (banco `localhost:5433`, `REDIS_URL=` vazia, `USE_SUPABASE_STORAGE=false`, `BACKEND_API_URL` local no `Local_worker`); `.gitignore` × 3; branch `feat/padronizacao-tiss` nos 4 repos | `.env_local` gitignored; nenhuma variável de prod sobrescrita |
| **E1** ✓ | `docker-compose.db-local.yml` + `Dockerfile.db-local` (PostgreSQL **17.12** + pg_cron via PGDG) em `127.0.0.1:5433`, volume nomeado; stubs `00_supabase_stubs.sql` (roles, auth/storage, pgcrypto/uuid-ossp) | container healthy; `SELECT version()` = 17.12 |
| **E2** ✓ | Cadeia **0001→0123 completa** via runner `apply_all_migrations.py` (130 arquivos registrados). **Método ampliado**: além da `0043` (3 seções: `status_guia`, `public.logs`, `data_solicitacao`), outras **4 âncoras reconstruídas por evidência** (`0073b` worker.convenios 101, `0077b` users 14/15, `0084b` convenios 100, `0100b` relatorios_clinicos) + BOM UTF-8 removido da 0101. **0124_reconcilia_drift_producao** reconcilia todo o drift do diff (colunas, índices `ix_*`/`uq_*`, trigger `trg_agendamento_acorda_guia`, corpos de 3 funções byte-exatos de prod, defaults/nullability/tipos) | `diff_schema_local_prod.py`: **schemas idênticos** exceto whitelist documentada (N2); **0124 = no-op comprovado** sobre cópia real do schema de prod (`validate_noop_prod_copy.py`, pg_dump antes/depois byte-idêntico) |
| **E3** ✓ | Import real via `import_prod_dump.py`: dump `--data-only` read-only (public+worker, sem `migrations_log` — histórico local de 130 preservado), senha via arquivo base64 no container (nunca em argv/logs), carga com `session_replication_role=replica`, jobs herdados não-terminais → `cancelled`+auditoria (prod tinha **0** pendentes no snapshot: success 4189 / error 25), `mfa_code` zerado, `cron_configs` desativada | **66 tabelas × 0 divergências de contagem; 0 FKs violadas; 0 jobs executáveis; Fernet OK sem exibir valor**; volumes: faturamento_lotes 101.532, worker.logs 88.614, agendamentos 20.728, base_guias 10.465, solicitacoes 7.368 |
| **QA_ENV_01** ✓ | Produção conferida antes/depois | `migrations_log` prod: 108 registros (idêntico); jobs por status idênticos; 0 não-terminais |

**Achados para o F0/E4 (inputs herdados desta execução):**
1. **`public.users_id_seq` atrasada em PRODUÇÃO**: `last_value=21` < `max(users.id)=99` (7 usuários com ids explícitos esparsos) — `INSERT` sem id colidiria; ajustada apenas localmente (setval 99). Classificar como DATA_INTEGRITY no diagnóstico.
2. **Migrations em disco nunca registradas na `migrations_log` de prod** (16: 0028, 0085–0095, 0101, 0107, 0108, 0112) — aplicadas fora do padrão; efeitos confirmados no catálogo (0124 cobre o drift).
3. **Arquivos editados pós-apply** divergem do comportamento real de prod (3 funções de trigger, FKs de `procedimentos`, defaults) — o catálogo de prod é a fonte de verdade; alinhamento oficial é decisão da E5.
4. `procedimentos` FKs `ON DELETE SET NULL` (arquivo) vs FK simples (prod) — whitelist do diff; decidir ação na E5.

### E4/F0 — Discovery TISS (2026-12-13) — ENTREGUE ✓

**Entrega:** `diagnostico_F0_TISS.md` (formato §18, 16 seções, fato × hipótese), profiling reproduzível via `backend/scripts/local_db/profiling_f0_tiss.py`.

| Achado central | Número | Classificação |
|---|---|---|
| Guias externas IPASGO sem cadeia solicitação/autorização/itens | **5.992 de 7.504 (79,9%)** | MODEL_GAP/BUSINESS_RULE_GAP — P0 |
| Versão TISS: IPASGO valida 3.05.00; vigente obrigatória **4.03.00** desde 01/07/2026 | sem parametrização por convênio | INTEGRATION_GAP — P0 |
| `registro_ans` ausente em 100% dos convênios em uso; CNES/CBO do executante em 2/30 `user_convenios`; carteirinhas sem CNS/validade | — | DATA_INTEGRITY — P1 |
| Cronologia inválida (autorização < solicitação) | **3.260 guias (43%)** | DATA_INTEGRITY — P1 |
| `sessoes_realizadas` zerada em 100% das guias (execução real = agendamentos vinculados); 934 saldos divergentes; `protocolo_itens.agendamento_id` 0/627 | — | MODEL_GAP — P2 |
| Multi-procedimento raro (33 senhas/40 guias/106 sessões compostas, ~0,5%) → **item-first permanece; headers opcionais** | — | valida desenho §0.2 |
| Glosa sem código Tabela 38 (`justificativas_glosa` texto livre) | — | MODEL_GAP — P2 |
| DB-009 confirmado: 72 órfãos de `numero_guia`; 61 fora da janela de validade | — | DATA_INTEGRITY — P1 |
| DB-001 (FKs sem índice) **RESOLVIDO** (0 hoje) | — | alerta do prompt mestre desatualizado |

**Solução recomendada (§8 do diagnóstico)**: cadeia idempotente p/ guias externas + `config_tiss_convenio` (P0); campos obrigatórios XML + saneamento de cronologia (P1); execução por view derivada, headers opcionais, Tabela 38 (P2); `agendamento_itens` fase própria (P3). Migrations 0125–0128 mapeadas (§13). **Próximo gate: aprovação da E5.**

### E5 — Desenho final + migrations 0125–0129 (2026-12-13) — EXECUTADA ✓ (gate liberado pelo PO)

**Migrations aplicadas localmente** (runner, idempotência confirmada: re-execução = 135 puladas; `migrations_log` = 135):

| Migration | Conteúdo | Validação local (dados reais) |
|---|---|---|
| `0125_tiss_origem_config_convenio.sql` | `solicitacoes.origem` (PLATAFORMA/EXTERNA_PORTAL/IMPORTACAO, CHECK+default PLATAFORMA) com backfill no migration; índice; `config_tiss_convenio` (versão TISS/TUSS, política de guia, vigência, opcoes JSONB) + seed IPASGO `3.05.00`/SENHA_DIA | origem: **EXTERNA_PORTAL 5.179 · PLATAFORMA 2.189** (7.368 total); config: 1 linha IPASGO vigente |
| `0126_tiss_dominios_tabela38_cbo.sql` | `tabela38_glosas` (domínio, 9 seeds fiéis da skill: 1001…3001) + `justificativas_glosa.codigo_tabela38` FK SET NULL + `cbo_ocupacoes` (estrutura; seed via script E6) | 9 códigos; coluna FK válida (nasce vazia) |
| `0127_tiss_carteirinha_cronologia.sql` | `carteirinhas.cns` + `validade_carteirinha` (nullable); 4 CHECKs de cronologia (solicitação ≤ autorização ≤ validade) em `base_guias`/`solicitacoes` — **NOT VALID** (protege linhas novas sem tocar as 3.260 históricas; saneamento+VALIDATE = E8/E9) | 4 constraints `convalidated=false` confirmadas |
| `0128_tiss_headers_pipeline.sql` | Headers do pipeline §0.2 como **enriquecimento opcional**: `solicitacao_pedidos`/`autorizacoes` (status inclui NEGADA, 1:0..1 por pedido)/`guias` (documento, senha única por convênio) + 5 FKs nullable nas linhas (`solicitacoes.pedido_id/autorizacao_id`, `base_guias.autorizacao_id/guia_documento_id`, `faturamento_lotes.guia_documento_id`) + **view `execucoes_por_guia`** (fonte de leitura única de execução) | estruturas vazias (população = serviço E6); view reproduz o F0: **3.724** guias IPASGO com execução (E-07/C5) |
| `0129_normaliza_fk_procedimentos.sql` | FKs de `procedimentos` normalizadas à forma de PRODUÇÃO (plain, sem ON DELETE) — fecha a decisão P-10/§16.3 e remove o item da whitelist do diff | FKs = `FOREIGN KEY ... REFERENCES` sem ação (= catálogo de prod) |

**Decisões de desenho fechadas na E5** (registradas): (1) modelo **item-first permanece** como fonte operacional (99,5% com 1 procedimento — E-04); headers são âncoras opcionais preenchidas pelo serviço idempotente da E6 (novas guias) e por backfill dedicado (E6.2); (2) `sessoes_realizadas` **congelado** — execução = view `execucoes_por_guia` (leitura derivada de agendamentos válidos × apresentações); (3) catálogo de produção = fonte de verdade para FKs de `procedimentos` (0129); (4) versão TISS por vigência (nunca sobrescreve; 4.03.00 entrará como vigência nova quando um convênio exigir); (5) `agendamento_itens` fora da E5 — constraints do §0.3 respeitadas (nenhum FK 1:1 agendamento↔procedimento).

**Correção colateral**: `import_prod_dump.py` não apaga mais a `migrations_log` local no TRUNCATE (bug encontrado ao reaplicar: o dump a exclui por design e o log local foi zerado; reconstruído com os 130 registros e o TRUNCATE agora a preserva para futuras re-importações).

**Diff pós-E5** (`diff_schema_local_prod.py`): **exit 0** — schemas idênticos exceto whitelist (4 itens, sem as FKs de procedimentos) + **65 novidades E5 listadas como "pendentes de aplicação na produção (E9)"** (conjuntos `E5_*` no script: esvaziar quando a E9 aplicar).

**Próximo gate: E6** — backend e OPs: `solicitacao_externa_service` (cadeia idempotente para guias externas chamado por `bulk_upsert_guias_from_json`), backfill histórico (5.992), validações pré-faturamento por versão, adapter XML 4.03.00, preenchimento de `protocolo_itens.agendamento_id`.

### E6 — Backend e OPs TISS (2026-12-13) — EXECUTADA ✓ (baixa dada pelo fluxo: "prosseguir com próximo gate e dar baixa ao concluir")

**Entregas (arquivos):**

| Item | Arquivo | Conteúdo |
|---|---|---|
| E6.1 Cadeia idempotente | `services/solicitacao_externa_service.py` | `garantir_cadeia_tiss()` — get-or-create por chave de negócio (documento por senha×convênio, pedido por guia×convênio, autorização 1:0..1 por pedido, `solicitacoes.origem=EXTERNA_PORTAL` só quando não há da plataforma); savepoint por guia, erro NUNCA derruba o job; saneamento de cronologia nos mesmos writes |
| E6.2 Integração runtime | `services/guias_sync_service.py` | Chamada no loop de autorizadas de `bulk_upsert_guias_from_json` (após upsert, guia sem `autorizacao_id`); **sanitização `datas_saneadas_val` no record** (ver achado abaixo) |
| E6.3 Backfill | `scripts/backfill_cadeia_externa.py` | Fases `dados` (registro_ans IPASGO=424188 + 10 CBOs), `saneamento` (3.260 base_guias + 1.813 solicitacoes), `cadeia` (**7.504/7.504 ok, 0 falhas**; QA_EXT_02 interno de idempotência); proteção N9 (aborta fora de localhost) |
| E6.4 Validações pré-lote | `services/validacoes_pre_faturamento.py` | Checklist V1–V9 (versão vigente, registro ANS, CNES, profissionais/área, cronologia, senha, beneficiário, TUSS numérico, centro de custo 4.03.00) — read-only, `{apto, validacoes, resumo}` |
| E6.5 XML por versão | `services/xml_tiss_service.py` | Adapter por `config_tiss_convenio`: 3.05.00 → gerador provado (`scripts/gerar_xml_tiss_lote.py` via importlib, fonte única/DRY) + XSD local; registro ANS do banco (fallback constante); CNES de `user_convenios` |
| E6.6 Rotas | `routes/tiss.py` (+ registro em `main.py`) | `GET /api/tiss/config` (vigências, scoping por convênios do usuário), `PUT /api/tiss/config` (admin; upsert de vigência — nunca sobrescreve histórico), `GET /api/tiss/lote/{n}/validar`, `POST /api/tiss/lote/{n}/xml` (?forcar= diagnóstico) |
| E6.6 Conciliação protocolo | verificação | `conciliar_itens_protocolo` (`routes/protocolo.py:747`) já vincula `agendamento_id`; execução escopada no lote 94651: success, 0 pendências para o user do lote; cobertura histórica conv 6: 13,1% dos itens faturados (restante = decisão E7/E8 de vincular execuções retroativas) |
| E6.7 QA | `scripts/qa_e6_tiss.py` | 4 fases re-executáveis na E8: `analise`, `sync`, `nova-guia`, `rotas` |

**QA local (dados reais, banco 127.0.0.1:5433):**

- **Regressão capturada e corrigida (achado central da E6):** o payload real do portal traz `data_solicitacao` = dia da CAPTURA > `data_autorizacao` (28/42 itens do job 31718) — com o CHECK 0127 ativo o consumo real foi **quarentenado** (`chk_base_guias_cronologia`, worker.logs 13:50:57). Correção: `datas_saneadas_val` (sol := min(sol, aut)) aplicada no **record** do sync — protege INSERT e UPDATE de `base_guias` e `solicitacoes` para todos os convênios. Reprocesso do job 31718 após o fix: 22 updates, **0 violações, 0 duplicações** (QA_IPASGO_EXT_02 via caminho real).
- **QA_IPASGO_EXT_01/03 (nova-guia):** âncoras zeradas → reprocesso religa aos **mesmos ids** (aut/doc), nada duplicado.
- **XML lote 94651** via `POST /api/tiss/lote/94651/xml`: 7 partes, 649 guias, **XSD 3.05.00 OK em 7/7**; checklist V1–V8 OK (única reprovação V3 CNES — decisão aberta D2 do PO: preencher `user_convenios.cnes`).
- **Cadeia final conv 6:** 7.504 guias, **0 autorizações órfãs, 0 documentos órfãos, 0 pedidos sem autorização**.
- **Suíte pytest:** **332 passed, 1 skipped** (skip = fixture job 19152 existe só em prod, agora `pytest.skip` explícito). Testes atualizados para o pipeline E6.1: `test_ipasgo_anexos_guia` (colunas novas no mock), `test_ipasgo_historico_observacoes` (autorizada externa ganha `solicitacoes` com `origem=EXTERNA_PORTAL` e SEM `historico_observacoes`).
- Frontend não tocado na E6 (sem `vite build` pendente); worker: nenhum ajuste necessário (payload OP11 inalterado).

**Baixa do gate E6** concedida conforme instrução do PO.

### E7 — Frontend e Contratos Complementares TISS (2026-12-13) — EXECUTADA ✓

| Módulo / Tela | Entrega |
|---|---|
| `BaseGuias.jsx` + `routes/guias.py` | Badge de origem TISS (`PLATAFORMA` / `EXTERNA_PORTAL` / `IMPORTACAO`) e filtro `Origem TISS` **nas duas abas** (`Solicitações` e `Guias` — cobrindo 100% das 7.504 guias IPASGO: `6.862` externas + `642` plataforma); filtro `Nº Guia Operadora` e `Nº Guia Prestador` em ambas as abas; identificadores distintos visíveis (Operadora, Prestador quando distinto, Principal/Referenciada e tooltip completo com Senha); badge `Parcial` e cores semânticas de status por item; estados explícitos de `loading`, `vazio` e `erro` com retry |
| `TissChecklistPanel.jsx` + `LoteItens.jsx` + `GestaoLotes.jsx` | Painel reutilizável de **Checklist Pré-Lote TISS (`V1`–`V9`)** integrado na tela real de itens do lote (`LoteItens.jsx`) + atalho direto `TISS / XML` e badge de versão vigente (`TISS 3.05.00 · SENHA_DIA`) em `GestaoLotes.jsx`; diagnóstico de pendências de anexo (`pendencias_anexo`) com botão de filtro rápido `Filtrar sem anexo`; override opcional de CNES; geração de XML TISS com hash MD5 e status XSD |
| `GestaoConvenios.jsx` + `routes/convenios.py` | Nova aba **`Padrão TISS / ANS`**: edição inline de `Registro ANS` por convênio (`D1`), configuração de `Versão TISS` (`3.05.00` / `4.03.00`), `Versão TUSS`, `Política de Guia`, `Início da Vigência` e `Centro de Custo` (`opcoes.centro_custo`, obrigatório em `4.03.00`), com exibição do histórico completo de vigências (sem sobrescrever histórico) + atalho por convênio na aba de mapeamento |
| `Credenciais.jsx` + `routes/convenios.py` (`/credentials`) | Captura na UI (`D2`) dos dados TISS do prestador executante em `user_convenios`: `CNES` (7 dígitos), `CBO` (com sugestões do domínio `/api/tiss/cbo`), `Conselho`, `Nº no Conselho`, `UF` e `Nome Responsável Executante`, além de coluna `CNES / Executante TISS` sinalizando pendências |
| `Carteirinhas.jsx` + `EditCarteirinhaModal.jsx` + `routes/carteirinhas.py` | Captura gradual (`D5`) de `CNS` (validação 15 dígitos) e `Validade da Carteirinha` na criação, edição e listagem |
| `RecursoGlosa.jsx` + `routes/recurso_glosa.py` + `routes/tiss.py` | Vínculo opcional do catálogo de justificativas ao domínio ANS **Tabela 38** (`GET /api/tiss/tabela38`, `justificativas_glosa.codigo_tabela38`) e exibição do badge `Tab.38 #código` nos itens glosados (`P-07`) |
| Build Frontend | `vite build` ✓ (`1.938` módulos transformados, `0` erros) |

### E8 — Testes, Saneamento e Regressão Formal (2026-12-13) — EXECUTADA ✓

- **Relatório completo:** `docs/padronizacao_TISS/relatorio_QA_E8_TISS.md` · **Script reproduzível:** `ENV_FILE=.env_local python backend/scripts/qa_e8_tiss.py`.
- **Resultado QA E8:** **`31/31 PASS`** (`QA_001`–`QA_020`, `QA_IPASGO_EXT_01`–`04`, `QA_F0_CRON_01`, `QA_F0_XML_01/02`, `QA_F0_ORFAOS_01`, `QA_F0_EXEC_01`, `QA_F0_ANEXO_01`, `QA_E7_CONTRATOS`).
- **Saneamento e constraints (`0127`):** `0` cronologias invertidas em `base_guias` e `solicitacoes`; `4/4` constraints `VALIDATE`d (`convalidated=true`) no banco local.
- **Correção de portabilidade capturada na E8:** `services/xml_tiss_service.py` desacoplado do caminho Windows hardcoded `C:\dev\Facil.Saude.FacTiss\...` (que causaria HTTP 500 no Render/Linux), passando a resolver `TISS_XSD_3_05_00` → `backend/resources/xsd/...` → FacTiss local, com fallback seguro de validação de XML bem-formado + hash MD5 quando o XSD externo não está presente no host.
- **Suíte automatizada:** `pytest tests` → **`336 passed, 1 skipped, 0 failed`** (novos testes em `backend/tests/test_tiss_e7_e8.py`).
- **Isolamento (`QA_ENV_01`):** `0` conexões TCP estabelecidas na porta `:6543` (produção 100% intocada).

**Próximo gate: E9 (Release para Produção)** — runbook consolidado em `relatorio_QA_E8_TISS.md` §3, aguardando aprovação expressa do PO.

### E9 — Aplicação das Migrations, Saneamento e Backfill em Produção (2026-12-14) — EXECUTADA ✓

- **Snapshot pré-release**: backup de schema (`188 KB`) e dados do schema `public` (`36,9 MB`, incluindo `migrations_log`) gerado antes de qualquer escrita.
- **Sequence `public.users_id_seq`**: realinhada de `21` para `99` (`max(users.id)`).
- **Migrations aplicadas e registradas em `public.migrations_log` (`108` → `117`) via `scripts/apply_migration_e9_tiss_prod.py`**: `0043`, `0124`, `0125`, `0125b` (reconciliação de defaults/CHECKs quando `create_all` pre-cria tabelas), `0126`, `0127`, `0128`, `0129` e `0130` (índices `ix_*` do ORM).
- **Backfill e saneamento em produção (`scripts/backfill_cadeia_externa.py --fase todas --apply --confirm-prod-e9`)**:
  - `convenios.registro_ans = '424188'` (IPASGO) + `10` CBOs + `9` motivos ANS Tabela 38;
  - `3.260` `base_guias` + `1.814` `solicitacoes` com cronologia saneada (`0` violações restantes);
  - `7.504/7.504` guias IPASGO com cadeia TISS completa (`7.412` pedidos/autorizações/documentos, `0` órfãs);
  - `4/4` constraints `0127` marcadas `VALIDATED` (`convalidated=true`).
- **Validação pós-E9 (`diff_schema_local_prod.py` com conjuntos `E5_*` vazios)**: **`exit 0`** — identidade 100% entre o schema local e o schema de produção.

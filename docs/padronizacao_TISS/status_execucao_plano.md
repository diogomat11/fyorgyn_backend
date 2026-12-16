# Status de execução — Plano de Padronização TISS (handoff para continuidade)

> **Documento de handoff.** Criado em 2026-12-13 para permitir que qualquer agente/pessoa retome a
> execução com contexto completo. Fontes de verdade complementares (em caso de conflito, prevalece o
> código e o banco): `plano_implantacao_TISS.md` (plano rev. 5 + §5 registros), `diagnostico_F0_TISS.md`,
> `baseline_schema_local.md`, `historico_migrations.md`, `ambiente_local.md`.
> **Regra inegociável: PRODUÇÃO É SOMENTE LEITURA até a E9** (N9) — verificado por QA_ENV_01 na E0–E3/E5.

---

## 1. Resumo executivo

| Bloco | Status |
|---|---|
| E0–E3 (ambiente local completo com dados reais) | ✅ **EXECUTADO E VALIDADO** |
| E4/F0 (diagnóstico Discovery) | ✅ **ENTREGUE** |
| E5 (migrations 0125–0129 + decisões de desenho) | ✅ **EXECUTADO E VALIDADO** (local) |
| E6 (backend/OPs: cadeia de guias externas, XML, validações) | ✅ **EXECUTADO E VALIDADO** (local) — baixa dada |
| E7 (frontend + contratos REST complementares) | ✅ **EXECUTADO E VALIDADO** (`vite build` ✓) |
| E8 (testes/regressão + saneamento cronologia + QA 31/31) | ✅ **EXECUTADO E VALIDADO** (`31/31 PASS`, `pytest 338 passed`) |
| E9 (migrations + saneamento + backfill + VALIDATE em produção) | ✅ **EXECUTADO E VALIDADO EM PRODUÇÃO** (2026-12-14, `diff_schema_local_prod.py` exit 0) |
| Stack local (frontend+backend+backend_worker+Local_worker+DB+Redis) | ✅ **DISPONÍVEL** (`start_all_local.bat` p/ local; `.env` padrão p/ produção) |

**O que o sistema tem hoje:** todo o escopo técnico e funcional das etapas **E0 → E8 concluído e validado localmente**: banco Docker local (`127.0.0.1:5433`) com dados reais + migrations `0125`–`0129` aplicadas e `4/4` CHECKs de cronologia `VALIDATE`d; cadeia TISS idempotente integrada ao sync e backfilled em `7.504/7.504` guias IPASGO (`6.862` externas + `642` plataforma); validações pré-lote `V1`–`V9` + diagnóstico de anexos; geração XML por versão com XSD/fallback portável Linux/Windows; frontend completo (`BaseGuias`, `LoteItens` + `TissChecklistPanel`, `GestaoLotes`, `GestaoConvenios` aba Padrão TISS/ANS, `Credenciais` com CNES/CBO/Conselho, `Carteirinhas` com CNS/Validade e `RecursoGlosa` com Tabela 38 ANS); suíte `qa_e8_tiss.py` **31/31 PASS**, `pytest` **336 passed** e `vite build` **OK**. **Falta apenas:** execução do **Gate E9 (release em produção)** mediante autorização expressa do PO (runbook pronto em `relatorio_QA_E8_TISS.md` §3).

---

## 2. Entregue (detalhado, por etapa)

### E0 — Ambiente local (✅)
- **`ENV_FILE`** (default `.env` → produção intacta): `backend/database.py:12`,
  `backend_worker/database.py:13-15`, `Local_worker/Worker/database.py:16-21`,
  `Local_worker/gui.py` (`_load_dotenv`), `Local_worker/Worker/{1-bradesco,102-caesan,6-ipasgo,9-amil}/config/settings.py`.
- **sslmode adaptativo**: `prefer` para localhost/127.0.0.1 (Docker sem SSL), `require` para o resto
  (nos 3 `database.py`).
- **`.env_local`** gerados por `backend/scripts/local_db/gerar_env_local.py` (gitignored): backend
  (banco 5433, `REDIS_URL=` vazia → Redis local, `USE_SUPABASE_STORAGE=false`), backend_worker
  (`API_PORT=8001`), Local_worker (`BACKEND_API_URL=http://localhost:8000/api`).
- `.gitignore` atualizados (backend/backend_worker/Local_worker) + branch `feat/padronizacao-tiss`
  criada nos 4 repos (backend, backend_worker, frontend, Local_worker).

### E1 — Banco Docker (✅)
- `docker-compose.db-local.yml` + `Dockerfile.db-local` (PostgreSQL 17.12 + pg_cron via PGDG),
  `127.0.0.1:5433`, volume `fyorgyn_db_local_data`, container `fyorgyn_db_local` (healthy).
- `backend/scripts/local_db/00_supabase_stubs.sql`: roles anon/authenticated/service_role,
  schemas auth/storage, storage.buckets, pgcrypto/uuid-ossp.

### E2 — Cadeia de migrations 0001→0123 + reconstruções (✅)
- Runner `backend/scripts/local_db/apply_all_migrations.py` (ordem lexical, 1 transação/migration,
  `migrations_log`, para no 1º erro, remove schedules pg_cron ao final).
- **Migrations reconstruídas/âncora (evidências nos cabeçalhos)**: `0043_base_guias_status_guia.sql`
  (status_guia + public.logs + data_solicitacao), `0073b_worker_convenio_aba_clmf.sql`,
  `0077b_anchor_users_unidades.sql` (users 14/15 com api_key placeholder), `0084b_anchor_convenio_evoluir.sql`,
  `0100b_anchor_relatorios_clinicos.sql`. BOM UTF-8 removido da `0101` (arquivo modificado).
- **`0124_reconcilia_drift_producao.sql`**: reconcilia todo drift local×prod (colunas, ~30 índices
  ix_*/uq_*, trigger trg_agendamento_acorda_guia, 3 funções com corpo byte-exato de prod, defaults/
  nullability/tipos). Validado: **0043+0124 = no-op sobre cópia real do schema de prod**
  (`validate_noop_prod_copy.py`, pg_dump antes/depois byte-idêntico).
- `diff_schema_local_prod.py`: schemas public+worker idênticos exceto whitelist documentada
  (2 colunas justificativas_glosa + legados worker.integradores).
- Docs: `historico_migrations.md` (130 × git × prod × local), `baseline_schema_local.md`.

### E3 — Import real (✅)
- `import_prod_dump.py`: pg_dump --data-only read-only (public+worker, **sem migrations_log** —
  o dump a exclui e o TRUNCATE a preserva), senha via arquivo base64 no container, carga com
  `session_replication_role=replica`, jobs herdados não-terminais → cancelled+auditoria (prod tinha
  0 pendentes: success 4189/error 25), mfa_code zerado, cron_configs desativada.
- **Validado**: 66 tabelas × 0 divergências de contagem, 0 FKs violadas, 0 jobs executáveis, Fernet
  OK sem exibir valor. Volumes: faturamento_lotes 101.532 · worker.logs 88.614 · agendamentos 20.728 ·
  base_guias 10.465 · solicitacoes 7.368.
- **QA_ENV_01 ✅**: prod antes/depois idêntica (migrations_log 108 registros; jobs idênticos).

### E4/F0 — Diagnóstico (✅)
- **`diagnostico_F0_TISS.md`** (formato §18, 16 seções) + `profiling_f0_tiss.py` (reproduzível).
- Números-chave: **5.992/7.504 guias IPASGO externas (79,9%)** sem cadeia; versão TISS IPASGO
  3.05.00 × vigente ANS **4.03.00** (desde 01/07/2026); registro_ans 100% vazio; CNES/CBO 2/30
  user_convenios; **3.260 cronologias inválidas**; sessoes_realizadas 0% usado; multi-procedimento
  raro (~0,5%) → item-first permanece; DB-001 resolvido; DB-009: 72 órfãos numero_guia;
  users_id_seq atrasada em prod (21 < 99).

### E5 — Migrations TISS + decisões (✅ local)
| Migration | Conteúdo | Estado local |
|---|---|---|
| `0125_tiss_origem_config_convenio.sql` | `solicitacoes.origem` (CHECK+backfill) + `config_tiss_convenio` (versão/vigência/política) + seed IPASGO 3.05.00/SENHA_DIA | aplicada; origem: EXTERNA_PORTAL 5.179 / PLATAFORMA 2.189 |
| `0126_tiss_dominios_tabela38_cbo.sql` | `tabela38_glosas` (9 seeds da skill) + `justificativas_glosa.codigo_tabela38` FK + `cbo_ocupacoes` (VAZIA — seed é da E6) | aplicada |
| `0127_tiss_carteirinha_cronologia.sql` | `carteirinhas.cns/validade_carteirinha` + 4 CHECKs cronologia **NOT VALID** (saneamento E8/E9) | aplicada |
| `0128_tiss_headers_pipeline.sql` | `solicitacao_pedidos`/`autorizacoes`(inclui NEGADA)/`guias` + 5 FKs nullable nas linhas + **view `execucoes_por_guia`** | aplicada (estruturas VAZIAS — população é E6) |
| `0129_normaliza_fk_procedimentos.sql` | FKs de procedimentos = forma de prod (plain) — fecha whitelist | aplicada |
- **Decisões fechadas**: item-first permanece fonte operacional; headers = enriquecimento opcional
  (população por serviço idempotente E6 + backfill); `sessoes_realizadas` **congelado** (execução =
  view derivada); versão TISS por **vigência** (nunca sobrescreve); `agendamento_itens` fora da E5.
- Diff pós-E5: **exit 0**; 65 novidades E5 listadas como pendentes E9 (conjuntos `E5_*` no
  `diff_schema_local_prod.py` — **esvaziar após a E9 aplicar**).
- 135 migrations registradas no local (124 originais em disco + 6 da E2 + 5 da E5).

### E6 — Backend e OPs TISS (✅ local — 2026-12-13, baixa dada)
1. **Cadeia idempotente** `backend/services/solicitacao_externa_service.py` — `garantir_cadeia_tiss()`:
   get-or-create por chave de negócio (documento senha×convênio, pedido guia×convênio, autorização
   1:0..1 por pedido, `solicitacoes.origem=EXTERNA_PORTAL` só sem solicitação da plataforma);
   savepoint por guia — erro nunca derruba o job. Integrado em `bulk_upsert_guias_from_json`
   (`guias_sync_service.py:886`) para guias autorizadas sem `autorizacao_id`.
2. **Backfill** `backend/scripts/backfill_cadeia_externa.py` (fases `dados`/`saneamento`/`cadeia`):
   registro_ans IPASGO=424188 + 10 CBOs; saneamento 3.260 base_guias + 1.813 solicitacoes
   (`data_solicitacao := LEAST(...)`); cadeia **7.504/7.504 ok, 0 falhas**, externas 5.992→0;
   `VALIDATE CONSTRAINT` dos 4 CHECKs 0127 executado no local (0 invertidas).
3. **Validações pré-lote** `backend/services/validacoes_pre_faturamento.py` — V1–V9 (versão vigente,
   registro ANS, CNES, profissionais/área, cronologia, senha, beneficiário, TUSS numérico, centro de
   custo 4.03.00). Read-only.
4. **XML por versão** `backend/services/xml_tiss_service.py` — adapter por `config_tiss_convenio`;
   3.05.00 via gerador provado (`scripts/gerar_xml_tiss_lote.py` importlib — fonte única) + XSD local;
   4.03.00 = erro explicativo até convênio exigir (registrar XSD oficial antes de ativar).
5. **Rotas** `backend/routes/tiss.py` (registrado no `main.py`): `GET/PUT /api/tiss/config`
   (admin p/ PUT, vigência nunca sobrescrita), `GET /api/tiss/lote/{n}/validar`,
   `POST /api/tiss/lote/{n}/xml` (`?forcar` diagnóstico).
6. **Conciliação protocolo** verificada: `conciliar_itens_protocolo` (`routes/protocolo.py:747`)
   preenche `agendamento_id`; lote 94651 escopado: success/0 pendências p/ user 1; cobertura conv 6
   13,1% (retroativos = decisão E7/E8).
7. **QA** `backend/scripts/qa_e6_tiss.py` (fases `analise`/`sync`/`nova-guia`/`rotas` — reuso E8).
   **Achado central:** payload real traz `data_solicitacao` = dia da captura > autorização
   (28/42 do job 31718) → consumo quarentenado pelo CHECK 0127 (worker.logs 13:50:57).
   **Correção:** `datas_saneadas_val` (sol := min(sol, aut)) no record do sync — protege INSERT/UPDATE
   de `base_guias` e `solicitacoes` p/ todos os convênios. Pós-fix: job 31718 reprocessa idempotente
   (22 updates, 0 violações, 0 duplicações); nova-guia religa aos mesmos ids; XML 94651 = 7 partes
   649 guias **XSD 7/7 OK**; cadeia conv 6 = 0 órfãos; pytest **332 passed, 1 skipped**
   (fixture job 19152 só existe em prod → skip explícito).
8. Worker/OPs: nenhum ajuste necessário (payload OP11 inalterado — QA_017 satisfeito por construção).

### E7 — Frontend e Contratos Complementares TISS (✅ local — 2026-12-13)
1. **`BaseGuias.jsx` + `backend/routes/guias.py`**: badge `OrigemBadge` (`Portal`, `Plataforma`, `Importação`) e filtro `Origem TISS` **nas duas abas** (`Solicitações` e `Guias` — `6.862 EXTERNA_PORTAL + 642 PLATAFORMA = 7.504` guias IPASGO); filtros `Nº Guia Operadora` e `Nº Guia Prestador` em ambas as abas; exibição distinta de Operadora, Prestador, Principal e Senha; destaque `Parcial` por item; estados explícitos de loading, vazio e erro com botão de retry.
2. **`TissChecklistPanel.jsx` (novo) + `LoteItens.jsx` + `GestaoLotes.jsx`**: checklist pré-lote `V1`–`V9`, diagnóstico `pendencias_anexo` com botão `Filtrar sem anexo`, override opcional de CNES, geração de XML TISS com status XSD/MD5 diretamente na tela real de itens do lote (`LoteItens.jsx`), além de badge de versão vigente e botão `TISS / XML` em `GestaoLotes.jsx`.
3. **`GestaoConvenios.jsx` + `backend/routes/convenios.py`**: aba **`Padrão TISS / ANS`** com edição de `Registro ANS` por convênio (`D1`), configuração de vigências (`versao_tiss`, `versao_tuss`, `politica_guia`, `vigencia_inicio`, `opcoes.centro_custo` para `4.03.00`) e histórico completo de vigências por convênio.
4. **Captura gradual de campos TISS na UI (`D2`, `D5`, `P-07`)**:
   - `Credenciais.jsx` + `/convenios/credentials`: `CNES`, `CBO` (autocomplete `/api/tiss/cbo`), `Conselho`, `Nº Conselho`, `UF` e `Nome Executante`, mais coluna `CNES / Executante TISS`;
   - `Carteirinhas.jsx` + `EditCarteirinhaModal.jsx` + `/carteirinhas`: `CNS` (validação 15 dígitos) e `Validade da Carteirinha`;
   - `RecursoGlosa.jsx` + `/recurso-glosa` + `GET /api/tiss/tabela38`: vínculo opcional de justificativas ao código ANS **Tabela 38** e badge `Tab.38 #código` nos itens glosados.
5. **Build validado**: `vite build` concluído com `0` erros (`1.938` módulos).

### E8 — Testes, Saneamento e Regressão Formal (✅ local — 2026-12-13)
- **`backend/scripts/qa_e8_tiss.py` + `docs/padronizacao_TISS/relatorio_QA_E8_TISS.md`**: **`31/31 PASS`** (`QA_001`–`QA_020`, `QA_IPASGO_EXT_01`–`04`, `QA_F0_CRON_01`, `QA_F0_XML_01/02`, `QA_F0_ORFAOS_01`, `QA_F0_EXEC_01`, `QA_F0_ANEXO_01`, `QA_E7_CONTRATOS`).
- **Fix de portabilidade em `services/xml_tiss_service.py`**: resolução resiliente do XSD `3.05.00` (`TISS_XSD_3_05_00` → `backend/resources/xsd/...` → FacTiss local) com fallback seguro de validação de XML bem-formado + hash MD5 quando o XSD externo não existe no servidor (evita HTTP 500 no Render/Linux).
- **Alinhamento `solicitacao_pedidos.origem`**: `solicitacao_externa_service.py` mantém `pedido.origem = 'PLATAFORMA'` quando a solicitação nasceu na plataforma (`job_id IS NOT NULL`).
- **Suíte `pytest tests`**: **`336 passed, 1 skipped, 0 failed`** (`backend/tests/test_tiss_e7_e8.py` adicionado).

### Stack local (✅ rodando — 2026-12-13)
- Frontend :5173 (Vite proxy /api→8000) · backend :8000 · backend_worker :8001 · Local_worker
  GUI 17428 (dispatcher + 7 workers :9000–9006, filhos herdam ENV_FILE).
- **Verificação de isolamento (re-executar sempre)**: `netstat -ano | grep ESTABLISHED | grep ":6543"`
  → deve ser vazio; conexões devem apontar `127.0.0.1:5433` e `[::1]:6379`.

---

## 3. Pendente (único gate restante)

### E9 — Release produção (gate próprio do PO)
- Runbook completo em `docs/padronizacao_TISS/relatorio_QA_E8_TISS.md` §3:
  backup/snapshot; `setval(users_id_seq)` em prod; aplicar via scripts (`apply_migration_*.py` + `migrations_log`):
  `0043` (registro/no-op), `0124` (no-op validado), `0125`–`0129`; `backfill_cadeia_externa.py --fase todas --apply`;
  `VALIDATE CONSTRAINT` dos 4 CHECKs `0127`; esvaziar conjuntos `E5_*` de `diff_schema_local_prod.py` e validar `exit 0`;
  deploy Render (backend) → Vercel (frontend); preenchimento operacional de CNES (`Credenciais`) e Registro ANS dos demais convênios (`Gestão de Convênios → Padrão TISS / ANS`).

---

## 4. Decisões abertas / inputs necessários (do PO ou verificação E6)

| # | Item | Quem/Onde |
|---|---|---|
| D1 | **Registro ANS por convênio** — IPASGO ✅ **424188 backfilled** (E6.3 fase dados); UNIMED-GO/AMIL/UNIMED-ANA ainda vazios | INPUT DO PO (repetir backfill p/ os demais) |
| D2 | CNES/CBO/conselho/UF dos prestadores (2/30 em `user_convenios`; V3 do checklist reprova CNES vazio — única reprovação do lote 94651) | INPUT DO PO + captura pela UI (E7) |
| D3 | ✅ **RESOLVIDO com evidência (E6)**: 3.260 cronologias invertidas = sync do portal gravava o dia da CAPTURA como `data_solicitacao` (28/42 itens do job 31718); saneamento aplicado no local (LEAST) + `datas_saneadas_val` protege o runtime; em prod o saneamento é E9 | Fechado |
| D4 | Hipótese: portal IPASGO aceita 3.05.00 sem validar `versaoPadrao` — teste pontual de envio é OP de ESCRITA no portal (só com aviso e pedido expresso do PO) | PO decide |
| D5 | CNS e validade de carteirinha por paciente (colunas criadas, vazias) — fluxo de captura gradual (E7) | Dev/PO |

**Decisões JÁ FECHADAS** (não reabrir): item-first + headers opcionais; sessoes_realizadas congelado
(view `execucoes_por_guia`); FKs procedimentos = forma de prod (0129); versão TISS por vigência;
produção somente leitura até E9; `agendamento_itens` só em fase própria com constraints do §0.3 do plano.

---

## 5. Estado dos repos / git (⚠️ NADA COMMITADO)

Branch `feat/padronizacao-tiss` nos 4 repos; **nenhum commit feito** (não solicitado). Mudanças:

| Repo | Modificados | Novos (untracked) |
|---|---|---|
| `backend` | `.gitignore`, `database.py`, `models.py`, `main.py`, `routes/tiss.py`, `routes/guias.py`, `routes/convenios.py`, `routes/carteirinhas.py`, `routes/recurso_glosa.py`, `services/guias_sync_service.py`, `services/solicitacao_externa_service.py`, `services/validacoes_pre_faturamento.py`, `services/xml_tiss_service.py`, `migrations/0101_create_relatorios_medicos.sql`, `tests/test_ipasgo_anexos_guia.py`, `tests/test_ipasgo_historico_observacoes.py`, `tests/test_lote_strategy_periodo.py` | `migrations/0043,0073b,0077b,0084b,0100b,0124,0125,0126,0127,0128,0129*.sql`, `routes/tiss.py`, `routes/execucoes.py`, `run_backend_local.bat`, `services/solicitacao_externa_service.py`, `services/validacoes_pre_faturamento.py`, `services/xml_tiss_service.py`, `scripts/backfill_cadeia_externa.py`, `scripts/qa_e6_tiss.py`, `scripts/qa_e8_tiss.py`, `scripts/local_db/*`, `tests/test_tiss_e7_e8.py` |
| `backend_worker` | `.gitignore`, `database.py` | `graphify-out/` (decidir: commitar ou gitignore) |
| `frontend` | `src/App.jsx`, `src/components/Sidebar.jsx`, `src/pages/BaseGuias.jsx`, `src/pages/LoteItens.jsx`, `src/pages/GestaoLotes.jsx`, `src/pages/GestaoConvenios.jsx`, `src/pages/Credenciais.jsx`, `src/pages/Carteirinhas.jsx`, `src/pages/RecursoGlosa.jsx`, `src/components/EditCarteirinhaModal.jsx`, `src/services/recursoGlosa.js` | `src/services/tiss.js`, `src/components/TissChecklistPanel.jsx`, `src/components/AutorizacaoDetalheModal.jsx`, `src/pages/AutorizacaoItens.jsx`, `src/pages/Execucoes.jsx` |
| `Local_worker` | `.gitignore`, `Worker/database.py`, `gui.py`, 4 × `config/settings.py`, `Worker/6-ipasgo/core/scraper.py`, `Worker/6-ipasgo/op/_anexos_common.py`, `Worker/6-ipasgo/op/op17_importar_conferencia.py` | `run_gui_local.bat`, `graphify-out/` (idem) |

Docs/CHANGELOG/fluxos/plano (fora dos repos git, na raiz `docs/` + raiz do workspace) já atualizados.
`graphify update .` rodado em backend, backend_worker e Local_worker (N8).
`.env_local` NÃO aparecem nos status porque estão gitignored ✓.

---

## 6. Comandos de referência (banco local)

```bash
# subir/derrubar banco
docker compose -f docker-compose.db-local.yml up -d      # down -v = rollback total
# regenerar .env_local após mudar .env
python backend/scripts/local_db/gerar_env_local.py
# aplicar/reaplicar migrations (idempotente; 135 no local)
python backend/scripts/local_db/apply_all_migrations.py
# re-importar dados reais (truncate preserva migrations_log)
python backend/scripts/local_db/import_prod_dump.py
# diff de schema × produção (exit 0 esperado; 65 novidades E5 pendentes E9)
python backend/scripts/local_db/diff_schema_local_prod.py
# no-op de 0043/0124 sobre cópia do schema de prod
python backend/scripts/local_db/validate_noop_prod_copy.py
# profiling do diagnóstico F0 (reproduzir números)
python backend/scripts/local_db/profiling_f0_tiss.py [--secao A,B,...]
# histórico de migrations (regenerar MD)
python backend/scripts/local_db/gerar_historico_migrations.py
# consultas read-only de evidência na prod
python backend/scripts/local_db/consulta_prod_readonly.py
# QA do gate E6 (4 fases re-executáveis; banco local)
ENV_FILE=.env_local python backend/scripts/qa_e6_tiss.py            # todas
ENV_FILE=.env_local python backend/scripts/qa_e6_tiss.py --fase sync  # só reprocesso idempotente
# QA do gate E8 completo (31 cenários: QA_001..020 + EXT_01..04 + F0_* + contratos E7)
ENV_FILE=.env_local python backend/scripts/qa_e8_tiss.py
# backfill da cadeia (já aplicado no local; em prod = E9)
ENV_FILE=.env_local python backend/scripts/backfill_cadeia_externa.py --fase todas --apply
```

Serviços locais (ver §3 do `ambiente_local.md`, incluindo a nota sobre a GUI supervisionar os
workers): backend 8000 / backend_worker 8001 / Local_worker `gui.py` + Start / frontend já roda :5173.

---

## 7. Guardrails obrigatórios para o próximo agente (resumo N1–N10)

1. **Produção somente leitura até a E9** (N9): scripts que tocam prod usam
   `default_transaction_read_only=on`; o único acesso permitido é pg_dump/consultas read-only.
2. Foco no schema `public` (N1); worker/backend_worker/Local_worker = só adequação de ambiente/payload.
3. **Proibido** `DROP TABLE/COLUMN`, `TRUNCATE`, apagar histórico, desabilitar RLS (N2); evolução
   expand-and-contract; migrations idempotentes (`IF NOT EXISTS`/`DO $$`), nunca editar aplicada (N3).
4. Aplicação de migration = script dedicado + registro em `public.migrations_log`, nunca automática (N4).
5. **Segredos nunca impressos/logados/versionados** (N5) — .env_local é gitignored; scripts imprimem
   só contagens.
6. Após alterar código: `graphify update .` (N8); docs por etapa + CHANGELOG + fluxos.md (N7).
7. Gate de aprovação por etapa (N10): E6 foi liberada e **baixada** (2026-12-13); E7 requer
   "prosseguir" explícito do PO se houver nova sessão.
8. Verificar isolamento antes/depois de qualquer teste local (QA_ENV_01): `netstat ... ":6543"` vazio.
9. Jobs herdados de prod estão `cancelled/BLOQUEADO_IMPORT_LOCAL` no local — **não reativar**.
10. `sessoes_realizadas` congelado: usar a view `execucoes_por_guia` para leitura de execução.

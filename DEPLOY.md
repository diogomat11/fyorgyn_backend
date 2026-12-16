# DEPLOY.md — Agenda_hub_MultiConv

> **Nota de caminhos:** este documento vive no repo `backend/` (workspace `Agenda_hub_MultiConv` tem 4 repos irmãos). Caminhos como `Local_worker/…` e `frontend/…` são relativos à raiz do workspace, um nível acima do repo.

Runbook de implantação e migração. Metodologia LEAN: cada Fase é um incremento
validável. **Fase 1 = deploy executável agora.** Fases 2 e 3 = refactors maiores,
especificados ao final para execução com teste real.

---

## 0. Topologia-alvo

```
[Vercel: frontend] -- VITE_API_URL --> [Render conta A: backend hub]
                                              |
                +-----------------------------+-----------------------------+
                |                             |                             |
         (REDIS_URL)                  (BACKEND_WORKER_URL)              (DB)
                v                             v                             v
        [Upstash: Redis]         [Render conta B: backend_worker]   [Supabase: Postgres]
                                            ^
                                            | (BACKEND_API_URL: webhook/heartbeat)
                                            |
                                 [Local_worker (Windows local)]
                                            |
                                 scraping de convenios (+ CFM apos Fase 3)
```

**Papéis (verificado no código):**
- `BACKEND_API_URL` (no **Local_worker**) → **HUB** (`https://<hub>.onrender.com/api`). O dispatcher envia heartbeat (`/api/workers/heartbeat`) e resultado (`/api/jobs/{id}/result`), e lê jobs direto do Supabase.
- `BACKEND_WORKER_URL` (no **HUB**) → **backend_worker** (`https://<worker>.onrender.com`). Usado só na **criação** de jobs (`/api/v1/jobs/batch`).
- backend_worker **não está no caminho do resultado dos jobs** → seu sleep no free tier **não atrasa** a devolutiva.

**O que NÃO vai para a nuvem:** `Local_worker` (desktop Windows — frota de scraping).

---

## 1. Pré-requisitos e segurança (antes do push)

- [ ] Confirmar que **`.env` está no `.gitignore`** de cada repo (já está em todos). Verificar se já não está trackeado:
  ```bash
  cd backend && git ls-files | grep -i "\.env"     # deve retornar vazio
  ```
  Se retornar algo: `git rm --cached .env && git commit`.
- [ ] **Rotacionar** credenciais (senha Supabase, `SUPABASE_SERVICE_ROLE_KEY`, `FERNET_SECRET`, `GEMINI_API_KEYS`, `JWT_SECRET`) após configurar as env vars no Render/Vercel.
- [ ] `backend/.gitignore` foi recriado limpo (estava com encoding corrompido); agora ignora `uploads/`, `*.html`, `graphify-out/`.
- [ ] Repos: cada subpasta (`backend`, `backend_worker`, `frontend`, `Local_worker`) é um repo Git próprio → faça push de cada um ao seu GitHub.

---

## 2. FASE 1 — Deploy (executável agora)

### 2.1 Upstash Redis (cache do hub)
1. upstash.com → **Create Database** → Name `agendahub-cache`; Region próxima dos usuários; Type **Regional**; TLS **enabled**.
2. Copiar o **Redis URL** completo (`rediss://default:<PASSWORD>@<HOST>-<PORT>.ssl`).
3. Usar como valor de `REDIS_URL` no backend (Render). **Não** setar `REDIS_HOST/PORT/PASSWORD` (o código prioriza `REDIS_URL`).
4. Validar pelo log do hub: `"Conexão com Redis estabelecida com sucesso."`
5. **Se erro de TLS/certificado:** o `backend/cache.py` já tenta validação estrita e, se a CA não estiver disponível, recai para `ssl_cert_reqs=None` automaticamente (log: `"Redis TLS conectado SEM verificacao..."`). Só ajustar manualmente se persistir.
6. Limites free: 256MB / 10k cmds-dia. Estouro → Upstash recusa comandos até o dia seguinte → hub cai para fallback in-memory (app continua). Escalar depois (~US$0,20/100k cmds).

> Por que Upstash basta: o Redis é só cache (`backend/cache.py`, TenantCache) com fallback in-memory; chaves pequenas com TTL; degradação graciosa.

### 2.2 Render — backend (hub) — CONTA A
- New → **Web Service** → conectar o repo `backend` (ou New → **Blueprint** → seleciona o repo; usa `backend/render.yaml`).
- Campos (cada um no seu próprio campo no Render — **não junte com ponto-e-vírgula**):
  - **Runtime:** Python
  - **Build Command:** `pip install -r requirements.txt`
  - **Start Command:** `uvicorn main:app --host 0.0.0.0 --port $PORT`
  - **Health Check Path:** `/`  ← campo separado, NÃO faz parte do Start Command
  - **Plan:** Free
- Setar env vars (ver 2.4). Pontos críticos: `REDIS_URL`, `BACKEND_WORKER_URL`, `MY_WEBHOOK_URL` (URL pública **deste** hub + `/api/jobs/webhook`).

### 2.3 Render — backend_worker — CONTA B (separada)
- Conta Render **diferente** (orçamento free 750h independente do hub).
- New → Web Service → repo `backend_worker` (Blueprint usa `backend_worker/render.yaml`).
- Mesmo padrão (Python, `pip install -r requirements.txt`, `uvicorn main:app --host 0.0.0.0 --port $PORT`, Health `/`, Free).
- O CFM já retorna **503** sem Chrome (guard aplicado) — o worker boota limpo no free.

### 2.4 Variáveis de ambiente (referência)

**backend (hub):**
| Grupo | Variáveis |
|---|---|
| DB Supabase | `SUPABASE_DB_HOST`, `SUPABASE_DB_PORT=5432`, `SUPABASE_DB_USER`, `SUPABASE_DB_NAME`, `SUPABASE_PASSWORD`, `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY` |
| Cache | `REDIS_URL` (Upstash) |
| Auth | `JWT_SECRET`, `JWT_EXPIRATION_HOURS`, `FERNET_SECRET` |
| API | `API_TOKEN`, `CORS_ORIGINS` (seus domínios Vercel, separados por vírgula) |
| Service URLs | `BACKEND_WORKER_URL=https://<worker>.onrender.com`, `MY_WEBHOOK_URL=https://<hub>.onrender.com/api/jobs/webhook` |
| IA | `GEMINI_API_KEYS` |

**backend_worker (conta B):**
| Grupo | Variáveis |
|---|---|
| DB Supabase | `DATABASE_URL`, `SUPABASE_DB_HOST`, `SUPABASE_DB_PORT=5432`, `SUPABASE_DB_USER`, `SUPABASE_DB_NAME`, `SUPABASE_PASSWORD` |
| Auth | `JWT_SECRET`, `JWT_EXPIRATION_HOURS`, `FERNET_SECRET` |
| API | `API_TOKEN`, `BPO_API_KEY`, `CORS_ORIGINS` |
| *(não usa Redis nem BACKEND_API_URL)* | — |

**frontend (Vercel):** `VITE_API_URL=https://<hub>.onrender.com`

### 2.5 Vercel (frontend)
- Settings → Environment Variables → `VITE_API_URL` (Production/Preview/Development) = URL do hub. Redeploy.
- O CORS do hub (`backend/main.py`, `origins`) já libera `clmf-gestor.vercel.app` e `clmf-hub-unimed-frontend.vercel.app`. Adicionar novos domínios se necessário.

### 2.6 Repoint Local_worker (máquinas locais)
- Em cada `Local_worker/.env`: **`BACKEND_API_URL=https://<hub>.onrender.com/api`** (era `localhost:8000`). O sufixo `/api` é necessário (o dispatcher monta `/workers/heartbeat` e `/api/jobs/{id}/result`).
- `API_SERVER_URLS`/`SERVER_URLS` seguem apontando para os workers locais (9000-9006). DB segue Supabase.

### 2.7 Keep-alive (free tier — 1 cron por serviço)
- Cada conta free tem 750h/mês. Como backend e worker estão em **contas separadas**, cada um tem orçamento próprio → mantenha **ambos acordados**.
- Em cron-job.org (grátis), criar 2 jobs a cada **10 min**:
  - `GET https://<hub>.onrender.com/` (mantém loops de background: sync 15s [env `SYNC_LOOP_INTERVAL`], cleanup 10min, **cron de carteirinhas 60s — ver seção 8**)
  - `GET https://<worker>.onrender.com/` (worker acordado → criação de jobs sem cold-start)
- Ao entrar cliente: hub → **Starter always-on** (remover o cron). Worker pode seguir free+cron.

### 2.8 Validação da Fase 1
- [ ] `GET https://<hub>.onrender.com/` → `{"message":"FyorGyn API is running"}`
- [ ] Log do hub → `"Conexão com Redis estabelecida com sucesso."`
- [ ] Login pelo frontend Vercel → 200.
- [ ] Criar um job de carteira de teste → aparece no Supabase (`jobs`, status `pending`) → dispatcher local pega → resultado chega ao hub → 200 (ponta-a-ponta).
- [ ] `POST /api/v1/crm/consulta` no worker → **503 "CFM em migração"** (esperado).

---

## 3. FASE 2 — Uploads → Supabase Storage

**Motivo:** o filesystem do Render é efêmero — arquivos somem a cada redeploy. O Supabase (plano pago) tem Storage.

### Status
- ✅ **Fundação:** `backend/services/storage_service.py` (abstração sobre a REST do Storage; sem SDK extra; **fallback gracioso para filesystem local** quando `SUPABASE_URL`/`SUPABASE_SERVICE_ROLE_KEY` ausentes — permite deployar antes de criar buckets).
- ✅ **Anexos de jobs (RM/AI/RC):** migrados em `backend/routes/jobs.py` (`/upload-anexo` + helper Evoluir) e `backend/services/cleanup_service.py` (delete por job + órfãos). **Frontend sem mudança** (já trata URL absoluta via `anx.url.startsWith('/uploads') ? base+url : url`).
- ⏳ **Protocolo (PDFs):** **spec na seção 3.3** (refactor maior, executar com bucket real + teste).

### 3.1 Criar os buckets (Supabase Dashboard → Storage)
- `anexos` (privado) — anexos de jobs, vida curta (~24h).
- `protocolo-input` (privado) — PDFs originais do Protocolo.
- `protocolo-output` (privado) — PDFs renomeados do Protocolo.
- **Forma canônica (recomendada):** rodar a migration `backend/migrations/0090_create_storage_buckets.sql` no Supabase SQL Editor (idempotente — pula buckets já criados via Dashboard). Ela cria os 3 buckets privados e documenta a estratégia de segurança.
- Políticas: acesso via **service role** (`SUPABASE_SERVICE_ROLE_KEY`) + **signed URLs** (buckets privados). **Não criar RLS policies permissivas** — o backend usa service role (bypassa RLS) e o frontend só recebe signed URLs; buckets ficam seguros por padrão. Não tornar públicos (contêm dados de saúde).

### 3.2 Ativar anexos no Storage (já implementado)
1. Criar o bucket `anexos` (3.1).
2. Garantir `SUPABASE_URL` e `SUPABASE_SERVICE_ROLE_KEY` no hub (já presentes para o DB).
3. **Setar `USE_SUPABASE_STORAGE=1`** no hub (flag de opt-in; padrão `0` → filesystem local). Sem ele, o código ignora o Storage mesmo com as credenciais presentes.
4. Pronto: `storage_service.is_enabled()` vira `True` → uploads vão para o Storage (signed URL de 7 dias); o cleanup deleta por job (24h) + órfãos (48h).
5. Sem o flag ou sem buckets, o código recai para filesystem local (dev/transição) — sem quebrar.

### 3.3 Protocolo — spec de migração (próximo incremento)
O `backend/services/protocolo_service.py` trata `ProtocoloArquivo.caminho_original`/`caminho_final` como **caminhos de filesystem** (lidos via `open()` e checados com `os.path.exists`). A migração troca essa semântica para **object keys** do Storage. Pontos exatos:

| Método (linha atual) | Hoje (FS) | Destino (Storage) |
|---|---|---|
| `create_lote` (~113-140) | `open(lote_dir/safe_name,"wb")`; grava `caminho_original=lote_dir/safe_name` | `storage_service.upload_bytes(BUCKET_PROTOCOLO_IN, key, bytes)`; grava `caminho_original=key` |
| `_process_lote_background` (~237-258) | `os.path.exists(caminho_original)` + `open(caminho_original,"rb")` para enviar ao Gemini | `storage_service.get_object_bytes(BUCKET_PROTOCOLO_IN, caminho_original)` |
| `update_arquivo_nome`/`update_arquivo_atendimentos` (~599-602) | grava output em `OUTPUT_DIR` | `storage_service.upload_bytes(BUCKET_PROTOCOLO_OUT, key, bytes, upsert=True)` |
| `delete_arquivo` (~630) | remove FS | `storage_service.delete_object(...)` |
| `get_arquivo_file_path` (~728-745) | retorna path FS | retornar `(bytes, filename)` via `get_object_bytes`, ou `(signed_url, filename)` para redirect |
| `generate_download_zip` (~654-709) | lê bytes do FS (`os.path.getsize`) | `get_object_bytes` por arquivo; zip em memória |

**Serving** (`backend/routes/protocolo.py` download/zip): trocar `FileResponse(path)` por:
- download unitário: redirect 302 para `storage_service.create_signed_url(BUCKET_PROTOCOLO_OUT, key)`, **ou** `Response(content=get_object_bytes(...), media_type="application/pdf")`.
- manter `generate_download_zip` streamando `BytesIO`.

**Mudança de dados:** `caminho_original`/`caminho_final` passam a guardar **keys**, não paths. Avaliar registros existentes (estão em máquinas de dev) → provável **começar do zero** no Storage (sem backfill).

**Até concluir:** **não usar o módulo Protocolo em produção** (PDFs se perderiam a cada redeploy do hub).

---

## 4. FASE 3 — Migrar CFM para o Local_worker (spec)

O CFM hoje roda no `backend_worker` (`scraper/cfm_scraper.py`, `consultar_crm()`, `undetected-chromedriver`, `headless=False` para captcha manual). IP de datacenter pode ser bloqueado pelo portal → mover para a frota local (IP residencial).

### Passos
1. **Scraper local:** copiar `backend_worker/scraper/cfm_scraper.py` → `Local_worker/Worker/102-cfm/core/` (`id_convenio` livre `102`). O `cfm_scraper` é puro (retorna dict, **não** grava no DB) — reutilizá-lo quase intacto.
2. **Classe:** criar `CfmScraper(BaseScraper)` em `Local_worker/Worker/102-cfm/core/scraper.py` implementando `start_driver/close_driver/login/process_job`; `process_job` chama `consultar_crm(...)`. Forçar **`headless=False`** (captcha manual — igual ao `CFM_HEADLESS=false` atual). Usar `Local_worker/Worker/1-bradesco/core/scraper.py` como molde.
3. **Registro:** adicionar `elif id_convenio == 102:` em `Local_worker/Worker/factory.py` apontando para a nova pasta/classe.
4. **Fluxo síncrono → assíncrono (HUB):**
   - `backend/routes/crm.py`: em vez de chamar `{BACKEND_WORKER_URL}/api/v1/crm/consulta`, **enfileirar um job** (`rotina="consulta_crm"`, `id_convenio=102`, params `{uf, nome, registro, pagina_inicial, max_paginas, auto_loop}`) na tabela `jobs` (via `job_service`).
   - O dispatcher local pega o job → roda `CfmScraper` → devolve médicos via webhook `{BACKEND_API_URL}/api/jobs/{id}/result`.
   - **Consumer de webhook no hub:** ao receber `rotina="consulta_crm"`, fazer o upsert em `corpo_clinico`/`areas_atuacao` (lógica hoje inline em `backend/routes/crm.py` linhas ~120-198).
5. **Env vars CFM** (`CFM_HEADLESS=false`, `CFM_CHROME_PROFILE`, `CAPTCHA_SOLVER_API_KEY`) → `.env` do **Local_worker**.
6. **Limpar backend_worker:** remover `routes/crm.py`, `scraper/cfm_scraper.py` e **tirar `selenium`/`undetected-chromedriver`** do `backend_worker/requirements.txt` (worker fica leve no free). O guard 503 (Fase 1) é removido junto. Manter o worker ativo para futuras integrações.

---

## 5. Artefatos criados/alterados (resumo)

**Fase 1 (pronto):**
- `backend/requirements.txt` (novo — deps completas, versões piso do ambiente validado).
- `backend_worker/routes/crm.py` — CFM lazy + 503 (boota sem Chrome).
- `backend/cache.py` — TLS `rediss://` (Upstash) com fallback de CA + fallback in-memory.
- `backend/render.yaml`, `backend_worker/render.yaml` (Blueprints IaC).
- `backend/.gitignore` recriado limpo (estava corrompido).

**Fase 2 (parcial):**
- `backend/services/storage_service.py` (novo — abstração Storage + fallback).
- `backend/routes/jobs.py` — anexos via Storage (`/upload-anexo` + helper Evoluir).
- `backend/services/cleanup_service.py` — cleanup de anexos via Storage (por job + órfãos).

**Release 2026-08-15 — Ajustes & Correções (ver seção 8 e `docs/plano_implantacao_ajustes_2026-08.md`):**
- `backend/migrations/0096-0100` (convenios prazo PEI/multiprestador; corpo_clinico N:N; cron_configs; drop views retrocompat; trigger multiprestador) — **já aplicadas no banco**.
- `backend/services/cron_service.py` (novo) + `routes/crons.py` (novo) + loop `run_cron_loop` no `main.py`.
- `backend/services/job_service.py` — `_enrich_params_with_convenio_config` (injeta prazo PEI + multiprestador + procedimentos nos params).
- `backend/services/guias_sync_service.py` — `_split_capturadas_por_outro_prestador` (multiprestador → cria job consulta).
- `backend/services/pei_service.py` — prazo PEI configurável (`_calcular_validade_pei`).
- `backend/routes/agendamentos.py` — endpoints de vínculos N:N do corpo clínico + `GET /areas`.
- `backend/tests/` (novo — suíte pytest, 32 testes) + `backend/test_scripts/validate_migrations_0096_0100.py` + `backend/scripts/run_migrations_0096_0100.py`.
- `frontend` — CorpoClinico (abas + vínculos), GestaoConvenios (prazo PEI + multiprestador), GestaoIntegradores (aba Agendamentos/Cron + fix `X`), Importacoes (badge capturada por outro prestador).
- `Local_worker` — `gui.py` (aplica config de servers da API na UI), `3-unimed_goiania` (cutoff configurável na op1; status "Capturada por outro prestador" na op2; módulos `config/settings.py` + `infra/selenium_helpers.py` recriados).

**Fase 2/3 (spec neste doc):** Protocolo (3.3), CFM (4).

---

## 6. Troubleshooting
- **DB: `connection to server at "db.*.supabase.co" ... Network is unreachable` (IPv6):** o host direto do Supabase é IPv6-only e clouds como o Render free não têm egress IPv6. O código já foi corrigido para **preferir `DATABASE_URL`** (o pooler IPv4 `aws-*.pooler.supabase.com`). Garanta que no Render o `DATABASE_URL` esteja setado com a URI do **pooler** (a mesma do `.env` local, `...@aws-1-sa-east-1.pooler.supabase.com:6543/postgres` — o código força `5432` session mode). **Não** use `db.*.supabase.co` no Render.
- **Start Command erro `Health: command not found` / `/: Is a directory`:** o campo **Start Command** foi preenchido com `uvicorn ... ; Health /`. Corrija para **apenas** `uvicorn main:app --host 0.0.0.0 --port $PORT`. O `Health /` vai no campo separado **Health Check Path**.
- **Lentidão de 5–7s nas consultas/paginação / `EMAXCONNSESSION max clients reached ... pool_size: 15`:** o **pooler session do Supabase (porta 5432) limita a 15 clientes** no total. Se o `pool_size`+`max_overflow` do SQLAlchemy for maior que isso (já foi `10+20=30`), as conexões se esgotam e as requisições ficam esperando vaga → lentidão. Correção aplicada: `backend/database.py` com `pool_size=5, max_overflow=0` (+ remoção do sync por request em `routes/guias.py`). Se a concorrência crescer e aparecer espera, pode subir até `pool_size=8` (mantendo folga para o worker e dev). Alternativa avançada: usar o pooler **transaction (porta 6543)**, que tem limite bem maior (precisa `prepare_threshold=None`, já configurado).
- **Cache de listagens (guias):** a rota `/guias/` usa cache (Upstash ou in-memory) com TTL ~30s por usuário/parâmetros. Se `REDIS_URL` não estiver setado no Render, cai para cache in-memory (funciona, mas não persiste entre restarts). Repetições dentro do TTL são instantâneas.
- **Hub não conecta ao Redis:** verifique `REDIS_URL` (formato `rediss://...`). No log, se cair no fallback in-memory, o app funciona mas sem cache compartilhado.
- **Criação de job demora/falha (timeout):** backend_worker pode estar dormindo (free). Confirme o cron de keep-alive na conta B. Mitigação extra: subir timeout em `backend/services/job_service.py` (`_send_jobs_to_worker`, hoje 20s) para ~60s.
- **`POST /api/v1/crm/consulta` → 503:** esperado até a Fase 3.
- **Protocolo perde arquivos após deploy:** esperado até concluir a seção 3.3 (FS efêmero). Não usar Protocolo em produção até lá.
- **OCR/`pdf_rotator` falha no Render:** `pytesseract` precisa do binário Tesseract no SO. No native Python do Render, instalar via build apt ou usar Docker; ou desabilitar a rotação se não essencial.

## 7. Riscos conhecidos
- **`uploads/` efêmero no Render:** resolvido para anexos (Fase 2); pendente para Protocolo (3.3).
- **Rate limiter** (`backend/main.py`) em memória por instância — ok em instância única; não agrega se escalar para várias.
- **Migrações DB (100+ `.sql`):** sem step de migrate (Supabase já compartilhado com os dados) — apenas garantir que todos os serviços apontam ao mesmo projeto. Nota: **0096-0100 já aplicadas** (via `scripts/run_migrations_0096_0100.py`); **0101-0120 aplicadas via runners seletivos** (`backend/scripts/apply_migration_*.py` — ver seção 9 para as recentes); o `migrations_log` histórico cobre até 0084 (0085-0095 foram manuais no Supabase) — usar runners seletivos para futuras migrations.
- **Credenciais em `.env`:** rotacionar e nunca commitar (ver seção 1).

---

## 8. Release 2026-08-15 — Ajustes & Correções (deploy)

Referência completa: `docs/plano_implantacao_ajustes_2026-08.md` (status: executado e aplicado).

### 8.1 O que já está pronto (banco)
- Migrations **0096-0100 aplicadas** e validadas (`python test_scripts/validate_migrations_0096_0100.py` no backend).
- `convenios`: `prazo_pei_dias` (default 180) e `guias_multiprestador` (**apenas Unimed Goiânia id 3 = true**).
- `cron_configs`: seed integrador **3** habilitado, **23:01** America/Sao_Paulo, rotina `op1_consulta`.
- Corpo clínico: `id_area` FK (backfill 100%) + N:N `corpo_clinico_areas/_convenios/_procedimentos/_users` semeadas.
- Views retrocompat `worker.convenios`/`worker.convenio_operacoes` **removidas** (sem uso no código).

### 8.2 Passos de deploy
1. **backend (hub, Render conta A):** push/redeploy. No startup passam a rodar 3 loops (sync 5s, cleanup 10min, **cron 60s**). ⚠️ O cron do integrador 3 dispara a partir de 23:01 BRT; se o redeploy ocorrer **após** esse horário, o catch-up executa na subida (comportamento desejado).
2. **frontend (Vercel):** redeploy (build validado localmente — `npm run build` OK).
3. **Local_worker (frota local):** redistribuir às máquinas (nova GUI aplica config de servers da API; Goiânia op1/op2 atualizadas; módulos `config/`+`infra/` recriados). A GUI passa a refletir quantidade e tipo (`[CONV]`/`[AGD]`) de servers vindos da API key após o registro.
4. **backend_worker:** sem mudanças nesta release.

### 8.3 Painéis novos (admin)
- **Gestão de Convênios → aba Mapeamento:** "Prazo PEI (dias)" (select 30–365; habilitado quando `pei_automatico`) e toggle "Guias Multiprestador" por convênio.
- **Gestão de Integradores → aba Agendamentos / Cron:** habilitar/desabilitar, horário, rotina, "Executar agora" e último run por integrador.
- **Corpo Clínico:** abas **Profissionais | Médicos** + modal **Vínculos** (áreas, convênios, procedimentos filtrados por áreas∩convênios, usuários).

### 8.4 Validação pós-deploy
- [ ] `python test_scripts/validate_migrations_0096_0100.py` → todas OK (já executado 2026-08-15).
- [ ] `python -m pytest tests/` no backend → 32 passed.
- [ ] Painel Agendamentos mostra cron do integrador 3; "Executar agora" cria jobs `op1_consulta` visíveis em Importações.
- [ ] Editar um worker em Gestão de Integradores → salva sem página branca e permanece na listagem.
- [ ] QA-03 manual completo (checklist em `docs/plano_implantacao_ajustes_2026-08.md`).

---

## 9. Releases 2026-11 — IPASGO OP19/OP21, frota (breaker/lock), AMIL OP0/OP1, ABA CLMF login novo

Referências: `CHANGELOG.md` (entradas 2026-11-04..2026-11-21) · `docs/plano_anexos_recurso_glosa_ipasgo.md` · `docs/plano_amil_op0_op1.md`

### 9.1 Banco (migrations — runners seletivos, todas já aplicadas no Supabase)
| Migration | Runner | Conteúdo |
|---|---|---|
| 0116-0118 | `apply_migration_0116.py` … `0118.py` | OP19 anexos guia; `tem_anexo` em faturamento_lotes; OP20 validar beneficiário |
| 0119 | `apply_migration_0119.py` | OP21 anexos recurso de glosa (seeds em `worker.integrador_operacoes`, `public.integrador_operacoes`, `public.convenio_operacoes`) |
| 0120 | `apply_migration_0120.py` | AMIL: `base_guias.status_token BOOLEAN NULL` (+ COMMENT) — só DDL |
| 0121 | (aplicada junto da entrega OP2/5/6) | AMIL: `corpo_clinico.codigo_amil` + colunas de guia/faturamento em `faturamento_lotes` |
| 0122 | `apply_migration_0122.py` | AMIL: `corpo_clinico.codigo_amil_por_cbo JSONB` (mapa CBO→código p/ profissionais multi-CBO) |

### 9.2 AMIL (convênio 9) — passos executados em 2026-11-20/21
1. Rodar `backend/scripts/apply_migration_0120.py`.
2. Seeds (via script, **nunca migration**): `backend/scripts/seed_amil_ops.py` (OPs `op0_login`/`op1_consulta` nos 3 catálogos) e `backend/scripts/seed_amil.py` — valores reais APENAS em `backend/.env` (gitignored) ou env (`AMIL_LOGIN`/`AMIL_SENHA`/`AMIL_COD_PRESTADOR`); o seed aborta sem eles. Credenciais definitivas vivem no banco (`user_convenios`, user_id=1, id_convenio=9).
2b. **Seed da equipe clínica** (2026-11-30): `python scripts/seed_amil_equipe_clinica.py --dry-run` para revisar e sem flag para gravar — popula `corpo_clinico.codigo_amil` + `codigo_amil_por_cbo` (mapa JSONB completo, migration 0122) (user_id=1) a partir do HAR da equipe clínica do portal (env `AMIL_EQUIPE_HAR` ou argv[1]; default aponta para a captura de 2026-11-30). Match conselho+registro (CRFA≡CREFONO) → nome exato → insert; CPF nunca é chave; multi-CBO = 1 linha com mapa completo CBO→código (sem 2ª linha). Idempotente — re-executar sempre que a equipe mudar no portal.
3. **Reiniciar o hub** (validações novas em `routes/jobs.py`: AMIL standalone, ≥1 filtro na OP1, `strict_session_affinity`) — e o fix do sync (`Solicitacao.guia` no filtro) só vale após restart.
4. **Redistribuir a frota worker**: pasta `Local_worker/Worker/9-amil/` nova + `selenium_manager` (UC + UA real headless + version_main por major do Chrome)/`factory`/`models` alterados.
5. Opções env do worker AMIL: preferir `SGUCARD_HEADLESS=false` (headful validado; Akamai reprova UA headless) e `CLMF_SSO_DESTINO` só para ABA.

### 9.3 ABA CLMF (integrador 101) — login novo (2026-11-21)
- Redistribuir `Local_worker/Worker/101-aba_clmf/` (`config/constants.py` dois domínios, `core/scraper.py` login HTTP+SSO, `op/op0_login.py` wrapper). Env opcional: `CLMF_SSO_DESTINO` (default `/prontuarios/home/status/1` — precisa estar no MENU da conta).

### 9.4 Frota worker — estabilidade 11-14/11
- Redistribuir raiz do Worker: `op_load_lock.py` (novo — lock global de carga de OPs), `dispatcher.py` (circuit breaker de login: `LOGIN_REJEITADO` → cooldown 15 min por user×convênio), scrapers bradesco/ipasgo/caesan (purga anti cross-talk + `config/__init__.py`).

### 9.5 Validação pós-deploy
- [ ] `python -m pytest tests/` no backend → 253 passed (1 falha pré-existente DB-dependente em `test_lote_strategy_periodo`).
- [ ] OP1 AMIL sem nenhum filtro → 400 ("Informe intervalo de datas, senha de autorização ou carteirinha").
- [ ] Job AMIL OP1 com datas → records em `base_guias` com `status_token` preenchido + carteirinhas vinculadas.
- [ ] OP0 ABA CLMF → success com cookies `PHPSESSID`/`gf_login`/`userView` (nomes no resultado).

# Plano de Implantação — Arquitetura, Segurança, Performance e LGPD

> **Documento de Product/Engineering — Agenda Hub MultiConv (FyorGyn/CLMF Hub)**
> Data: 2026-07-27 · Versão: 1.0 · Owner: PO + Tech Lead
> Status: **DIAGNÓSTICO CONCLUÍDO** — pronto para execução por Squads (Dev Sênior + QA)

**Objetivo:** Transformar o estado atual do sistema em uma plataforma multi-tenant isolada, segura (LGPD), performática (cache em 3 camadas, baixo egress) e modular, com o **worker operando como TaaS (Task-as-a-Service) genuinamente independente** do hub.

---

## 0. Sumário Executivo (TL;DR para stakeholders)

O sistema hoje apresenta **4 bloqueadores críticos** que impedem a operação em conformidade:

1. **Secrets de produção comitados no Git** (Supabase `service_role` key válida até 2036, senha de banco, `FERNET_SECRET`, Gemini API key) + credenciais vazadas em **5 arquivos de log** em disco (`db_debug_worker.log` × 4, `dispatcher_debug.txt` 32 MB). **Incidente de segurança notificável à ANPD (art. 48 LGPD).**
2. **Isolamento worker ⇔ hub NÃO existe.** Os 4 módulos compartilham 1 projeto Supabase, 1 role `postgres` superuser, 1 connection string. O hub lê/escreve `worker.jobs` (FK cross-schema) e os scrapers leem `public.user_convenios.senha_criptografada` e escrevem em `public.base_guias`. **RLS está "ativado" mas com `USING (true)` — é simbólico.**
3. **Webhooks sem assinatura HMAC + SSRF** em `params.webhook_url` permite injeção de resultados falsos e exfiltração de PII/credenciais para URL externa.
4. **Multitenancy apenas em código de aplicação** (sem enforcement em DB), com **`BPO_API_KEY` estático concedendo `is_admin=True`** — bypass total do isolamento.

Adicionalmente: **LGPD não conforme** (dados de saúde CID/terapias sem base legal, sem consentimento, sem cifragem de PII, sem direitos do titular, PDFs médicos enviados à Gemini sem DPA), **performance** (5 background loops abrindo conexão a cada 5s com `NullPool`, 7 endpoints em polling de 3-5s, apenas 4 endpoints cacheados em Redis, zero cache HTTP/CDN), e **modularidade** (god modules de 55-82 KB, 3 cópias do ORM, ~250 arquivos de "lixo" entre scratch/scripts).

O plano está organizado em **8 Sprints (S1-S8)**, cada uma com tasks granulares para Dev Sênior + critérios de aceite para QA. **Sprint 1 (Incidente) deve rodar em 24-48h.**

---

## 1. Estado Atual — Arquitetura (As-Is)

```
┌─────────────────────────────────────────────────────────────────┐
│  SUPABASE (1 projeto: ourddwzetcbdjnbvamgj)                     │
│  Role: postgres (SUPERUSER) ─ compartilhada por TODOS           │
│  ┌─────────────────┐   ┌──────────────────┐                     │
│  │ schema: public  │◄──│ schema: worker   │  (FKs cross-schema) │
│  │ users, carteir- │   │ jobs, logs,      │                     │
│  │ inhas, base_    │   │ workers...       │                     │
│  │ guias, agendam, │   └──────────────────┘                     │
│  │ user_convenios  │       ▲                                  │
│  │ (senha_cripto!) │       │                                  │
│  └────┬─────┬──────┘       │                                  │
│       │     │              │                                  │
│       │     │     ┌────────┴─────────┐                        │
│       │     │     │ backend_worker   │ (mesma conn string)    │
│       │     │     │ FastAPI TaaS     │                        │
│       │     │     └────────┬─────────┘                        │
│       │     │              │ webhook (sem HMAC, SSRF)         │
│       │     │              ▼                                  │
│       │     │     ┌──────────────────┐                        │
│       │     └────►│ Local_worker     │ (scrapers Selenium)    │
│       │           │ LE user_convenios│                        │
│       │           │ ESCREVE base_guias│ (REST direto IPASGO)  │
│       │           └──────────────────┘                        │
│       │                                                         │
│       ▼                                                         │
│  ┌──────────┐    ┌─────────────┐                               │
│  │ backend  │◄───│  frontend   │ (React, JWT em localStorage)  │
│  │ (hub)    │    │  Vercel     │                               │
│  │ FastAPI  │    └─────────────┘                               │
│  └──────────┘                                                  │
│   loops 5s (NullPool)                                          │
│   RLS USING(true) — simbólico                                  │
│   cache Redis: 4 endpoints                                     │
└─────────────────────────────────────────────────────────────────┘
Redis 128MB (1 node, allkeys-lru)
```

**Fontes de dados do diagrama:** `backend/database.py:31-36`, `backend_worker/database.py:14-19`, `Local_worker/.env:38`, `backend/migrations/0066_indices_unique_rls.sql:68-100`, `backend_worker/routes/internal.py:12-26`, `Local_worker/Worker/6-ipasgo/infra/supabase_store.py:9-35`, `Local_worker/Worker/1-bradesco/core/scraper.py:41-47`.

---

## 2. Arquitetura-Alvo (To-Be)

```
┌────────────────────────────────────────────────────────────────────┐
│  SUPABASE PROJECT A — "hub" (multi-tenant)                         │
│  Role: hub_app (GRANT: public.*; REVOKE: worker.*)                 │
│  RLS REAL: policies USING (auth.uid() = user_id OR current_setting │
│           ('app.user_id')::int = user_id)                           │
│  ┌───────────────────────┐                                          │
│  │ schema: public        │   - PII CIFRADO (Fernet col-level)       │
│  │ + access_audit (NEW)  │   - consentimento + retention            │
│  └────────┬──────────────┘                                          │
│           │ HTTP + HMAC + mTLS opcional                              │
│           │                                                          │
│  ┌────────▼────────┐         ┌──────────────────────────────────┐  │
│  │ backend (hub)   │ webhook │ backend_worker (TaaS)             │  │
│  │ FastAPI         │◄────────┤ FastAPI                           │  │
│  │ + QueuePool     │ signed  │ + QueuePool                       │  │
│  │ + LISTEN/NOTIFY │ HMAC-   │ connection: SUPABASE PROJECT B    │  │
│  │ + 3-layer cache │ SHA256  │ Role: worker_app (GRANT worker.*; │  │
│  │ + rate limit    │         │ REVOKE public.*)                  │  │
│  │ + Audit log     │         │ + Redis próprio (job claim)       │  │
│  └────────┬────────┘         │ + assinatura de webhooks          │  │
│           │                  └────────────┬─────────────────────┘  │
│           │                               │ HTTPS + JWT curto       │
│           │                               ▼                         │
│  ┌────────▼────────┐              ┌──────────────────┐             │
│  │ frontend        │              │ Local_worker     │             │
│  │ React + TS      │              │ Scrapers         │             │
│  │ HttpOnly cookie │              │ NÃO acessa       │             │
│  │ + SWR/React Q   │              │ public.*         │             │
│  │ + Supabase      │              │ recebe 100% via  │             │
│  │   Realtime      │              │ params           │             │
│  │ CDN/Edge cache  │              └──────────────────┘             │
│  └─────────────────┘                                               │
│                                                                     │
│  SUPABASE PROJECT B — "worker" (TaaS isolado)                       │
│  ┌────────────────────┐                                             │
│  │ schema: worker     │ apenas jobs, logs, executions               │
│  │ SEM user_convenios │ SEM senhas de portal                        │
│  │ SEM FK p/ public   │                                             │
│  └────────────────────┘                                             │
└────────────────────────────────────────────────────────────────────┘
Redis hub: 512MB LFU    Redis worker: 256MB (claim/dedup)
Secrets: AWS Secrets Manager / Doppler (NUNCA .env no repo)
TLS: sslmode=require em TODAS as conexões
```

### 2.1 Princípios de isolamento (regras de ouro)

| # | Regra | Enforcement |
|---|---|---|
| 1 | Hub e Worker são projetos Supabase **distintos** (ou ao menos roles DB distintas com `REVOKE`) | DB grants + connection strings separadas |
| 2 | Scraper (`Local_worker`) **não importa** modelos `public` nem lê `user_convenios` | Code review + lint rule + test de isolamento |
| 3 | Toda comunicação Hub ⇔ Worker é **HTTP assinado** (HMAC-SHA256) com timestamp + replay protection | Middleware obrigatório nos dois lados |
| 4 | `webhook_url` é fixo por ambiente (não vem do `params`) | Remover campo de `params`, hardcoded no `.env` |
| 5 | Multitenancy é **enforced no DB** via RLS real (não só em Python) | Policies + role não-privilegiada |
| 6 | Nenhum secret vive em `.env` comitado; cofre central | CI bloqueia push de `.env` + pre-commit |
| 7 | Logs nunca contêm senha/PII — há sanitizer central | Structured logging + allowlist de campos |

---

## 3. Diagnóstico Detalhado por Eixo

### 3.1 Segurança — Top 15 findings

| # | Sev | Finding | Localização |
|---|-----|---------|-------------|
| S1 | 🔴 CRÍTICO | `service_role` key + senha DB + Fernet secret + Gemini key comitados | `backend/.env`, `backend_worker/.env`, `Local_worker/.env:4-15`, `frontend/clmf_hub_unimed-backend.env` |
| S2 | 🔴 CRÍTICO | `db_debug_worker.log` grava URL com senha a cada conexão (1108x em `Local_worker/`) | `Local_worker/Worker/database.py:28-30` |
| S3 | 🔴 CRÍTICO | Webhooks sem HMAC — qualquer um injeta resultados falsos em `worker.jobs` | `backend/routes/jobs.py:989-1083`, `backend/main.py:106-136`, `backend_worker/routes/internal.py:12-26` |
| S4 | 🔴 CRÍTICO | RLS `USING (true) WITH CHECK (true)` + role `postgres` = proteção nula | `backend/migrations/0066_indices_unique_rls.sql:78-100`, `backend/database.py:14-36` |
| S5 | 🔴 CRÍTICO | `BPO_API_KEY` estático concede `is_admin=True` (bypass total multi-tenant) | `backend_worker/dependencies.py:44-46`, `backend/services/job_service.py:11` |
| S6 | 🔴 CRÍTICO | SSRF em `webhook_url` do `params` exfiltra `senha_criptografada` + PII | `backend_worker/routes/internal.py:137-151, 205-219` |
| S7 | 🔴 CRÍTICO | JWT secret hardcoded fallback `"<REDACTED>"` | `backend/dependencies.py:9`, `backend_worker/dependencies.py:7` |
| S8 | 🟠 HIGH | Endpoints `/debug/force-db-indexes`, `/metrics/*`, `/workers/heartbeat` sem auth | `backend/routes/debug_optimization.py:11`, `metrics.py:27-50`, `workers.py:20-33` |
| S9 | 🟠 HIGH | Upload sem limite de tamanho / sem magic-byte check / filename sanitization fraca | `backend/routes/jobs.py:141-162, 572-595`, `backend/services/protocolo_service.py:138` |
| S10 | 🟠 HIGH | SSRF em `download_evoluir_pdf_auth` (substring bypass) | `backend/routes/jobs.py:82-138, 206-220` |
| S11 | 🟠 HIGH | CORS `allow_origins="*"` (worker) + `allow_credentials=True` | `backend_worker/main.py:14-23` |
| S12 | 🟠 HIGH | JWT em localStorage (frontend) + `is_admin` em localStorage spoofável | `frontend/src/pages/Login.jsx:25-28`, `frontend/src/App.jsx:25-35` |
| S13 | 🟡 MED | `cancel_job` faz hard-delete (perde auditoria) | `backend_worker/routes/jobs.py:277-301` |
| S14 | 🟡 MED | Sem rate limiting em `/api/auth/login` (brute-force) | `backend/routes/auth.py:15-51` |
| S15 | 🟡 MED | `Base.metadata.create_all()` em startup contra prod DB (drift) | `backend/main.py:12` |

### 3.2 Arquitetura / Isolamento — Top findings

| # | Sev | Finding | Localização |
|---|-----|---------|-------------|
| A1 | 🔴 | Hub lê/escreve `worker.jobs` diretamente (FK cross-schema) | `backend/models.py:74,88,165,212,231,326`, `backend/services/guias_sync_service.py:108,687,934,1172` |
| A2 | 🔴 | Scraper importa modelos `public` e lê `UserConvenio.senha_criptografada` | `Local_worker/Worker/1-bradesco/core/scraper.py:14-15,41-47`, replicado em 6 scrapers |
| A3 | 🔴 | Scraper IPASGO escreve direto em `public.base_guias` via REST (2 escritores concorrentes) | `Local_worker/Worker/6-ipasgo/infra/supabase_store.py:9-35` |
| A4 | 🔴 | ORM declarado em 3 lugares (drift risk) | `backend/models.py`, `backend_worker/models/worker.py`, `Local_worker/Worker/models.py` |
| A5 | 🟠 | `backend_worker` tem endpoint de "TaaS" mas sem `/claim` — dispatcher polla DB | `backend_worker/routes/jobs.py`, `Local_worker/Worker/dispatcher.py:807` |
| A6 | 🟠 | Redis no `docker-compose` só usado pelo hub; worker não usa fila | `backend_worker/requirements.txt` (sem `redis`) |
| A7 | 🟡 | God modules: `guias_sync_service.py` 82KB, `agendamentos.py` 55KB, `jobs.py` 47KB, `models.py` 35KB | `backend/services/`, `backend/routes/` |
| A8 | 🟡 | Migrations manuais sem Alembic (3 arquivos colidem no prefixo `0024_`) | `backend/migrations/` |

### 3.3 LGPD — Top findings (conformidade)

| # | Sev | Finding | Base legal |
|---|-----|---------|------------|
| L1 | 🔴 | Dados de saúde (CID, terapias, sessões) sem base legal documentada nem consentimento | art. 11 |
| L2 | 🔴 | Vazamento confirmado de secrets + PII no Git (incidente notificável art. 48) | art. 46, 48 |
| L3 | 🔴 | PII/PHI sem cifragem em repouso (CPF, carteirinha, CID em texto) | art. 46 |
| L4 | 🔴 | PDFs de guias médicas enviados à Gemini (Google US) sem DPA — uso p/ treinar modelos | art. 11, 33 |
| L5 | 🔴 | Direitos do titular (arts. 18) — nenhum implementado (acesso, retificação, eliminação, portabilidade) | art. 18 |
| L6 | 🔴 | Sem Política de Privacidade, Termo de Uso, contrato com operadoras (portais) | art. 7, 9 |
| L7 | 🟠 | Retenção indefinida: `worker.jobs.params` (com senha/PII) nunca é purgado | art. 15, 16 |
| L8 | 🟠 | Sem auditoria de acesso (quem consultou qual paciente/quando) | art. 37, 46 |
| L9 | 🟡 | Sem anonimização/pseudonimização de CPF | art. 12 |
| L10 | 🟡 | Sem DPIA (Relatório de Impacto — obrigatório p/ dados de saúde) | art. 38 |

### 3.4 Performance / Egress — Top findings

| # | Sev | Finding | Localização | Egress estimado |
|---|-----|---------|-------------|-----------------|
| P1 | 🔴 | `run_guias_sync_loop` a cada 5s com `NullPool` (nova conexão TLS) | `backend/main.py:61-72` | ~17k conexões/dia |
| P2 | 🔴 | `list_agendamentos` faz 8 queries (5 counts + total + fetch + unfiltered) por chamada, sem cache | `backend/routes/agendamentos.py:243-302` | Pesado por request |
| P3 | 🔴 | Polling frontend 3-5s em 7 endpoints sem React Query/SWR | `frontend/src/hooks/usePolling.js`, `useProtocoloLote.js:60`, `Importacoes.jsx:145` | 12-20 req/min/usuário |
| P4 | 🟠 | Apenas 4 endpoints cacheados (TTL curtos: 10-15s) | `backend/routes/{dashboard,jobs,guias,carteirinhas}.py` | Miss constante |
| P5 | 🟠 | Frontend sem code splitting — bundle 1.04 MB + `xlsx` (7MB) importado estaticamente | `frontend/src/App.jsx:3-23`, `GestaoTerapias.jsx:3` | Egress de bundle |
| P6 | 🟠 | Zero headers de cache HTTP/CDN (`vercel.json` só rewrites) | `frontend/vercel.json:1-8` | Re-download de assets |
| P7 | 🟠 | `limit=99999` em `/carteirinhas/` (over-fetch) | `GestaoTerapias.jsx:427` | Centenas de KB/req |
| P8 | 🟡 | IPASGO REST escreve `base_guias` (egress duplo) + race com hub | `Local_worker/Worker/6-ipasgo/infra/supabase_store.py` | 2× escrita |
| P9 | 🟡 | `export/fature` sem `defer(result_data)` (traz MBs de JSON) | `backend/routes/jobs.py:729` | MBs por export |
| P10 | 🟡 | Redis `maxmemory 128mb` (apertado) + `allkeys-lru` | `docker-compose.yml:8` | Evict de chaves quentes |

### 3.5 Modularidade / Clean Code — Top findings

| # | Finding | Ação |
|---|---------|------|
| M1 | God modules (guias_sync 82KB, agendamentos 55KB) | Quebrar por responsabilidade |
| M2 | ORM triplicado (3 cópias) | Extrair `shared_models` package versionado |
| M3 | Magic numbers de convênio (6, 100, 2, 3, 101) espalhados | Criar `enums.ConvenioId` |
| M4 | Duplicação de lógica de credenciais (3x em `job_service.py`) | Extrair `CredentialInjector` |
| M5 | ~250 arquivos "lixo" (scratch_debug_*.html 39MB, scripts/, db_debug_worker.log) | `.gitignore` + purge |
| M6 | Sem Alembic; migrations manuais com colisão de prefixo | Adotar Alembic |
| M7 | Sem TypeScript no frontend; sem PropTypes | Migrar para TS (incremental) |
| M8 | `console.error/log` em produção (70 ocorrências) | Logger estruturado + strip em build |
| M9 | `framer-motion` instalado mas não usado (5.4MB) | Remover dep morta |
| M10 | Sem error boundary global no frontend | Adicionar wrapper em `App.jsx` |

---

## 4. Iniciativas por Sprint

Cada Sprint tem: **Objetivo**, **Tasks Dev Sênior** (granulares, TDD quando aplicável), **Critérios de Aceite QA**, **Definição de Pronto (DoD)**.

> **Convenção de Tasks:** `S{sp}.{seq}` — ex.: `S1.01`. Cada task cita arquivos (`path:line`) e o critério de aceite é mensurável.

---

### 🚨 SPRINT S1 — Resposta a Incidente de Segurança (P0, 24-48h)

**Objetivo:** Conter o vazamento ativo, rotacionar secrets, purgar histórico. **Esta sprint NÃO tem feature — só contenção.**

**DoD:** Todos os secrets rotacionados; `.env` removidos do histórico de TODOS os repositórios; logs sensíveis purgados; painel de incidente documentado; comunicação à ANPD preparada (se aplicável).

#### Tasks Dev Sênior — S1

- [ ] **S1.01 — Inventariar e rotacionar TODOS os secrets vazados**
  - Arquivos fonte: `backend/.env`, `backend_worker/.env`, `Local_worker/.env`, `Local_worker/BaseGuias_backend.env`, `frontend/clmf_hub_unimed-backend.env`
  - Rotacionar (painel Supabase + Google Cloud Console + Doppler/Secrets Manager):
    1. Senha do role `postgres` (ambos projetos Supabase: `ourddwzetcbdjnbvamgj`, `sutmrxreyfgsgofslrjj`)
    2. `service_role` keys (revogar e reemitir)
    3. `FERNET_SECRET` (rotação implica re-encriptar `user_convenios.senha_criptografada` — criar migration de re-encrypt)
    4. `GEMINI_API_KEYS` (revogar a atual: `<REDACTED>`)
    5. `JWT_SECRET`, `BPO_API_KEY`, `API_TOKEN`, `INTERNAL_TOKEN` (gerar novos aleatórios de ≥32 bytes)
  - Em `backend/dependencies.py:9`, `backend_worker/dependencies.py:7,44`, `backend_worker/routes/internal.py:33`, `backend/services/job_service.py:11` — **remover todos os defaults hardcoded**; lançar `RuntimeError` se env faltar.

- [ ] **S1.02 — Purgar `.env` e logs do histórico Git**
  - Para cada repo (`backend/`, `backend_worker/`, `Local_worker/`, `frontend/`):
    ```bash
    git filter-repo --path .env --path BaseGuias_backend.env \
      --path clmf_hub_unimed-backend.env --path db_debug_worker.log \
      --path dispatcher_debug.txt --path scratch_debug_requests.html \
      --path scratch_debug_selenium.html --invert-paths
    git push --force-with-lease origin --all
    ```
  - Após force-push, **invalidar caches/refs antigas** (GitHub: contato p/ GC; ou mirror novo).
  - Atualizar `.gitignore` de cada repo para incluir os padrões acima (validar com `git check-ignore`).

- [ ] **S1.03 — Remover logger que excreva connection string**
  - `Local_worker/Worker/database.py:28-30` — deletar as 3 linhas que escrevem `db_debug_worker.log`.
  - Deletar arquivos físicos: `db_debug_worker.log` (root, backend, backend_worker, Local_worker — 4 cópias), `dispatcher_debug.txt`, `dispatcher_err.log`, `server_900*.log`.
  - Adicionar ao `.gitignore` global.

- [ ] **S1.04 — Bloquear commits futuros de secrets (pre-commit + CI)**
  - Adicionar `pre-commit` hook com `gitleaks` (regra para `postgres://`, `eyJ` JWT, `AIza` Google, `Fernet`, literais de secrets — valores omitidos deste documento).
  - CI: step `gitleaks detect --source . --report-path leaks.json` com `fail-on: any`.
  - Arquivo `.pre-commit-config.yaml` na raiz do monorepo.

- [ ] **S1.05 — Documentar incidente (art. 48 LGPD)**
  - Criar `docs/incidentes/2026-07-27-vazamento-secrets.md` com: data, escopo, dados afetados, medidas tomadas, comunicação ao titular (se necessário), plano de remediação.
  - Avaliar necessidade de notificação à ANPD (prazo razoável — art. 48).

#### Critérios de Aceite QA — S1
- [ ] **QA-S1.01** — `git log --all -- .env` retorna vazio em TODOS os 4 repos.
- [ ] **QA-S1.02** — `grep -rn "<literais dos secrets rotacionados>"` em todo o monorepo retorna 0 resultados (após rotação; literais omitidos deste documento).
- [ ] **QA-S1.03** — Nenhum arquivo `db_debug_worker.log` ou `dispatcher_debug.txt` existe em disco após build/run.
- [ ] **QA-S1.04** — Tentar commitar um `.env` fake → pre-commit bloqueia.
- [ ] **QA-S1.05** — App sobe com `.env` ausente e **falha com mensagem clara** (não usa default).
- [ ] **QA-S1.06** — Documento de incidente revisado por DPO/legal.

---

### SPRINT S2 — Isolamento de Autenticação e Webhooks (P0)

**Objetivo:** Eliminar backdoors (`BPO_API_KEY` admin), assinar webhooks com HMAC, fechar SSRF, remover defaults de secrets, adicionar rate limiting.

**DoD:** Nenhum token estático concede admin; webhooks só aceitos com assinatura válida + timestamp < 5min; `webhook_url` fixo por env; `/login` rate-limited; endpoints admin protegidos.

#### Tasks Dev Sênior — S2

- [ ] **S2.01 — Remover `BPO_API_KEY` estático-admin**
  - `backend_worker/dependencies.py:44-46` — remover o branch que retorna `CurrentUser(is_admin=True)` para a BPO key.
  - Criar role service-to-service dedicada: `ServiceClient(scope="worker:submit_result")` emitida por JWT curto (5min) assinado pelo hub, NUNCA admin.
  - O hub, ao chamar o worker, obtém esse JWT via endpoint `POST /auth/service-token` (interno, mTLS ou shared-secret rotativo).

- [ ] **S2.02 — Implementar HMAC-SHA256 em webhooks (ambos os lados)**
  - Novo módulo `backend/security/webhook_signing.py`:
    ```python
    import hmac, hashlib, time
    def sign(payload: bytes, secret: bytes) -> str:
        ts = str(int(time.time()))
        msg = ts.encode() + b"." + payload
        sig = hmac.new(secret, msg, hashlib.sha256).hexdigest()
        return f"t={ts},v1={sig}"
    def verify(payload: bytes, header: str, secret: bytes, max_age: int = 300) -> bool:
        # parse t=,v1= ; reject if ts older than max_age ; compare_digest
    ```
  - Hub (`backend/routes/jobs.py:989-1083`, `main.py:106-136`): exigir header `X-Hub-Signature-256`, rejeitar 401 se inválido/ausente.
  - Worker (`backend_worker/routes/internal.py:12-26` `send_webhook_task`): assinar todo payload enviado ao hub.
  - **Remover `webhook_url` de `job.params`** — fixar em `BACKEND_HUB_WEBHOOK_URL` (env). Em `internal.py:137-151, 205-219` substituir `job.params.get("webhook_url")` pela env var.

- [ ] **S2.03 — Fechar SSRF do webhook (defense-in-depth)**
  - Criar `backend_worker/security/url_guard.py` com allowlist de hosts (apenas o host do hub). Antes de qualquer `requests.post(webhook_url, ...)`, validar `urlparse(webhook_url).hostname in ALLOWED_HOSTS` e scheme in `{https}`.
  - Resolver DNS e bloquear IPs privados (RFC1918, 169.254.0.0/16, 127.0.0.0/8) — proteção contra DNS rebinding.
  - Aplicar também em `backend/routes/jobs.py:82-138` (`download_evoluir_pdf_auth`) — usar allowlist de domínios de convênios, não substring.

- [ ] **S2.04 — Rate limiting em `/api/auth/login` e endpoints sensíveis**
  - Adicionar `slowapi` (`pip install slowapi`) no backend.
  - `backend/routes/auth.py:15` — `@limiter.limit("5/minute; 20/hour")` por IP + por username.
  - Adicionar limiter global default `100/minute` por IP.
  - Configurar storage Redis (reaproveitar `TenantCache` Redis connection).

- [ ] **S2.05 — Proteger endpoints admin/debug**
  - `backend/routes/debug_optimization.py:11`, `metrics.py:27,38`, `workers.py:20` — adicionar `Depends(get_current_admin)`.
  - Em produção, desabilitar `/api/debug/*` via feature flag `ENABLE_DEBUG_ENDPOINTS=false` (default false).

- [ ] **S2.06 — Hardening de uploads**
  - `backend/routes/jobs.py:141-162` e `protocolo_service.py:138`:
    - Limitar tamanho: `MAX_UPLOAD_BYTES = 10 * 1024 * 1024` (10MB). Usar `await upload_file.read(MAX + 1)` e rejeitar se exceder.
    - Validar magic bytes com `python-magic` (PDF = `%PDF`, Excel/XLSX = `PK\x03\x04`).
    - Sanitizar filename com `werkzeug.utils.secure_filename` (não basta prefixar UUID).

- [ ] **S2.07 — Mover JWT do frontend para HttpOnly cookie**
  - `frontend/src/pages/Login.jsx:21-37` — receber `Set-Cookie` do backend (`HttpOnly; Secure; SameSite=Strict; Path=/`).
  - `frontend/src/services/api.js:8-19` — remover leitura de `localStorage.getItem('token')`; axios envia cookie automaticamente com `withCredentials: true`.
  - Backend: emitir cookie na resposta de `/auth/login`, adicionar CSRF token (double-submit) para rotas non-GET.
  - Remover `is_admin` de localStorage — derivar do endpoint `/auth/me` em cada render.

- [ ] **S2.08 — CORS estrito**
  - `backend_worker/main.py:14-23` — substituir `"*"` por lista explícita de origens permitidas (apenas o hub). Manter `allow_credentials=True` apenas se necessário.
  - `backend/main.py:22-39` — garantir que `allow_origins` vem de env `CORS_ORIGINS` (lista), nunca wildcard em prod.

#### Critérios de Aceite QA — S2
- [ ] **QA-S2.01** — POST para `/api/jobs/{id}/result` sem header `X-Hub-Signature-256` → 401.
- [ ] **QA-S2.02** — POST com assinatura inválida → 401. Com assinatura válida e timestamp > 5min → 401.
- [ ] **QA-S2.03** — `job.params.webhook_url = "http://169.254.169.254/latest/meta-data"` → worker recusa (URL guard).
- [ ] **QA-S2.04** — 6 tentativas de login falhas em 1 min a partir do mesmo IP → 429 na 6ª.
- [ ] **QA-S2.05** — `BPO_API_KEY` antigo não autentica mais; novo service token JWT (5min) funciona.
- [ ] **QA-S2.06** — `localStorage.getItem('token')` retorna `null` no browser pós-login; cookie HttpOnly presente.
- [ ] **QA-S2.07** — `localStorage.setItem('is_admin','true')` não destrava rotas admin (UI consulta `/auth/me`).
- [ ] **QA-S2.08** — Upload de 50MB → 413. Upload de `.exe` renomeado `.pdf` → 400 (magic bytes).
- [ ] **QA-S2.09** — `/api/debug/force-db-indexes` sem admin → 403.

---

### SPRINT S3 — Isolamento Arquitetural Worker ⇔ Hub (TaaS real) (P0)

**Objetivo:** Quebrar o acoplamento DB entre hub e worker. O worker passa a ser um serviço TaaS que recebe 100% dos dados via `params` (sem ler `public.*`) e responde só via webhook.

**Decisão arquitetural (PO):** Escolher uma das duas opções abaixo (recomendada: **Opção B** por isolamento máximo com esforço controlado).

- [ ] **DECISÃO PO — Escolher estratégia de isolamento** (use `AskUserQuestion` antes do S3 iniciar):
  - **Opção A (mesmo projeto, roles distintas):** criar roles `hub_app` e `worker_app` no mesmo projeto Supabase, com `GRANT/REVOKE` por schema. Menor esforço, menor isolamento.
  - **Opção B (projetos Supabase distintos) — RECOMENDADA:** provisionar Project B "worker", mover schema `worker` para lá. Hub e worker só conversam por HTTP+HMAC. Isolamento máximo.

#### Tasks Dev Sênior — S3 (Opção B)

- [ ] **S3.01 — Provisionar Supabase Project B ("worker")**
  - Criar projeto, definir senha forte para `postgres`.
  - Criar role `worker_app` com `GRANT USAGE ON SCHEMA worker; GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA worker TO worker_app; REVOKE ALL ON SCHEMA public FROM worker_app;`.
  - Aplicar schema `worker` (DDL extraída de `backend_worker/models/worker.py` convertida para migration SQL).

- [ ] **S3.02 — Quebrar FKs cross-schema no hub**
  - `backend/models.py:74,88,165,212,231,326` — remover `ForeignKey('worker.jobs.id')` e similares. Substituir por coluna `external_job_ref TEXT` (string, sem constraint).
  - Migration: `ALTER TABLE ... DROP CONSTRAINT ... ; ALTER TABLE ... ALTER COLUMN depending_id TYPE text;`.

- [ ] **S3.03 — Hub para de ler/escrever `worker.jobs` diretamente**
  - `backend/services/guias_sync_service.py:108,687,698,934,1172,1209,1228,1635` — substituir todas as escritas em `worker.jobs` por chamada HTTP `POST {WORKER_API_URL}/api/v1/jobs` (assinada HMAC).
  - Substituir leitura `worker.jobs` por `GET {WORKER_API_URL}/api/v1/jobs/pending-results`.
  - Remover import de `Job`/`Log`/`Worker` de `backend/models.py`.

- [ ] **S3.04 — Scraper para de ler `public.user_convenios`**
  - Para cada scraper em `Local_worker/Worker/{1-bradesco,2-unimed_anapolis,3-unimed_goiania,6-ipasgo,8-sulamerica,9-amil,100-evoluir,101-aba_clmf}/`:
    - Remover `from models import UserConvenio` e qualquer `db.query(UserConvenio)`.
    - Receber `login`, `senha_criptografada`, `cod_prestador` 100% via `params` do job (já enviado pelo hub hoje — confirmar que o hub inclui tudo em `params`).
  - `Local_worker/Worker/models.py` — remover modelos `public` (User, UserConvenio, Carteirinha, BaseGuia, Agendamento, Convenio, etc.). Manter apenas modelos `worker.*`.
  - Adicionar **teste de isolamento** (`tests/test_no_public_import.py`): grep no código do worker proíbe `public.` e `UserConvenio` em qualquer arquivo sob `Local_worker/Worker/`.

- [ ] **S3.05 — Scraper IPASGO para de escrever direto em `public.base_guias`**
  - `Local_worker/Worker/6-ipasgo/infra/supabase_store.py:9-35` — **deletar** este módulo. O scraper retorna `result_data` no payload do webhook; o hub persiste via `bulk_upsert_guias_from_json` (já existe em `guias_sync_service.py:203-540`).

- [ ] **S3.06 — Consolidar ORM em `shared_models` package**
  - Criar package Python `agenda_hub_shared` (versionado, instalável via pip/git) com:
    - `shared_models/worker.py` (modelos `worker.*` — única fonte)
    - `shared_models/enums.py` (`ConvenioId` enum: IPASGO=6, EVOLUIR=100, UNIMED_GO=3, etc.)
    - `shared_models/webhook.py` (schemas Pydantic do payload webhook, alinhado com `docs/api_integration_guide.md`)
  - `backend_worker/models/worker.py` e `Local_worker/Worker/models.py` (parte worker) passam a importar de `agenda_hub_shared`. Hub importa só os schemas Pydantic do webhook.

- [ ] **S3.07 — Adicionar endpoint `/claim` no worker (substituir DB polling)**
  - `backend_worker/routes/jobs.py` — novo endpoint `POST /api/v1/jobs/claim`:
    ```python
    @router.post("/jobs/claim")
    def claim_job(worker_id: str, db: Session = Depends(get_db), _: str = Depends(verify_internal_token)):
        job = db.execute(text("""
            WITH next AS (
              SELECT id FROM worker.jobs
              WHERE status='pending' AND (locked_by IS NULL OR locked_by=:wid)
              ORDER BY priority DESC, created_at
              FOR UPDATE SKIP LOCKED LIMIT 1
            )
            UPDATE worker.jobs SET status='processing', locked_by=:wid, attempts=attempts+1
            WHERE id IN (SELECT id FROM next)
            RETURNING *
        """), {"wid": worker_id}).fetchone()
        return job
    ```
  - Dispatcher (`Local_worker/Worker/dispatcher.py:807`) passa a chamar `/claim` em vez de pollar DB. Worker mantém seu próprio Redis para dedup/lock distribuído.

#### Critérios de Aceite QA — S3
- [ ] **QA-S3.01** — `grep -rn "UserConvenio\|user_convenios\|public\." Local_worker/Worker/` retorna 0 resultados.
- [ ] **QA-S3.02** — Job criado no hub → aparece no worker via HTTP (não via DB compartilhado).
- [ ] **QA-S3.03** — Scraper IPASGO executa `op11_import_guias_api` → resultado chega ao hub via webhook → hub persiste em `public.base_guias`. Validar que `supabase_store.py` não foi chamado.
- [ ] **QA-S3.04** — Desconectar DB do worker do DB do hub (conexões apontam para projetos distintos) — ambos continuam funcionando.
- [ ] **QA-S3.05** — `python tests/test_no_public_import.py` passa no CI.
- [ ] **QA-S3.06** — Dispatcher chama `POST /api/v1/jobs/claim` (grep em `dispatcher.py` confirma); não há mais `SELECT ... FOR UPDATE` no código do dispatcher.

---

### SPRINT S4 — RLS Real e Multitenancy enforced (P0)

**Objetivo:** Garantir que o isolamento multi-tenant seja enforceado no banco, não só em Python.

**DoD:** Mesmo que uma rota esqueça o `filter(user_id==)`, o DB retorna 0 linhas de outro tenant.

#### Tasks Dev Sênior — S4

- [ ] **S4.01 — Adotar Alembic para migrations**
  - `pip install alembic`; `alembic init backend/migrations_alembic`.
  - Importar `Base.metadata` em `env.py`. Gerar migration inicial `alembic stamp head` sobre o schema atual.
  - Mover os 78 arquivos `.sql` manuais para `backend/migrations_legacy/` (referência histórica).

- [ ] **S4.02 — Criar role `hub_app` não-privilegiada**
  - SQL (via migration Alembic):
    ```sql
    CREATE ROLE hub_app NOLOGIN;
    GRANT USAGE ON SCHEMA public TO hub_app;
    GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO hub_app;
    GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO hub_app;
    ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO hub_app;
    ```
  - Backend troca para `DATABASE_URL` com user `hub_app` (não mais `postgres`/service_role).

- [ ] **S4.03 — Reescrever RLS policies com `auth.uid()` / `app.user_id`**
  - Drop das policies `USING (true)` (`migrations/0066_indices_unique_rls.sql:78-100`).
  - Para cada tabela multi-tenant (`carteirinhas`, `base_guias`, `agendamentos`, `user_convenios`, `lotes`, `protocolo_*`, `relatorios_*`, `solicitacoes`):
    ```sql
    CREATE POLICY tenant_isolation ON carteirinhas
      FOR ALL TO hub_app
      USING (user_id = current_setting('app.user_id', true)::int)
      WITH CHECK (user_id = current_setting('app.user_id', true)::int);
    ```
  - Em `backend/database.py`, antes de cada query, o backend executa `SET LOCAL app.user_id = :uid` dentro da transação (via SQLAlchemy `event.listens_for(Engine, "begin")`).
  - Para Admin: role separada `hub_admin` com policy `USING (true)` — só atribuída a contas explicitamente admin.

- [ ] **S4.04 — Sanitizar campo `is_admin`**
  - `backend/models.py:36` — `is_admin` vem do DB via `/auth/me`, nunca confiável do JWT para rotas que bypassam RLS.
  - Admin usa role DB `hub_admin` (não a `hub_app`). Logout invalida a sessão.

- [ ] **S4.05 — Adicionar `access_audit` (trilha imutável)**
  - Nova tabela:
    ```sql
    CREATE TABLE access_audit (
      id BIGSERIAL PRIMARY KEY,
      actor_user_id INT NOT NULL,
      action TEXT NOT NULL,        -- 'read_paciente', 'export_guia', 'login', ...
      resource_type TEXT,
      resource_id TEXT,
      phi_fields TEXT[],           -- quais campos PII/PHI foram tocados
      ip TEXT, user_agent TEXT,
      created_at TIMESTAMPTZ DEFAULT now()
    );
    ```
  - Middleware FastAPI registra leitura de endpoints `/pacientes/*`, `/guias/*`, exports, login. Append-only (REVOKE UPDATE/DELETE).

#### Critérios de Aceite QA — S4
- [ ] **QA-S4.01** — Conectar ao DB como `hub_app` com `app.user_id=5` e tentar `SELECT * FROM carteirinhas WHERE user_id=6` → 0 linhas.
- [ ] **QA-S4.02** — Rota `/api/agendamentos/` sem filtro de user_id (simular bug) ainda retorna só dados do tenant logado.
- [ ] **QA-S4.03** — `alembic upgrade head` e `alembic downgrade -1` funcionam idempotentemente.
- [ ] **QA-S4.04** — Após login, `access_audit` tem uma linha `action='login'`. Após GET `/guias/123`, uma linha `action='read_guia', resource_id='123', phi_fields=['paciente','carteirinha','cid']`.

---

### SPRINT S5 — LGPD: Cifragem, Consentimento, Direitos do Titular (P1)

**Objetivo:** Conformidade LGPD para dados de saúde.

**DoD:** PII cifrado em repouso; consentimento coletado; direitos do titular implementados; política de retenção ativa; DPIA documentado.

#### Tasks Dev Sênior — S5

- [ ] **S5.01 — Mover `FERNET_SECRET` para cofre**
  - Integrar `boto3` (AWS Secrets Manager) ou Doppler. `backend/security_utils.py` carrega chave do cofre em startup, com cache em memória (refresh 1h).
  - Rotação automática a cada 90 dias (Lambda/job). Migration de re-encrypt em janela de manutenção.

- [ ] **S5.02 — Cifrar colunas de PII/PHI**
  - Aplicar Fernet (ou `pgcrypto` se preferir DB-side) em:
    - `corpo_clinico.cpf` (`backend/models.py:442`)
    - `carteirinhas.paciente`, `carteirinhas.carteirinha`, `carteirinhas.cid`, `carteirinhas.codigo_beneficiario` (`backend/models.py:53-65`)
    - `agendamentos.Nome_Paciente`, `carteirinha` (`:460-461`)
    - `solicitacoes.paciente_CID` (`:157`)
    - `relatorios_*.nome_paciente` (`:641,675`)
  - Pseudonimizar CPF: armazenar `cpf_hash = hmac(salt, cpf)` (buscável) + `cpf_encrypted` (Fernet).
  - Migration com backfill (decrypt com chave atual, re-encrypt coluna a coluna).
  - Type decorator SQLAlchemy `EncryptedString` para transparência no código.

- [ ] **S5.03 — Coletar consentimento do paciente**
  - Nova tabela `consentimentos` (`paciente_id`, `finalidade`, `base_legal`, `consentido_em`, `revogado_em`, `ip`, `versao_termo`).
  - Fluxo no frontend: tela de consentimento (LGPD art. 8) ao cadastrar paciente, com versão do termo.
  - Antes de processar job que toque PHI, validar consentimento ativo.

- [ ] **S5.04 — Direitos do titular (arts. 18)**
  - `GET /api/pacientes/{id}/export` → JSON completo (portabilidade, art. 18 VIII).
  - `DELETE /api/pacientes/{id}/esquecimento` → cascade: `carteirinhas`, `base_guias`, `agendamentos`, `worker.jobs.params` (sanitizar), `access_audit` (anonimizar), `relatorios_*`. Log em `access_audit`.
  - `PUT /api/pacientes/{id}` → retificação (art. 18 III).
  - Rate limit + dupla confirmação + audit.

- [ ] **S5.05 — Política de retenção e purge**
  - Job semanal (`backend/services/retention_service.py`):
    - `worker.jobs` com `status in (success, error)` e `updated_at < now() - 90 days` → **sanitizar `params`** (remover `senha_criptografada`, `login`, `Carteira`, `paciente`) e marcar `params_purged=true`. Manter metadados para auditoria.
    - `worker.logs.message` > 1 ano → arquivar (compress + cifra) e delete.
    - `access_audit` > 5 anos → archive.
  - Documentar retenção em `docs/RETENCAO_DADOS.md`.

- [ ] **S5.06 — Parar/regularizar uso da Gemini com dados de saúde**
  - **Bloquear imediatamente** `backend/services/gemini_client.py` e `relatorios_rm_service.py` se enviando PHI.
  - Migrar para: (a) Vertex AI com "Data Governance" e termos B2B (sem treino); ou (b) modelo on-premise (Ollama); ou (c) OCR local (`tesseract`) + extração regex.
  - Antes de reativar: assinar DPA com Google, registrar SCC, atualizar política de privacidade.

- [ ] **S5.07 — Política de Privacidade + Termo de Uso + DPIA**
  - Frontend: `/privacidade` e `/termos` (páginas públicas).
  - DPIA em `docs/DPIA.md` (art. 38): descrição do processamento, riscos, mitigações.
  - Contratos de operador com cada portal raspado (Unimed, IPASGO, Bradesco, Amil, Sulamérica, Evoluir).

#### Critérios de Aceite QA — S5
- [ ] **QA-S5.01** — `SELECT cpf FROM corpo_clinico` retorna ciphertext; aplicação descriptografa transparentemente.
- [ ] **QA-S5.02** — Busca por CPF funciona via `cpf_hash` (não via texto).
- [ ] **QA-S5.03** — `FERNET_SECRET` não está em nenhum `.env` (carregado do cofre).
- [ ] **QA-S5.04** — `DELETE /pacientes/123/esquecimento` → todas as tabelas relacionadas não têm mais o paciente; `access_audit` registra a ação.
- [ ] **QA-S5.05** — Job de retenção roda e reduz `worker.jobs.params` após 90 dias.
- [ ] **QA-S5.06** — Após S5.06, nenhuma requisição à Gemini contém `nomeBeneficiario`/`carteira` (validar com proxy de saída / log de payload redact).
- [ ] **QA-S5.07** — Páginas `/privacidade` e `/termos` publicadas; DPIA revisado por legal.

---

### SPRINT S6 — Performance: Cache 3 Camadas + Egress (P1)

**Objetivo:** Reduzir egress do Supabase ≥70%, melhorar latência percebida, eliminar loops ineficientes.

**DoD:** Pollings substituídos por cache/Realtime; Redis cobre ≥12 endpoints com TTL adequado; CDN com cache headers; `QueuePool` reduz handshakes; loops trocados por `LISTEN/NOTIFY`.

#### Tasks Dev Sênior — S6

- [ ] **S6.01 — Decorador `@cached` central**
  - `backend/cache.py` — adicionar:
    ```python
    def cached(resource: str, ttl: int):
        def deco(fn):
            @wraps(fn)
            async def wrapper(*args, tenant_id: int, query_params: dict, **kw):
                hit = cache.get(tenant_id, resource, query_params)
                if hit is not None: return hit
                val = await fn(*args, **kw)
                cache.set(tenant_id, resource, query_params, val, ttl)
                return val
            return wrapper
        return deco
    ```
  - Aplicar em: `convenios` (TTL 1800s), `unidades` (3600s), `motivos_faltas` (3600s), `prio_rules` (600s), `lotes` (30s), `protocolo/lotes/{id}/status` (10s/60s), `logs` (60s), `metrics` (60s).
  - Invalide em mutações: `cache.invalidate_tenant(user_id)` após POST/PUT/DELETE relevantes.

- [ ] **S6.02 — Reescalar TTLs e adicionar cache a `agendamentos`**
  - `dashboard` 10s → 30s; `jobs` 15s → 30s; `guias` 30s → 60s.
  - `agendamentos` KPIs: cache separado (chave `kpi:agendamentos:{user_id}:{filtros_hash}`) TTL 30s. Manter o fetch de linhas sem cache (mutável).

- [ ] **S6.03 — Substituir `run_guias_sync_loop` (5s) por `LISTEN/NOTIFY`**
  - Worker, ao completar job, executa `NOTIFY job_completed, payload` (via psycopg2 listen) — ou, mais simples, o webhook do hub chama `sync_completed_worker_jobs(db)` diretamente em `BackgroundTask` (já parcialmente feito em `dashboard.py:30`).
  - Remover o `while True: sleep(5)` em `backend/main.py:61-72`. O sync passa a ser **event-driven**.

- [ ] **S6.04 — Conexão DB: `QueuePool` em vez de `NullPool`**
  - Validar porta do pooler. Se 6543 (Supavisor): `QueuePool(pool_size=10, max_overflow=5, pool_recycle=1800, pool_pre_ping=True)`. Se 5432: idem + `prepare_threshold=None` removido.
  - Em `backend/database.py:28-36` e `backend_worker/database.py:14-19`.
  - Medir egress antes/depois (logs Supabase).

- [ ] **S6.05 — Redis tuning**
  - `docker-compose.yml:8` — `--maxmemory 512mb --maxmemory-policy allkeys-lfu`.
  - Provisionar Redis **separado** para o worker (Project B) com 256MB.

- [ ] **S6.06 — Headers de cache HTTP no frontend (Vercel)**
  - `frontend/vercel.json` — adicionar:
    ```json
    "headers": [
      { "source": "/assets/(.*)", "headers": [{ "key": "Cache-Control", "value": "public, max-age=31536000, immutable" }] },
      { "source": "/index.html", "headers": [{ "key": "Cache-Control", "value": "no-cache" }] },
      { "source": "/(.*)", "headers": [{ "key": "Strict-Transport-Security", "value": "max-age=63072000; includeSubDomains; preload" }, { "key": "Content-Security-Policy", "value": "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self' https://PRODUCAO_API" }, { "key": "X-Frame-Options", "value": "DENY" }, { "key": "X-Content-Type-Options", "value": "nosniff" }] }
    ]
    ```

- [ ] **S6.07 — Frontend: React Query + code splitting**
  - `npm i @tanstack/react-query`. Wrap `App` com `QueryClientProvider`, `staleTime` global (ex.: 30s para listagens, 5min para catálogos).
  - Substituir `useEffect+api.get` por `useQuery` nas 7 telas com polling. Manter polling só onde estritamente necessário.
  - `frontend/src/App.jsx:3-23` — converter imports para `React.lazy(() => import(...))` + `<Suspense>`. Manual chunk para `xlsx`: `vite.config.js` `manualChunks: { xlsx: ['xlsx'] }`.
  - Remover `framer-motion` (não usado) e avaliar `date-fns` (substituir por `Intl`).

- [ ] **S6.08 — WebSocket / Supabase Realtime para status de jobs**
  - `npm i @supabase/supabase-js`. Cliente no frontend escuta `postgres_changes` em `public.jobs` (UPDATE de `status`).
  - Substituir polling 3s/5s em `useProtocoloLote.js`, `Importacoes.jsx`, `PipelineAgendamentos.jsx` (status `processando`).
  - Reduz estimado 90-99% dos polls de status.

- [ ] **S6.09 — Otimizações de query pontuais**
  - `backend/routes/jobs.py:729` — `defer(Job.result_data)` em `export/fature`.
  - `backend/routes/agendamentos.py:243-302` — consolidar 5 counts em 1 `GROUP BY` ou `CASE WHEN` agregado.
  - `backend/services/cleanup_service.py:60-110` — projetar só colunas de `params` necessárias, não `Job.*`.
  - Frontend: trocar `/carteirinhas/?limit=99999` por paginação + virtual scroll.

#### Critérios de Aceite QA — S6
- [ ] **QA-S6.01** — Após hit de cache, latency do `/api/convenios/` < 20ms (vs 200ms+ antes).
- [ ] **QA-S6.02** — Egress Supabase (dashboard) caiu ≥70% após 7 dias de tráfego comparável (medir em GB).
- [ ] **QA-S6.03** — `grep "while True" backend/main.py` não retorna mais o sync loop de 5s.
- [ ] **QA-S6.04** — Conexões DB ativas estáveis (não há picos a cada 5s); pool size respeita `pool_size=10`.
- [ ] **QA-S6.05** — Lighthouse: bundle JS < 400KB inicial; `xlsx` carrega só em `GestaoTerapias`.
- [ ] **QA-S6.06** — `vercel.json` válido; headers `Cache-Control` presentes em `/assets/*`; CSP sem violações no console.
- [ ] **QA-S6.07** — Atualizar `jobs.status` no DB → frontend reflete em < 2s **sem polling** (via Realtime).
- [ ] **QA-S6.08** — `export/fature` de 1000 jobs não tras `result_data` (validar via `EXPLAIN`/log de query).

---

### SPRINT S7 — Modularidade, Clean Code, Documentação (P2)

**Objetivo:** Reduzir débito técnico, padronizar, documentar.

**DoD:** God modules quebrados; ORM único; enums centralizados; ~250 arquivos de lixo removidos; fluxos `.md` por convênio completos; documentação de arquitetura atualizada.

#### Tasks Dev Sênior — S7

- [ ] **S7.01 — Quebrar god modules**
  - `backend/services/guias_sync_service.py` (82KB) → dividir em:
    - `guias_sync/dispatcher.py` (orquestra sync)
    - `guias_sync/upsert.py` (`bulk_upsert_guias_from_json`)
    - `guias_sync/unlink.py` (`_unlink_guia_if_eligible`)
    - `guias_sync/convenio_resolver.py` (regras de mapeamento do `fluxos.md` §2)
  - `backend/routes/agendamentos.py` (55KB) → `routes/agendamentos/{list,create,update,pipeline,stats}.py`.
  - `backend/routes/jobs.py` (47KB) → `routes/jobs/{list,create,result,webhook,export}.py`.

- [ ] **S7.02 — Centralizar enums e constantes**
  - `backend/constants.py` (ou `agenda_hub_shared/enums.py`):
    ```python
    class ConvenioId(IntEnum):
        UNIMED_ANAPOLIS=2; UNIMED_GOIANIA=3; IPASGO=6
        SULAMERICA=8; AMIL=9; UNIMED_INTERCAMBIO=21
        IPASGO_GERAL=31; EVOLUIR=100; ABA_CLMF=101
    class JobStatus(str, Enum): PENDING="pending"; PROCESSING="processing"; SUCCESS="success"; ERROR="error"
    ```
  - Substituir todos os magic numbers (`6`, `100`, `2`, `3`, `101`) em `jobs.py`, `job_service.py`, migrations.

- [ ] **S7.03 — Extrair `CredentialInjector`**
  - `backend/services/job_service.py:58-67,109-118,172-181` (3x duplicado) → `backend/services/credential_injector.py` com função única `inject_credentials(job_params, user_convenio)`.
  - Remover typo `Profisisonal_NumerConselho` (manter alias p/ compat, mas adicionar campo correto).

- [ ] **S7.04 — TypeScript no frontend (incremental)**
  - `npm i -D typescript @types/react`. `tsconfig.json` com `allowJs: true, checkJs: false`.
  - Converter gradualmente: começar por `services/api.js → api.ts`, `hooks/*`, depois pages.
  - Adicionar PropTypes ou tipos para componentes não migrados.

- [ ] **S7.05 — Logger estruturado + PII sanitizer**
  - `pip install structlog`. Configurar JSON logs com redator de campos sensíveis (`senha*`, `cpf`, `carteira`, `token`, `password`).
  - Remover 70 `console.error/log` do frontend (replaced por wrapper `lib/log.ts` que no-op em prod).

- [ ] **S7.06 — Error boundary + UX de erro**
  - `frontend/src/components/ErrorBoundary.jsx` wrap em `App`. Substituir `alert`/`confirm` por modais (já existe `CheckBox`, `Card` — criar `Modal`, `ConfirmDialog`).

- [ ] **S7.07 — Purge de arquivos lixo**
  - Deletar (após backup): `backend/scratch_debug_*.html` (39MB), `backend/scratch/`, `backend/scripts/` (~110), `backend/test_scripts/`, `backend/node_modules/` (vazio), `backend/migrations/past_fixes/`, `backend/migrations/run_migration_45.py`, root `scratch/`, `Local_worker/dispatcher_debug.txt`, todos `*.log`, `*.metadata.json`, `*.resolved*` em `Local_worker/docs/`.
  - Atualizar `.gitignore` global.

- [ ] **S7.08 — Documentação de fluxos por convênio**
  - Para cada convênio em `Local_worker/docs/fluxos/{1-bradesco,100-evoluir,101-aba_clmf,2-unimed_anapolis,3-unimed_goiania,6-ipasgo,8-sulamerica,9-amil}/`:
    - Criar/atualizar `FLUXO.md` com: OPs suportadas, params obrigatórios/opcionais, payload de retorno, dependências entre OPs, variações known, riscos.
  - Consolidar `docs/api_integration_guide.md` (já existe) — validar que reflete o código pós-S3.
  - Criar `docs/ARCHITECTURE.md` (diagrama To-Be da §2) e `docs/SECURITY.md` (modelo de ameaças + mitigações).

#### Critérios de Aceite QA — S7
- [ ] **QA-S7.01** — Nenhum arquivo `.py` no backend > 1000 linhas.
- [ ] **QA-S7.02** — `grep -rn "= 6\b\|== 6\b\|= 100\b" backend/routes/ backend/services/` retorna 0 (todos via enum).
- [ ] **QA-S7.03** — `credential_injector.py` é a única fonte da lógica de credenciais.
- [ ] **QA-S7.04** — `tsc --noEmit` passa nos arquivos `.ts` migrados.
- [ ] **QA-S7.05** — Logs em prod não contêm `senha`, `cpf`, `carteira` (grep em sample).
- [ ] **QA-S7.06** — Erro em qualquer página mostra fallback UI (não tela branca).
- [ ] **QA-S7.07** — `du -sh backend/` reduzido em ≥30% (lixo removido); `.gitignore` cobre padrões.
- [ ] **QA-S7.08** — 8 arquivos `FLUXO.md` (1 por convênio) revisados e consistentes com `api_integration_guide.md`.

---

### SPRINT S8 — Observabilidade, Testes, CI/CD (P2)

**Objetivo:** Garantir qualidade contínua e detecção de incidentes.

**DoD:** Cobertura de testes ≥70% em módulos críticos; CI com gates (lint, test, gitleaks, typecheck); dashboards de erro/egress; alertas de segurança.

#### Tasks Dev Sênior — S8

- [ ] **S8.01 — Testes de segurança (pytest)**
  - `tests/test_webhook_signature.py` — S2.02.
  - `tests/test_rls_isolation.py` — S4.03 (simula 2 tenants, valida que nem SQL direto vazou).
  - `tests/test_url_guard.py` — S2.03 (SSRF).
  - `tests/test_no_public_import.py` — S3.04.
  - `tests/test_rate_limit.py` — S2.04.

- [ ] **S8.02 — Testes de integração E2E**
  - `tests/e2e/test_full_job_lifecycle.py` — cria job no hub → vai ao worker → scraper mock → webhook → persistência. Valida isolamento de schemas.
  - Playwright para frontend: login, criação de carteirinha, dashboard render.

- [ ] **S8.03 — CI pipeline**
  - GitHub Actions (ou equivalente):
    - `lint` (ruff + eslint)
    - `typecheck` (mypy gradual + tsc)
    - `test` (pytest + vitest)
    - `gitleaks` (bloqueia secrets)
    - `build` (docker build dos 3 serviços)
    - `bandit` (SAST Python)
    - `npm audit` / `pip-audit`
  - Gates: PR só mergeia com tudo verde + 1 review.

- [ ] **S8.04 — Observabilidade**
  - Integrar **Logfire** (ou OpenTelemetry + Grafana): traces no hub, worker, dispatcher.
  - Dashboard de egress Supabase (queries/hora, top queries).
  - Alertas: erro 5xx > 1%, latência p95 > 2s, falhas de webhook > 5/min, login falhado > 20/h.

- [ ] **S8.05 — Documentação operacional**
  - `docs/RUNBOOK.md` — como depurar job preso, como rotacionar Fernet secret, como reverter migration, como responder a incidente.
  - `docs/DEPLOY.md` — checklist de deploy (4 serviços + 2 Supabase + 2 Redis).

#### Critérios de Aceite QA — S8
- [ ] **QA-S8.01** — `pytest --cov=backend --cov-fail-under=70` passa.
- [ ] **QA-S8.02** — Pipeline CI verde em PR de exemplo; gitleaks bloqueia secret de teste.
- [ ] **QA-S8.03** — E2E job lifecycle verde.
- [ ] **QA-S8.04** — Trace de um job aparece end-to-end no Logfire.
- [ ] **QA-S8.05** — RUNBOOK cobre os 4 cenários; DEPLOY.md tem checklist executável.

---

## 5. Roadmap Visual (Gantt resumido)

```
Semana:   W1   W2   W3   W4   W5   W6   W7   W8   W9   W10  W11  W12
S1 ████                                       ← incidente (24-48h)
S2     ████████
S3         ████████████
S4             ████████
S5                 ████████████
S6                     ████████████
S7                         ████████████
S8                             ████████████
```

- **S1:** contenção imediata (paralelamente com S2 iniciar).
- **S2-S3:** são pré-requisitos de S4-S5 (não paralelizar).
- **S6-S7** podem ter overlap.
- **S8** é contínuo a partir de S2.

---

## 6. Matriz de Riscos

| Risco | Prob | Impacto | Mitigação |
|-------|------|---------|-----------|
| Rotação do `FERNET_SECRET` corrompe senhas de portais | Média | Alto | Migration de re-encrypt testada em staging; backup antes; rollback plan |
| RLS real quebra queries legacy (esqueceram `SET app.user_id`) | Alta | Médio | Test S4.02 + grayscale por tabela (ativar RLS tabela a tabela) |
| Worker em Supabase Project B aumenta custo | Alta | Médio | Avaliar tier; Project B pode ser Free/Pro pequeno |
| Migrar polling p/ Realtime quebra em browsers antigos | Baixa | Baixo | Manter fallback de polling com backoff exponencial |
| Purge de histórico Git força force-push → refs antigas em forks/mirrors | Média | Alto | Notificar colaboradores; considerar repositório novo ("cut-over") |
| Gemini desativada remove feature de extração de PDF | Alta | Médio | Migração prévia para OCR local ou Vertex AI (S5.06) |
| Scraper sem acesso a `user_convenios` quebra fluxo se hub não enviar `params` completos | Alta | Alto | Test S3.04 + checklist de OPs; validar todos os 8 convênios em staging antes de prod |

---

## 7. Critérios Globais de Aceite (Definition of Done do Programa)

- [ ] **Segurança:** 0 secrets no repo; 0 endpoints sem auth; webhooks assinados; RLS real ativo; upload validado.
- [ ] **Arquitetura:** Hub e Worker em projetos/roles DB distintos; scraper não acessa `public.*`; ORM único.
- [ ] **LGPD:** PII cifrado; consentimento coletado; direitos do titular funcionais; DPIA aprovado; política pública.
- [ ] **Performance:** Egress Supabase −70%; p95 latency < 500ms; bundle inicial < 400KB.
- [ ] **Modularidade:** 0 arquivos > 1000 linhas; enums centralizados; lixo removido; fluxos documentados.
- [ ] **Qualidade:** Cobertura ≥70%; CI verde; observabilidade ativa; RUNBOOK publicado.

---

## 8. Como usar este plano (guia para os Squads)

1. **PO + Tech Lead:** leiam §0-§2. Validem a decisão de S3 (Opção A vs B) via `AskUserQuestion`.
2. **Dev Sênior (Backend):** executam S1 → S2 → S3 → S4 → S5 → S6 (ordem obrigatória). Cada task é atômica; commit por task.
3. **Dev Sênior (Frontend):** podem começar S2.07 (cookie), S6.06-S6.08 (cache/Realtime), S7.04 (TS) em paralelo com backend após S1.
4. **QA Tester:** para cada Sprint, executam os `QA-S{N}.{seq}` listados. Bloqueiam merge se falhar. Usam `superpowers:test-driven-development` ao adicionar novos testes.
5. **DevOps:** S1.04 (pre-commit/CI), S6.04 (pool), S6.05 (Redis), S8.03 (CI), S8.04 (observabilidade).
6. **DPO/Legal:** S1.05 (incidente), S5.03 (consentimento), S5.07 (Política/DPIA/contratos).

---

## 9. Anexos — Referências rápidas

### 9.1 Mapa de secrets a rotacionar (S1.01)

| Secret | Local | Ação |
|--------|-------|------|
| `<REDACTED>` (senha postgres) | 4 `.env`, 4 `db_debug_worker.log` | Rotacionar no painel Supabase |
| `service_role` key (projeto ourddwzetcbdjnbvamgj) | `backend/.env:7`, `Local_worker/.env:6` | Revogar + reemitir |
| `service_role` key (projeto sutmrxreyfgsgofslrjj) | `frontend/clmf_hub_unimed-backend.env`, `Local_worker/BaseGuias_backend.env` | Revogar + reemitir |
| `GEMINI_API_KEYS=<REDACTED>` | `Local_worker/.env:14`, `backend/.env:14` | Revogar no Google Cloud |
| `FERNET_SECRET=<REDACTED>` | 4 `.env` | Rotacionar + migration re-encrypt |
| `JWT_SECRET=<REDACTED>` (default) | `backend/dependencies.py:9`, `backend_worker/dependencies.py:7` | Gerar novo 32+ bytes |
| `BPO_API_KEY=<REDACTED>` (default) | `backend_worker/dependencies.py:44`, `backend/services/job_service.py:11` | Remover (S2.01) |
| `API_TOKEN=<REDACTED>` (default) | `backend_worker/routes/internal.py:33`, 3 `.env` | Gerar novo |

### 9.2 Arquivos "lixo" para purge (S7.07)

```
backend/scratch_debug_requests.html          (20.8 MB)
backend/scratch_debug_selenium.html          (19.6 MB)
backend/db_debug_worker.log
backend/scratch/                              (~30 scripts)
backend/scripts/                              (~110 scripts)
backend/test_scripts/
backend/node_modules/                         (vazio)
backend/migrations/past_fixes/
backend/migrations/run_migration_45.py
backend/__pycache__/, .pytest_cache/
backend_worker/db_debug_worker.log
Local_worker/db_debug_worker.log              (1108 linhas c/ senha)
Local_worker/dispatcher_debug.txt             (32 MB)
Local_worker/dispatcher_err.log
Local_worker/server_900*.log
Local_worker/facplan_faturamento.html
Local_worker/faturamento_atendimentos_controller.js
Local_worker/js_page.js (1 MB), repositories.js (252 KB)
frontend/build_err.txt, status.txt
root/scratch/, root/db_debug_worker.log, root/dispatcher_debug.txt
root/uploads/                                 (se não usado)
*.metadata.json, *.resolved, *.resolved.*     (Local_worker/docs/)
```

### 9.3 Endpoints a proteger (S2.05)

| Endpoint | Auth atual | Auth alvo |
|----------|-----------|-----------|
| `POST /api/debug/force-db-indexes` | nenhuma | admin + flag |
| `GET /api/metrics/`, `/api/metrics/summary` | nenhuma | admin |
| `POST /api/workers/heartbeat` | nenhuma | internal token |
| `POST /api/jobs/{id}/result` | nenhuma | HMAC |
| `POST /api/jobs/webhook` | nenhuma | HMAC |
| `POST /api/auth/login` | nenhuma (esperado) | rate limit |

### 9.4 Mapa de OPs por convênio (S7.08 — documentar cada uma)

| Convênio | id | OPs |
|----------|----|----|
| Unimed Anápolis | 2 | op1_consulta, op2_captura, op3_execucao |
| Unimed Goiânia | 3 | op1_consulta, op2_captura, op3_execucao |
| IPASGO | 6 | op1_autorizar_facplan, op3_import_guias, op4_confirma_guia, op5_impress_guia, op6_check_baixados, op7_fat_facplan, op11_import_guias_api, op12_impressao_api, op13_criar_lote, op13_poll, op14_cancelar_lote |
| Sulamérica | 8 | (documentar) |
| Amil | 9 | (documentar) |
| Unimed Intercâmbio | 21 | (documentar) |
| IPASGO Geral | 31 | (documentar) |
| Evoluir | 100 | op1_importPacientes, op3_ListarPTS |
| ABA-CLMF | 101 | op0_login, op1_importar_agendamentos, op2_consultar_carteirinha, op3_confirmar_agendamento, op4_registrar_falta, op5_remover_falta, **op6_atualizar_rc** (novo — grava RC + baixa PDF; replica de `clmf_hub_basic/worker/Worker/clmf_scraper.py`) |
| Bradesco | (nome) | (documentar) |

---

**Fim do plano.** Próximo passo: o agente executor deve (1) confirmar com PO a decisão S3 Opção A vs B via `AskUserQuestion`, (2) iniciar S1 imediatamente (não há bloqueador), (3) seguir a ordem S1 → S2 → S3 → ... Para executar task-a-task, usar a skill `superpowers:subagent-driven-development` (subagente fresco por task + review em 2 estágios).

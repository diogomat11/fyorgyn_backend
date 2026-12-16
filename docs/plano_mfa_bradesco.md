# PLANO DE ARQUITETURA — Bradesco: MFA Interativo + Frota Dedicada + Sessão Viva (07h–21h)

> Data: 2026-10-20 · Status: **RASCUNHO aguardando kickoff** · Fonte: solicitação do PO + análise de código com causas-raiz verificadas (backend, backend_worker, Local_worker, frontend)
> Decisões validadas com o PO: (1) MFA resolvido por código interativo com o usuário dono da OP, timeout de 5 min → `error`; (2) frota escala até 10 servers com **2 exclusivos Bradesco**, configuráveis, mantendo afinidade por usuário; (3) servers dedicados mantêm **refresh na página a cada 1 min** mesmo ociosos, dentro da janela configurável (default 07h–21h), para não perder a sessão; (4) fechamento/logout silencioso do driver **somente** por ociosidade **fora** da janela — dentro dela nunca derrubamos sessão logada.

## STATUS DE EXECUÇÃO (2026-10-21)

- ✅ **SPIKE-01 FECHADO (PO 2026-10-21)**: MFA tem **validade de 24h** server-side (1x/dia/usuário); seletores reais do Faturi: input `//*[@id="code"]` · botão `//*[@id="kc-form-buttons"]/input` (Keycloak). Autorize permanece **sem MFA** e com credencial própria distinta do Faturi (erro *"Usuário ou senha inválido(s)"* observado no spike; form do autorize agora posta para `/autenticadorOrizon/migracao`).
- ✅ **FASES A/B/C IMPLEMENTADAS (release 2026-10-21 — CHANGELOG)**: migration 0113 aplicada · endpoints MFA no hub (+`GET /jobs/mfa/pending`) · `core/exceptions.py` + `core/mfa_helper.py` + MFA no `op0_login` fature · erros MFA fatais no dispatcher e no retry interno · frontend com `MfaWatcher` global no MainLayout (cobre lotes da Importações) · OP1 fature reescrita com cascata reg_ans×status + timeouts em camadas + `SessionExpiredError` · escada de recuperação no `core/scraper.py` (re-login → reciclar driver). QA: 24 testes novos (suíte 183 passed), build OK.
- 🔎 **Auditoria (etapa 0)**: jobs 20614–20628 "não localizadas" → causa-raiz **confirmada**: `Raw Resposta: Authentication failed` nas 3 chamadas (sessão do Faturi expirada tratada como lista vazia). Corrigido nesta release.
- ⏳ **Pendências**: QA manual E2E com portal real (MFA correto/errado/timeout/cancel + reexecução das guias) · FASE 3 (frota dedicada 9007/9008) · FASE 4 (sessão viva: refresh 60s na janela 07h–21h, fim do logoff gracioso no fechamento, badge GUI) — **não incluídas nesta onda**.

## STATUS DE EXECUÇÃO (2026-10-20) — histórico do spike

- 🟡 **SPIKE-01 parcial executado (22h17)** via `Local_worker/scripts/spike_mfa_bradesco.py` (headless off): **login Faturi OK sem MFA** (`diogomat11` → `portal.orizon.com.br/fature/prestador.html#/dashboard`). Como o usuário já havia logado no dia, o portal não re-solicitou o código → **MFA aparenta ser 1x/dia server-side, por conta — não cookie de dispositivo** (driver novo em `--incognito`, cookies zerados, não pediu). Home autenticada do Fature para o keep-alive: URL do dashboard acima.
- 🟡 **Autorize (Polimed) permanece inalterado — sem MFA** (PO 2026-10-20): o MFA é fenômeno do **Faturi**. Bônus do spike: o login Autorize com a senha do Faturi devolve *"Usuário ou senha inválido(s)"* (`span.erro-titulo`, form agora posta para `/autenticadorOrizon/migracao` — autenticador em migração) → **os dois portais têm credenciais distintas**; hoje `user_convenios` guarda uma só (o backend já injeta `login_fat`/`senha_fat_criptografada`, não consumidos pelo scraper — ajuste incorporado ao DEV-06).
- ⏳ **Pendente do SPIKE-01**: reproduzir o MFA no **1º login do dia seguinte** (`python scripts/spike_mfa_bradesco.py fature`) para capturar seletores da tela de código, comportamento com código errado e presença de "lembrar dispositivo". Artefatos em `scratch/spike_mfa/`.
- ⏳ **Demais tasks** — aguardando kickoff (FASE 1 em paralelo é possível; FASE 4 independe do spike).
- 🔁 Numeração da migration: **0113 é a expectativa** — confirmar a próxima livre em `backend/migrations/` + `migrations_log` antes de criar o arquivo.

---

## 1. ESCOPO E OBJETIVOS

O Bradesco (convênio `id_convenio=1`, integrador 1 — portais Polimed/Orizon *Autorização* e Faturi/Keycloak *Faturamento*) passou a exigir **código MFA enviado ao usuário** após o submit das credenciais. Este plano resolve o login MFA **sem perder a sessão já estabelecida**, em três frentes:

- **G1 — MFA interativo ponta a ponta**: worker detecta a tela de código durante o login → job sinaliza `mfa_required` no banco → frontend exibe frame/modal **ao dono da OP** → usuário digita → hub grava → worker consome via polling no Postgres, preenche no portal e prossegue o login. Canal 100% pelo padrão da casa (webhook best-effort + Postgres como fonte da verdade + polling REST no frontend).
- **G2 — Timeout e fim-de-jogo determinísticos**: 5 min (300s) **por solicitação** de código; expiração, cancelamento pelo usuário ou excesso de ciclos → job `error` **sem retry automático** (código OTP não é reutilizável).
- **G3 — Frota dedicada**: frota escala de 7 para **até 10 servers** (9000–9009), com **9007 e 9008 exclusivos Bradesco** (configuráveis). Jobs `id_convenio=1` rodam **somente** nos dedicados (fail-closed); afinidade estrita por usuário mantida — cada dedicado segura a sessão do seu usuário.
- **G4 — Sessão viva (anti-autologout)**: dentro da janela configurável (default **07h–21h**, TZ America/Sao_Paulo), servers dedicados executam `driver.refresh()` na página autenticada **a cada 60s** — mesmo ociosos — impedindo o autologout do portal **e** o encerramento do chromedriver. O driver Bradesco **nunca é fechado por inatividade dentro da janela** e **nunca mais executamos logoff gracioso** (clicar em "Sair").
- **G5 — Honestidade de estado**: cada refresh é um health-check — sessão caída (portal derrubou / expirou de verdade) → driver reciclado e marcado como sem sessão; a próxima OP refaz o login **pelo fluxo MFA de G1**. Restart de server/worker perde a sessão (aceito; coberto por G1).

**Fora de escopo desta onda**: TOTP automatizado (o código é enviado ao usuário — não há seed nossa), notificação push externa (WhatsApp/Telegram), API oficial Bradesco, migração dos demais convênios para frota dedicada, perfil persistente/"dispositivo confiável" (**ondicional — Seção 15**), MFA para outros integradores.

---

## 2. DIAGNÓSTICO (AS-IS) — causas-raiz verificadas no código

| ID | Item | Causa-raiz / evidência |
|----|------|------------------------|
| FND-01 | **MFA não tratado em nenhum lugar** | Busca exaustiva por `mfa/2fa/otp/totp/código de segurança/código de verificação` em backend, backend_worker, Local_worker, docs → zero resultados. Login Bradesco é usuário+senha puro: `Local_worker/Worker/1-bradesco/op_autorize/op0_login.py:38-171` (Polimed) e `op_fature/op0_login.py:30-65` (Faturi). Com a tela MFA nova, o Selenium espera um elemento que não chega → timeout de elemento (`config/constants.py:93-95`: default 20s) → 3 tentativas do scraper → job `error` |
| FND-02 | **Fechamento por inatividade + logoff gracioso derrubam a sessão** | `Local_worker/Worker/selenium_manager.py:18` — `inactivity_limit = 10 min` ("por exigência de segurança"); `:155-168` `cleanup_idle` fecha o driver ocioso; `:126-134` **logoff gracioso**: antes do `quit()`, clica `id="sair"` — invalida a sessão no servidor do portal → próximo login pede **novo** MFA. É o inimigo nº 1 da perda de sessão |
| FND-03 | **Sem keep-alive de portal** | Nenhuma requisição periódica ao portal autenticado; thread de lifecycle do server (`server.py:25-31`) só chama `cleanup_idle` a cada 60s — ela é o ponto natural de encaixe do refresh |
| FND-04 | **Hub não alcança a frota local por HTTP** | Backend no Render, frota Windows local atrás de NAT; toda comunicação é local→nuvem (`post_hub` em `dispatcher.py:61-78`) ou leitura direta do mesmo Postgres (dispatcher faz lock `FOR UPDATE SKIP LOCKED`). **Conclusão**: o código MFA digitado pelo usuário chega ao worker pelo banco — canal natural da casa |
| FND-05 | **Espera MFA cabe no `process_job` sem novo status** | Dispatcher→worker `POST /process_job` com timeout **600s** (`dispatcher.py:545`); `recover_stuck_jobs` só age após **180 min** (`:331-353`). Job permanece `processing` durante a espera — os 300s do MFA cabem folgados; **não é preciso novo status de job** (evita mexer na máquina de estados do dispatcher) |
| FND-06 | **Precedente de frota dedicada já existe** | `API_SERVER_URLS` (`run_all_workers.bat:11`) já usa sufixo de dedicação: `http://127.0.0.1:9005:agendamento`; o parser (`dispatcher.py:442-466`) resolve `tipo_operacao` ou `convenio_ids` por URL; o filtro simétrico de roteamento já existe para `agendamento` (`dispatcher.py:821-839`); afinidade estrita por `(id_convenio, user_id, login)` já existe (`dispatcher.py:841-875`), acionada por `strict_session_affinity` que o hub já injeta para o Bradesco (`backend/routes/jobs.py:407-414`) |
| FND-07 | **Erros fatais são classificados por substring** | `dispatcher.py:679` — `attempts=3` quando a mensagem contém "carteira inv"/"dígito"/"invalida". MFA_TIMEOUT/MFA_CANCELLED/MFA_MAX_CYCLES precisam entrar nessa regra (código OTP expira — retry automático inútil e confuso) |
| FND-08 | **Frontend sem push, mas com polling consolidado** | Sem WebSocket/SSE; `usePolling.js` (default 3s) é o padrão de espera ativa (ex.: `useProtocoloLote.js:60`). Modal da casa: overlay `fixed inset-0 z-50 bg-black/60` + painel `bg-slate-800 rounded-2xl` (ex.: `PipelineAgendamentos.jsx:914-975`) |
| FND-09 | **Capacidade de sessão simultânea = nº de dedicados** | `server.py:21` — `SeleniumManager(max_drivers=1)` (1 Chrome por slot). Com 2 dedicados → **2 sessões Bradesco simultâneas** (2 usuários); 3º usuário espera por affinity (fila `pending`) — aceito pelo PO, registrada como risco R-05 |

---

## 3. FLUXO TO-BE (sequência canonical)

### 3.1 MFA durante o login (G1/G2)

```
[Usuário] dispara OP Bradesco no frontend (ex.: nova solicitação / OP1 fature)
   │  POST /api/jobs/  (hub cria job, injeta credenciais + strict_session_affinity)
   ▼
[Dispatcher] pick_server → SOMENTE server dedicado (9007/9008), affinity por usuário
   │  POST http://127.0.0.1:900X/process_job
   ▼
[Worker/Selenium] preenche usuário+senha → clica "Acessar" → detecta tela MFA
   │  (a) grava no DB: mfa_required_at=now, mfa_expires_at=now+300s  [fonte da verdade]
   │  (b) webhook best-effort POST /api/jobs/{id}/mfa/required  (telemetria/log)
   ▼
[Frontend] useMfaWatch(jobId) — poll GET /api/jobs/{id}/mfa a cada 3s
   │  estado "required" → abre MfaCodeModal (countdown 5:00)
   ▼
[Usuário] lê o código no canal do banco (app/SMS) → digita → POST /api/jobs/{id}/mfa {codigo}
   │  hub valida: dono do job (JWT) + não expirado + job processing + não cancelado
   │  grava mfa_code + mfa_submitted_at
   ▼
[Worker] loop de espera (poll DB a cada 3s, dentro do próprio process_job):
   │  consome código: UPDATE ... SET mfa_code=NULL, mfa_consumed_at=now WHERE ... RETURNING (atômico)
   │  preenche no portal → prossegue login (fluxo existente: popups, erros, home)
   │
   ├─ código inválido (portal re-pede) → novo ciclo: mfa_attempts+1, limpa submitted/consumed,
   │  mfa_required_at=now (renova 300s) → modal re-abre com aviso "código inválido"
   │  (máx. MFA_MAX_CYCLES=2; excedido → error MFA_MAX_CYCLES, fatal)
   ├─ 300s sem código → error MFA_TIMEOUT (fatal, sem retry)
   ├─ usuário cancelou (mfa_cancelled=true) → error MFA_CANCELLED (fatal, sem retry)
   └─ código correto → login concluído → job success → sessão fica viva no dedicado (G4)
```

### 3.2 Sessão viva (G4/G5) — thread de lifecycle do server dedicado

```
a cada 60s (reuso da thread de server.py:25-31), para cada driver do convênio 1:
  se em processamento (processing_keys)           → skip (nunca mexe em job ativo)
  se fora da janela 07h–21h                       → comportamento atual: cleanup_idle fecha após 10 min
                                                       (SEM logoff gracioso — nunca clicamos em "Sair")
  se dentro da janela:
      passou ≥60s do último keepalive?            → driver.refresh() na home autenticada
                                                     (fallback: driver.get(URL_HOME) se refresh falhar)
      health-check: URL/elemento de login visível? → sessão morreu → reciclar driver (quit, sem "Sair")
                                                     e marcar sessão perdida → próxima OP = login + MFA
      cleanup_idle: pula drivers do convênio 1    → driver NUNCA é fechado por inatividade na janela
```

---

## 4. ANÁLISE DE ESTRATÉGIAS — contornar o MFA sem perder a sessão (pedido do PO)

| # | Estratégia | Como funcionaria | Prós | Contras | Veredito |
|---|---|---|---|---|---|
| E1 | **Código interativo humano-no-loop** | Modal no frontend + timeout 5 min + worker preenche | Universal (funciona com qualquer canal de entrega do código — app/SMS/e-mail); auditável; sem credencial extra guardada | Exige o usuário presente na 1ª autenticação do dia / pós-restart; adiciona estado ao job | ✅ **Escolhida (G1/G2)** — única que funciona com código enviado ao usuário |
| E2 | **Sessão viva: refresh periódico + frota dedicada** | Refresh 60s na janela 07h–21h; driver nunca fechado/logoff na janela; affinity prende usuário→server | MFA vira evento **raro** (1×/dia/usuário); zero atrito operacional no dia a dia; usa mecanismos já existentes (affinity, dedicação de server) | Sessão aberta longa em máquina local (decisão de segurança do PO); refresh gera tráfego no portal (~60 req/h/driver) | ✅ **Escolhida (G3/G4)** — complementar à E1: é o que "não perde a sessão" |
| E3 | Dispositivo confiável / perfil persistente | Marcar "lembrar deste dispositivo" no 1º login (código humano) e manter perfil Chrome persistente por usuário | MFA esporádico (30d+); elimina quase todo o fluxo E1 | Hoje o Chrome roda `--incognito` (`selenium_manager.py:73`) — exige trocar o modelo do pool (perfil por usuário em disco); só funciona se o portal oferecer a opção; mudança de segurança relevante | ⏳ **Onda 2 condicional** (Seção 15) — depende do SPIKE-01 constatar a opção no portal |
| E4 | TOTP automatizado (seed nossa) | Guardar seed TOTP por usuário e gerar o código no worker | Zero interação humana | O Bradesco **envia** o código ao usuário (app/SMS) — não há seed TOTP nossa; guardar seed de terceiro é risco inaceitável | ❌ Descartada |
| E5 | API oficial / webservice Bradesco | Integração contratada em vez de scraping | Sem MFA de portal | Fora de escopo/viabilidade atual (sem contrato); não resolve o prazo | ❌ Fora de escopo |

**Combinação vencedora**: E1 resolve o MFA quando ele aparece; E2 faz ele quase nunca aparecer. E3 é a evolução natural se o portal cooperar.

---

## 5. DECISÕES DE ARQUITETURA (TO-BE)

| ID | Decisão | Contexto → Escolha |
|----|---------|--------------------|
| **D1** | **MFA interativo (E1) com timeout 300s por solicitação** | Única estratégia universal (Seção 4). Timeout de 5 min **por ciclo de solicitação** (renova a cada novo pedido gerado por código inválido), máximo **2 ciclos** (`MFA_MAX_CYCLES`). Usuário ausente → `error` limpo |
| **D2** | **Sem novo status de job** | Estados MFA derivados de colunas em `worker.jobs` (Seção 6); job permanece `pending/processing/success/error` — dispatcher, retry, recover_stuck e sync continuam intocados. Precedente da casa: `result_consumed` é flag, não status |
| **D3** | **Postgres como canal do código** | Hub (Render) não alcança a frota (FND-04). Worker grava `mfa_required_at` direto no DB (já tem sessão — grava logs/jobs) e consome o código com `UPDATE ... RETURNING` atômico. Webhook `mfa/required` é best-effort (telemetria + Log), jamais caminho crítico |
| **D4** | **Erro MFA é fatal (sem retry automático)** | Código OTP expira; re-logar por retry dispararia novo MFA sem ninguém olhando. `MFA_TIMEOUT`/`MFA_CANCELLED`/`MFA_MAX_CYCLES` entram na regra fatal do dispatcher (`dispatcher.py:679`, hoje "carteira inv"/"dígito"/"invalida"). Reexecução é manual, pelo usuário |
| **D5** | **Roteamento fail-closed na frota dedicada** | Jobs `id_convenio=1` **somente** em servers dedicados; dedicados **somente** jobs `id_convenio=1`. Sem dedicado disponível → job fica `pending` (nunca cai em genérico sem sessão). Replica o filtro simétrico do `agendamento` (`dispatcher.py:821-839`) usando `convenio_ids=[1]` (parser já suporta, `:442-466`) — sem hardcode de portas no dispatcher |
| **D6** | **Frota 10 servers, 2 dedicados configuráveis** | 9000–9004 genéricos · 9005–9006 `:agendamento` · **9007–9008 `:bradesco`** · 9009 reserva/genérico. Distribuição em `run_all_workers.bat` + `run_workers_persistently.py` + `API_SERVER_URLS` (env), tudo ajustável sem código |
| **D7** | **Refresh de 60s como keep-alive E health-check** | Dentro da janela: `driver.refresh()` a cada 60s em driver idle; só na home autenticada; nunca durante processamento. Sessão caída → recicla driver (quit **sem** logoff). Fora da janela: fechamento por inatividade **sem** logoff gracioso |
| **D8** | **Fim do logoff gracioso (convênio 1)** | O clique em `id="sair"` (`selenium_manager.py:126-134`) passa a **nunca mais** executar — derrubar sessão deliberadamente contradiz o objetivo G4. O `quit()` puro pode deixar a sessão server-side viva; sem perfil persistente ela é inútil de qualquer forma, e na onda 2 (E3) o logoff explícito seria ativamente destrutivo |
| **D9** | **Segurança do código MFA** | Código nunca em `worker.logs`, `result_data`, `error_message` nem payload de GET (o GET devolve apenas **estado**, nunca o código). Consumido via `UPDATE ... RETURNING` + apagado em seguida. Log de eventos registra apenas *"código MFA recebido/consumido"* |
| **D10** | **Posse multi-tenant no hub** | `POST /mfa`, `/mfa/cancel` e `GET /mfa` exigem JWT do **dono** do job (`job.user_id == get_effective_user_id`, padrão `dependencies.py`; admin bypass da casa). Outro tenant → 404 (não vaza existência) |
| **D11** | **Janela e intervalos 100% configuráveis** | `BRADESCO_KEEPALIVE_WINDOW=07:00-21:00` (TZ America/Sao_Paulo), `BRADESCO_KEEPALIVE_INTERVAL=60`, `BRADESCO_MFA_TIMEOUT=300`, `BRADESCO_MFA_MAX_CYCLES=2`, `BRADESCO_DEDICATED_SERVERS=2` — env do Local_worker, sem deploy de código para ajustar |
| **D12** | **Webhook `mfa/required` idempotente e best-effort** | Mesmo esquema de auth do webhook de resultado (Bearer da frota); falha de rede → WARN e segue (frontend lê o DB via GET). Repetido → no-op |

---

## 6. MODELO DE DADOS — migration `0113_add_mfa_bradesco.sql` (idempotente)

> Confirmar numeração livre antes de criar (expectativa 0113). Aplicar pelo runner padrão + registrar em `migrations_log`.

```sql
-- worker.jobs: colunas MFA (D2/D3/D9)
ALTER TABLE worker.jobs ADD COLUMN IF NOT EXISTS mfa_required_at  TIMESTAMPTZ;  -- worker detectou a tela de código
ALTER TABLE worker.jobs ADD COLUMN IF NOT EXISTS mfa_expires_at   TIMESTAMPTZ;  -- required_at + BRADESCO_MFA_TIMEOUT
ALTER TABLE worker.jobs ADD COLUMN IF NOT EXISTS mfa_code         TEXT;         -- código digitado (apagado após consumo)
ALTER TABLE worker.jobs ADD COLUMN IF NOT EXISTS mfa_submitted_at TIMESTAMPTZ;  -- hub aceitou o código
ALTER TABLE worker.jobs ADD COLUMN IF NOT EXISTS mfa_consumed_at  TIMESTAMPTZ;  -- worker consumiu (polling atômico)
ALTER TABLE worker.jobs ADD COLUMN IF NOT EXISTS mfa_cancelled    BOOLEAN DEFAULT FALSE;
ALTER TABLE worker.jobs ADD COLUMN IF NOT EXISTS mfa_attempts     INT DEFAULT 0; -- ciclos de novo pedido (código inválido)
COMMENT ON COLUMN worker.jobs.mfa_code IS 'Código MFA em trânsito — apagar após consumo; NUNCA logar';
```

ORM: `backend/models.py` (Job) e `Local_worker/Worker/models.py` (WorkerJob) recebem as colunas (espelho duplo padrão da casa).

**Estados derivados** (computados, sem coluna):

| Estado | Condição | Quem lê |
|---|---|---|
| `none` | `mfa_required_at IS NULL` | — |
| `required` (aguardando usuário) | `required_at NOT NULL AND code IS NULL AND consumed_at IS NULL AND NOT cancelled AND expires_at > now() AND status='processing'` | frontend (GET), worker |
| `provided` (aguardando worker) | `code IS NOT NULL` (worker consome ≤3s) | frontend |
| `expired` | `required_at NOT NULL AND code IS NULL AND expires_at <= now()` | frontend (fecha modal c/ msg) |
| `cancelled` | `mfa_cancelled = TRUE` | frontend, worker |
| novo ciclo | worker incrementa `mfa_attempts`, zera `submitted/consumed`, atualiza `required/expires` | frontend re-abre modal |

---

## 7. CONTRATOS DE API (hub — `backend/routes/jobs.py`, schemas no topo do arquivo, padrão da casa)

### 7.1 `POST /api/jobs/{job_id}/mfa/required` — worker → hub (D12)
Auth: Bearer da frota (mesma do webhook de resultado). Body: `{ "job_id": int, "expires_at": iso, "cycle": int }`.
Efeito: no-op sobre colunas (o DB já é a fonte da verdade); grava `Log` INFO *"MFA solicitado — job {id} ciclo {n}"* (sem código, nunca). Resp. 200 sempre que job existir e estiver `processing`.

### 7.2 `POST /api/jobs/{job_id}/mfa` — frontend → hub (D10)
Body: `{ "codigo": "123456" }` (dígitos, 4–8). Validações em ordem: job existe (404) · dono do job ou admin (404 para outro tenant) · `status='processing'` (400 *"Job não está em execução"*) · não cancelado (400) · não expirado (400 *"Tempo esgotado — solicite a operação novamente"*) · `mfa_code IS NULL` ou reenvio pré-consumo (sobrescreve — idempotente a duplo-clique) · consumido (`mfa_consumed_at NOT NULL AND code IS NULL`) → 400 *"Código já em processamento"*.
Efeito: grava `mfa_code`, `mfa_submitted_at=now()`. **Nunca devolve o código na resposta.**

### 7.3 `POST /api/jobs/{job_id}/mfa/cancel` — frontend → hub
Mesma posse. Efeito: `mfa_cancelled=TRUE` (worker aborta em ≤3s → error `MFA_CANCELLED`). Cancela também a expectativa do modal.

### 7.4 `GET /api/jobs/{job_id}/mfa` — poll do modal (3s)
Resp. (sem código jamais): `{ "estado": "none|required|provided|expired|cancelled|done", "expires_at": iso|null, "cycle": int, "max_cycles": 2 }`
`done` = login já prosseguiu (consumed e sem novo required).

---

## 8. DESIGN WORKER (`Local_worker`)

### 8.1 Frota dedicada (G3/D5/D6)
- `run_all_workers.bat`: +9007/9008/9009; `API_SERVER_URLS` += `http://127.0.0.1:9007:convenio:1,http://127.0.0.1:9008:convenio:1` (sintaxe de `convenio_ids` já parseada em `dispatcher.py:442-466`; DEV confirma token exato com o parser).
- `run_workers_persistently.py`: `ports` += `[9007, 9008, 9009]`.
- `dispatcher.pick_server`: filtro simétrico fail-closed para `id_convenio=1` (espelho de `:821-839`): job convênio 1 → só server dedicado; server dedicado → só job convênio 1; nada livre → job permanece `pending` com Log INFO *"sem server dedicado disponível"* (não é erro).
- Affinity existente (`:841-875`) permanece — dentro dos dedicados, o usuário volta sempre ao **seu** server (sessão MFA já estabelecida).

### 8.2 Helper MFA (G1) — novo `Worker/1-bradesco/core/mfa_helper.py`
API interna (usada pelos dois `op0_login`):
- `detectar_tela_mfa(driver) -> bool` — seletores da tela de código (`constants.py` novos `MFA_*`, preenchidos pelo SPIKE-01).
- `solicitar_codigo(db, job_id, ciclo)` — grava `required/expires/attempts` (+ webhook best-effort §7.1 via `hub_client`).
- `aguardar_codigo(db, job_id, timeout) -> str|None` — poll 3s; consumo atômico `UPDATE worker.jobs SET mfa_code=NULL, mfa_consumed_at=now() WHERE id=:id AND mfa_code IS NOT NULL RETURNING mfa_code`; detecta `cancelled` → raise `MfaCancelledError`.
- `registrar_ciclo_invalido(db, job_id)` — attempts+1, renova required/expires, zera submitted/consumed (se attempts > max → raise `MfaMaxCyclesError`).
- Exceções dedicadas (`MfaTimeoutError`, `MfaCancelledError`, `MfaMaxCyclesError`) → mensagens estáveis `MFA_TIMEOUT`/`MFA_CANCELLED`/`MFA_MAX_CYCLES` para a regra fatal D4.

### 8.3 Integração nos logins
- `op_autorize/op0_login.py`: após o clique em login (~`:90`), loop pós-submit: se `detectar_tela_mfa` → ciclo solicitar/aguardar/preencher/confirmar → seguir fluxo existente (derrubar sessão concorrente, erros, popups).
- `op_fature/op0_login.py`: idem após `#kc-login`.
- Ciclo de código inválido: portal re-exibe a tela → `registrar_ciclo_invalido` → novo ciclo (≤2).
- Retry do scraper (`scraper.py:289-303`) não reexecuta MFA por engano: exceções MFA são fatais (D4) — propagam sem retry.

### 8.4 Sessão viva (G4/G5/D7/D8) — `selenium_manager.py` + `server.py`
- `cleanup_idle`: pula keys do convênio 1 quando `dentro_janela()` (janela de `BRADESCO_KEEPALIVE_WINDOW`, TZ São Paulo).
- `close_driver`: **remove o logoff gracioso** (`:126-134`) — `quit()` puro para o convênio 1 (D8; os demais convenios não têm o bloco hoje).
- Thread de lifecycle (`server.py:25-31`): além de `cleanup_idle`, chama `keepalive_bradesco()`: para cada driver do convênio 1 **idle** (`processing_keys`), dentro da janela, com `last_keepalive ≥ interval` → `driver.refresh()` (fallback `driver.get(URL_HOME_AUTENTICADA)`; erros de alerta → `Alert.accept()`); health-check pós-refresh: URL/elemento de login visível → sessão perdida → `close_driver` (sem logoff) + Log INFO *"sessão Bradesco perdida — driver reciclado"*.
- GUI (`gui.py`): badge por server dedicado — *"Bradesco: sessão ativa desde HH:MM" / "sem sessão" / "fora da janela"*.
- `last_login` existente do driver (`scraper.py:282`) continua decidindo re-login por job; com sessão viva, `op0_login` pula o login (detecta `Sair`/home) — **é assim que o MFA quase nunca aparece**.

---

## 9. DESIGN FRONTEND

- **`src/hooks/useMfaWatch.js`** — recebe `jobId` (ou lista); `usePolling` 3s em `GET /api/jobs/{id}/mfa` enquanto `estado ∈ {required, provided}`; expõe `{ estado, expiresAt, cycle, submit(codigo), cancel() }` e flag `mfaAtivo`.
- **`src/components/MfaCodeModal.jsx`** — modal padrão da casa (overlay `bg-black/60 backdrop-blur-sm` + painel `bg-slate-800 rounded-2xl`): título *"Código de verificação — Bradesco"*; texto explicando o envio pelo canal do banco; `Input` numérico (4–8 dígitos, autoFocus); **countdown mm:ss** até `expires_at` (expiração local = fecha com mensagem); aviso de ciclo ≥2 *"Código inválido — digite o novo código enviado"*; botões `Cancelar` (secondary → `cancel()`) e `Confirmar` (primary, `isLoading`); erros inline (400 do §7.2).
- **Integração** — nas telas que criam jobs Bradesco (mapear na DEV: `NovaSolicitacaoModal.jsx`, `PipelineAgendamentos.jsx`, telas de guias/faturamento que disparam `op1_fature`/`op0_login`): após criar o job de convênio 1, montar `useMfaWatch` + modal. Modal é por job; se o usuário navegar antes de responder, badge persistente na tela de origem reabre o modal (o poll continua pelo hook).
- **Logs.jsx**: eventos MFA aparecem como Logs normais (sem código — D9).

---

## 10. TASKS DEV (por fase — estimativas em dias)

### FASE 0 — Spike de portais
**DEV-01 — SPIKE-01: inspeção dos dois portais** · *Local_worker · 0,5d*
Arquivos: docs de saída em `Local_worker/docs/fluxos/1-bradesco/` (+ anexos), `1-bradesco/config/constants.py`.
Executar com `headless=False` e credenciais de homologação/reais: (1) seletores completos da tela MFA (input do código, botão confirmar, texto de identificação) nos **dois** portais; (2) comportamento com código errado (re-pede? mensagem?); (3) existe *"lembrar deste dispositivo"* (alimenta Seção 15); (4) URL segura de home autenticada para o refresh do keep-alive em cada portal; (5) timeout aparente de autologout do portal (observar inatividade); (6) onde o MFA aparece no fluxo *após* clicar "Acessar" (antes/depois do tratamento de sessão concorrente).
**Critérios de aceite**: doc de spike com seletores testados (print/HTML anexado); `constants.py` com bloco `MFA_*` preenchido; janela/seção 15 atualizada com o veredito sobre "lembrar dispositivo".

### FASE 1 — Banco + Hub
**DEV-02 — Migration 0113 + ORM** · *backend/Local_worker · 0,25d*
Arquivos: `backend/migrations/0113_add_mfa_bradesco.sql` (Seção 6), `backend/models.py`, `Local_worker/Worker/models.py`.
**Critérios**: migration idempotente aplicável N vezes; colunas nos dois ORMs; registro em `migrations_log`; script de apply no padrão `backend/scripts/`.

**DEV-03 — Endpoints MFA no hub** · *backend · 1d*
Arquivos: `backend/routes/jobs.py` (schemas `MfaRequiredRequest`/`MfaSubmitRequest` no topo, padrão da casa), `backend/services/job_service.py` (helper de estado derivado §6).
**Critérios**: 4 endpoints da Seção 7 conforme contrato; validações em ordem com `HTTPException` PT-BR (400/404); `GET` jamais expõe `mfa_code`; posse multi-tenant (D10); webhook `required` idempotente e best-effort; erros PT-BR.

**DEV-04 — Testes pytest (hub)** · *backend · 0,25d*
Arquivos: `backend/tests/test_mfa_bradesco.py`.
**Critérios**: lógica pura com `MagicMock`/`SimpleNamespace` (sem banco — padrão da suíte); cobre: estados derivados, validações na ordem (404 dono, 400 expirado/consumido/cancelado/processing), idempotência do required, duplo submit; docstrings referenciando QA-xx; suíte existente (143+) continua verde.

### FASE 2 — Worker MFA
**DEV-05 — `core/mfa_helper.py`** · *Local_worker · 0,75d*
Arquivos: novo `Worker/1-bradesco/core/mfa_helper.py`, `config/constants.py` (timeouts/ciclos via settings/env D11).
**Critérios**: API do §8.2; consumo `UPDATE...RETURNING` atômico; poll 3s; exceções `MFA_*Error` com mensagens estáveis; código nunca logado; unit tests locais com mock de sessão DB (padrão `MagicMock`).

**DEV-06 — Integração nos dois `op0_login`** · *Local_worker · 1d*
Arquivos: `op_autorize/op0_login.py`, `op_fature/op0_login.py`, `core/scraper.py` (`_extract_credentials_from_dict`).
**Critérios**: detecção pós-submit nos dois portais; ciclo completo (solicitar→aguardar→preencher→confirmar); ciclo de código inválido ≤ `MFA_MAX_CYCLES`; MFA não reexecutado por retry do scraper (exceção fatal propaga); login com sessão já ativa continua pulando MFA (regressão: fluxo `Sair`/home intacto); **credenciais distintas por portal** (descoberta do spike 2026-10-20): o scraper passa a consumir `login_fat`/`senha_fat_criptografada` no contexto `fature` (hoje ignora e reusa a senha do autorize, que é diferente — causa de *"Usuário ou senha inválido(s)"* no autorize observada no spike).

**DEV-07 — Erros fatais no dispatcher** · *Local_worker · 0,25d*
Arquivos: `Worker/dispatcher.py` (regra `:679`).
**Critérios**: `MFA_TIMEOUT`/`MFA_CANCELLED`/`MFA_MAX_CYCLES` → `attempts=3` (sem re-enfileirar); `error_message` carrega o código estável; job não fica preso em `processing` além do timeout HTTP existente (600s cobre 300s do MFA).

### FASE 3 — Frota dedicada
**DEV-08 — Servers 9007–9009 + roteamento fail-closed** · *Local_worker · 1d*
Arquivos: `run_all_workers.bat`, `run_workers_persistently.py`, `Worker/dispatcher.py` (`pick_server` + parser `API_SERVER_URLS`), `gui.py` (listagem dos servers).
**Critérios**: 10 servers sobem pelo bat/persistent; dedicados aceitam **somente** convênio 1; jobs convênio 1 **nunca** vão a genérico (ficam `pending` com Log INFO se dedicados ocupados — sem 409 em loop, respeitando cooldown existente); affinity preservada dentro dos dedicados; configuração por env (nº de dedicados ajustável sem código).

### FASE 4 — Sessão viva
**DEV-09 — Keep-alive + política de fechamento** · *Local_worker · 1d*
Arquivos: `Worker/selenium_manager.py`, `Worker/server.py`, `Worker/1-bradesco/config/settings.py` (+constants).
**Critérios**: refresh 60s (env) em driver idle dentro da janela; `cleanup_idle` pula convênio 1 na janela; **logoff gracioso removido** para o convênio 1; fora da janela fecha após inatividade **sem** clicar "Sair"; health-check pós-refresh recicla driver sem sessão; `Alert` do browser tratado; refresh **nunca** em driver de job em processamento; Log de transições (INFO, sem dados sensíveis).

**DEV-10 — Badge de sessão na GUI** · *Local_worker · 0,5d*
Arquivos: `Local_worker/gui.py`.
**Critérios**: por server dedicado, estado *"sessão ativa desde HH:MM"* / *"sem sessão"* / *"fora da janela (07h–21h)"*; atualiza a cada ciclo do lifecycle.

### FASE 5 — Frontend
**DEV-11 — `useMfaWatch` + `MfaCodeModal`** · *frontend · 1d*
Arquivos: novos `src/hooks/useMfaWatch.js`, `src/components/MfaCodeModal.jsx` (usar `Button`/`Input`/`Badge` de `src/components/ui/`).
**Critérios**: poll 3s somente enquanto `required|provided`; countdown real até `expires_at`; submit/cancel com `isLoading`; estados expirado/cancelado/done fecham com mensagem adequada; aviso de ciclo ≥2; código mascarado no input; `npm run build` + lint OK.

**DEV-12 — Integração nas telas de OP Bradesco** · *frontend · 0,5d*
Arquivos: telas mapeadas (esperado: `NovaSolicitacaoModal.jsx`, `PipelineAgendamentos.jsx` e tela que dispara `op1_fature` — confirmar na DEV).
**Critérios**: após criar job de convênio 1, hook ativo e modal montado; navegação não perde o monitoramento (badge reabre); sem regressão em jobs não-Bradesco; build OK.

### FASE 6 — Documentação e entrega
**DEV-13 — Docs da casa** · *raiz/docs · 0,5d*
Arquivos: `fluxos.md` (nova seção §15 — Bradesco MFA/sessão viva), `docs/api_integration_guide.md` (contratos §7), `Local_worker/docs/Testes_QA.md` (checklist QA-01..16), `Local_worker/docs/fluxos/1-bradesco/` (fluxos MFA dos dois logins), `CHANGELOG.md` (release com seções Adicionado/Banco de dados/QA), STATUS DE EXECUÇÃO deste plano atualizado (✅ por task).
**Critérios**: todas as seções atualizadas; CHANGELOG no formato Keep a Changelog da casa; plano com status final.

**Total estimado: ~8 dias-dev.**

---

## 11. TASKS QA (cenários de validação — executar após cada fase; E2E com frota local)

| ID | Cenário | Pré-condição | Resultado esperado |
|----|---------|--------------|--------------------|
| QA-01 | MFA código correto | Sessão inexistente; usuário na tela que dispara OP Bradesco | Modal abre ≤6s após a tela MFA no portal; código digitado → login conclui; job `success`; **código não aparece em nenhum Log/result_data**; `mfa_code=NULL` no fim |
| QA-02 | MFA código errado → 2º ciclo | QA-01, digitando código inválido | Portal re-pede; modal reabre com aviso *"código inválido"* e novo countdown; 2º código correto → success |
| QA-03 | Timeout 5 min | Modal aberto, usuário não responde | Em 300s job → `error MFA_TIMEOUT`; `attempts=3` (sem retry automático); modal fecha com mensagem |
| QA-04 | Cancelar no modal | Modal aberto | Job → `error MFA_CANCELLED` em ≤3s; login abortado; slot liberado |
| QA-05 | Duplo submit (idempotência) | Dois cliques rápidos em Confirmar | Um único consumo (`UPDATE...RETURNING`); 2º POST → 400 *"já em processamento"* ou sobrescreve pré-consumo; sem erro no worker |
| QA-06 | Posse multi-tenant | Usuário B (outro tenant) chama `POST/GET /mfa` do job do usuário A | 404 — B não vê existência do job nem digita código |
| QA-07 | Submit após expiração | Esperar countdown zerar e submitar | 400 *"Tempo esgotado"*; worker já abortou |
| QA-08 | Fail-closed da frota | 2 dedicados ocupados; 3º job Bradesco na fila | Job permanece `pending`; **nunca** em 9000–9004/9009; Log INFO de dedicado indisponível |
| QA-09 | 2 sessões simultâneas | Usuários A e B com OPs Bradesco | A → 9007, B → 9008 (affinity); ambos com login/MFA independentes |
| QA-10 | Sessão viva — idle longo | Dentro de 07h–21h, driver logado, sem jobs por 30+ min | Nenhum fechamento/logoff; refresh a cada 60s; OP seguinte roda **sem novo login/MFA** |
| QA-11 | Refresh não interfere em job | Job em processamento no dedicado | Thread de keep-alive pula driver em `processing_keys`; job conclui normalmente |
| QA-12 | Fora da janela | Após 21h (ou janela de teste curta), driver ocioso | Driver fechado por inatividade **sem** clicar "Sair"; próxima OP refaz login (+MFA se exigido) |
| QA-13 | Restart do worker | Sessão ativa; reiniciar server dedicado | Sessão perdida; próxima OP → login completo → MFA pelo fluxo interativo; sem sessão zumbi |
| QA-14 | Sessão derrubada pelo portal | Sessão ativa; encerrar sessão pelo lado do portal (outro acesso "Forçar") | Health-check do refresh detecta login → driver reciclado; próxima OP refaz login via fluxo MFA |
| QA-15 | Regressão não-Bradesco | OPs de outro convênio (ex.: IPASGO/Evoluir) | Roteamento, pool e inatividade (10 min) inalterados; suíte pytest completa verde |
| QA-16 | Erros PT-BR e contratos | Percorrer validações dos endpoints | Mensagens PT-BR da casa; `GET /mfa` nunca expõe código; `required` idempotente |

---

## 12. DAG DE EXECUÇÃO

```
SPIKE-01 (DEV-01)
   ├─► DEV-02 (migration) ─► DEV-03 (endpoints) ─► DEV-04 (pytest hub)
   │                                              │
   │                                              ▼
   └─► DEV-05 (mfa_helper) ─► DEV-06 (logins) ─► DEV-07 (fatais dispatcher)
                                                     │
DEV-08 (frota dedicada) ── independente; pode rodar em paralelo com FASE 1/2 ─┐
                                                                             ▼
                              DEV-09 (keep-alive) ─► DEV-10 (badge GUI) ─► DEV-11/12 (frontend) ─► DEV-13 (docs)
```

Ordem de PRs sugerida: (1) DEV-01+02+03+04 · (2) DEV-05+06+07 · (3) DEV-08+09+10 · (4) DEV-11+12 · (5) DEV-13.

---

## 13. DoD GLOBAL

1. Login Bradesco com MFA funcionando ponta a ponta nos **dois** portais (Polimed e Faturi), com modal do dono da OP, countdown e timeout de 300s.
2. `MFA_TIMEOUT`/`MFA_CANCELLED`/`MFA_MAX_CYCLES` fatais (sem retry automático) e visíveis no job.
3. Frota com 10 servers, 9007/9008 dedicados Bradesco (configuráveis), roteamento fail-closed, affinity preservada.
4. Sessão viva: refresh 60s na janela 07h–21h; driver nunca fechado/logoff dentro da janela; fechamento fora da janela sem logoff; health-check recicla sessão morta.
5. Código MFA jamais persistido além do trânsito, jamais logado, jamais retornado por API.
6. Suíte pytest completa verde (143+ existentes + novos DEV-04/05); `npm run build` + lint OK.
7. Docs atualizadas (`fluxos.md`, `api_integration_guide.md`, `Testes_QA.md`, fluxos 1-bradesco) + `CHANGELOG.md` + STATUS deste plano ✅.
8. QA-01..QA-16 executados com evidências (checklist `Testes_QA.md`).

---

## 14. RISCOS & ROLLBACK

| ID | Risco | Impacto | Mitigação / Rollback |
|----|-------|---------|----------------------|
| R-01 | Seletores da tela MFA mudarem (portal em evolução) | Login falha até novo spike | Seletores centralizados em `constants.py` (bloco `MFA_*`); spike re-executável (DEV-01 é procedimento, não código) |
| R-02 | Sessão longa em máquina Windows local (segurança) | Decisão de segurança reverso da regra dos 10 min | Decisão explícita do PO (header); mitigação: máquina dedicada/travada, janela configurável, fora da janela fecha. Rollback: `BRADESCO_KEEPALIVE_WINDOW=00:00-00:00` restaura fechamento por inatividade |
| R-03 | Usuário ausente quando o MFA é solicitado | OP falha após 300s | Mensagem clara + reexecução manual; na prática raro (MFA só na 1ª auth do dia — E2) |
| R-04 | Refresh a cada 60s gerar volume/trava no portal | Portal lento ou bloqueia padrão | Intervalo configurável (D11); fallback `driver.get(home)`; monitorar no spike (DEV-01 item 5) |
| R-05 | Apenas 2 sessões simultâneas (2 dedicados) | 3º usuário espera na fila | Pool configurável até 10 servers; Log INFO visível; escala adicionando server dedicado por env |
| R-06 | Polling do DB durante espera MFA soma carga ao Supabase | Custo/egress | 1 query leve a cada 3s por job MFA ativo (raro e curto); índice PK; precedent seguro vs 30GB/dia já saneado (release 2026-08-26) |
| R-07 | Ciclo de código inválido não detectado (tela variável) | Worker espera até timeout em vez de re-pedir | Spike cobre comportamento com código errado (DEV-01 item 2); timeout de 300s garante fim determinístico de qualquer jeito |
| R-08 | Rollback geral da feature | — | MFA: helper isolado (`mfa_helper.py`) — remover chamada nos 2 logins restaura AS-IS. Frota: retirar sufixos de dedicação do `API_SERVER_URLS`. Sessão viva: envs da D11 zeram janela/intervalo. Migration é aditiva (colunas nullable) — sem rollback de dados necessário |

---

## 15. ONDA 2 (condicional ao SPIKE-01) — dispositivo confiável / perfil persistente

Se o portal oferecer *"lembrar deste dispositivo"* (E3): migrar o pool do `--incognito` (`selenium_manager.py:73`) para **perfil Chrome persistente por `(id_convenio, user_id)`** em disco; marcar a confiança uma única vez (com o 1º código humano do fluxo E1); MFA vira esporádico (renovação de confiança a cada N dias). Requer decisão de segurança do PO (perfil em disco na máquina local) e task dedicada — **não faz parte desta onda**; o spike DEV-01 apenas registra o veredito para o próximo plano.

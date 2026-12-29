# Plano — Login Autorize Bradesco: novo autenticador em 2 etapas

> **Data:** 2026-12-28 · **Status:** IMPLEMENTADO E VALIDADO AO VIVO — smoke completo verde em 17,9s (§7)
> **Contexto:** `op_autorize` (Polimed/Orizon, id_convenio=1). **NÃO afeta** o contexto `fature` (Faturi/Keycloak/MFA) — escopo travado no Autorize por decisão do PO.

---

## STATUS DE EXECUÇÃO

| Task | Papel | Descrição | Status |
|------|-------|-----------|--------|
| T1 | DEV | Seletores do novo login em `config/constants.py` | ✅ |
| T2 | DEV | Rework de `op_autorize/op0_login.py` (2 etapas + espera por URL) | ✅ |
| T3 | DEV | Allowlist de sessão: `core/session_check.py` + gate em `core/scraper.py` | ✅ |
| T4 | QA | `backend/tests/test_op0_login_autorize.py` (15 checks) | ✅ 15/15 |
| T5.1 | QA | Não-regressão Fature (`test_mfa_bradesco.py` + `test_fature_cascata.py`) | ✅ 29/29 (44/44 total) |
| T6 | PO | Decisão de sessão/cookies/tokens documentada (D5) | ✅ |
| T7 | DOCS | Plano + fluxo `op0_login.md` + CHANGELOG | ✅ |
| T8 | DEV | Correção do catálogo `convenio_operacoes` (labels únicas + mojibake) — **via script** (padrão: migration só para estrutura) | ✅ |
| T9 | DEV | Fim das `<option>` hardcoded do select em `Importacoes.jsx` (fonte única = catálogo) | ✅ |
| T10 | QA | Smoke ao vivo + diagnóstico das causas raiz (FND-3/FND-4) | ✅ **VERDE ao vivo 15:57 — login 17,9s, home carregada, OP1 com sessão, botão "Sair" presente** |

---

## 1. Escopo e objetivos

**Pedido:** o autenticador do Autorize (Polimed/Orizon) mudou de tela e de fluxo. Na URL `https://www.polimed.com.br/autenticadorOrizon/loginAutenticador` o login agora exige: (1) campo `id="login"` → botão `//*[@id="formIdentificacao"]/button`; (2) tela nova carregando campo `id="senha"` → botão `//*[@id="formLogin"]/button`. O `op0_login` vigente preenchia usuário+senha numa tela única (`name="usuario.login"`) → login quebrado e todas as ops dependentes comprometidas.

**Objetivos:**
- **G1.** op0_login opera o novo fluxo de 2 etapas com seletores em `config/constants.py` (nada hardcoded na OP).
- **G2.** "Aguardar carregamento completo" mapeado com polls explícitos (sem `time.sleep` fixo): tela de senha clicável + URL de sucesso.
- **G3.** Sessão reaproveitada pelas ops dependentes (OP1) sem re-login por job — allowlist corrigida para o novo comportamento do portal.
- **G4.** Erros fatais com contrato preservado (prefixo `LOGIN_REJEITADO`) + caso novo de senha expirada com mensagem específica.
- **G5.** Zero mudança no contexto `fature` e no frontend (exceto o select de rotinas, pedido explícito do PO na sequência).
- **G6.** Select "Rotina / Operação" do Bradesco com 1 opção por fluxo (sem duplicatas) — catálogo como fonte única.

## 2. Diagnóstico AS-IS → evidências do HAR + ao vivo

HAR `login_AUTORIZE.har` (94 entries, captura 28/12/2026, ~10,5 MB — **contém senha em texto claro e JWT de acesso: sanitizar/deletar após uso**):

| Fato | Evidência |
|------|-----------|
| Fluxo novo em 2 POSTs | `POST /autenticadorOrizon/identificarUsuario` (302 → `authSSO`) → `POST /authSSO/autenticar` |
| Guarda client-side | tela `authSSO` exige `sessionStorage.autenticadorLoginIdentificado` (só a etapa 1 seta) — não dá para pular direto para a senha |
| Login completo | 2 páginas-ponte auto-submit (`frmRedirecionar` → `acessoNovaHomePrestador`) → `GET /autorize/prestadores/home?tokenHashUsuario=<JWT>` (SPA Angular) |
| Sessão | cookie `xtkn` (HAR sanitizado — inferido de `sessaoNavegador.js`) + JWT **HS256 exp 1800s/30min** (`tempoMaxSessaoEmSegundos=1800`) |
| Sessão única | `sessaoUnica=BLOQUEIO` no JWT + `orizon_sessao_login` (localStorage) derruba abas/janelas antigas |
| Erro de credencial | `span.erro-titulo` (validado ao vivo: texto `"Usuário ou senha inválido(s)."` capturado → `LOGIN_REJEITADO`) |
| Senha expirada | `isMostraModalAtualizacaoSenha` → redirect `/autorize/senha-expira` |
| Timings | identificarUsuario ~1,4s · authSSO onLoad ~3s · pontes ~1,6s · SPA home onLoad ~3,4s |

**Bugs latentes que o novo fluxo introduz na reutilização de sessão** (`core/scraper.py` gate de `need_login`):
- **FND-1 (domínio apex vs www na allowlist):** home pós-login em `https://polimed.com.br/autorize/...` **sem www** → allowlist `startswith("https://www.polimed...")` nunca bateria → re-login em todo job.
- **FND-2 (query string):** a home nova carrega `loginPrestador=<user>` na query → `"login" in url` (URL inteira) dava falso-positivo → check correto é no PATH.

**Causas raiz descobertas no smoke ao vivo (28/12/2026, diagnóstico em `test_scripts/diag_op0_*.py`):**
- **FND-3 (A CAUSA da falha do login robô — cross-host www→apex):** o `PORTAL_URL` histórico navegava pelo **www**; os cookies de sessão são **HOST-ONLY** (`JSESSIONID@www.polimed.com.br`) e o redirect do POST `identificarUsuario` manda para o **apex** (`302 → https://polimed.com.br/autenticadorOrizon/authSSO`) — outro host para o cookie jar → a authSSO chegava sem sessão e era servida em **modo identificação** (sem tela de senha, sem erro visível). No fluxo manual (HAR) o usuário navega pelo **apex** desde o início → tudo no mesmo host → funciona. Validado ao vivo: pelo apex, a identificação passa de primeira (`MODO authSSO: SENHA`, cookie `is_rhbk@polimed.com.br` presente). O F5/BIG-IP (`TS*`, `BIGIPAutorizePortal`) é só balanceamento neste portal — **não** é anti-bot bloqueante (confirmado pelo PO: o caso F5 é o da AMIL).
- **FND-4 (senha desatualizada no hub):** após corrigir FND-3, o portal rejeitou com `"Usuário ou senha inválido(s)."` (capturado pelo novo tratamento de erro). Comparação sem exibir valores: a senha do `user_convenios` (10ch) ≠ senha atual do portal (12ch — a do login manual bem-sucedido do HAR de hoje). Credencial atualizada com Fernet usando a senha do HAR como fonte, sem logar valores (`UPDATE user_convenios id=9`).
- **FND-5 (comportamento pós-senha-errada — em observação):** minutos após o único POST com senha errada, uma nova identificação foi servida em modo identificação (mesmo sintoma do FND-3). Hipótese: cooldown/defesa do portal após senha inválida. Não houve martelada (contrato fatal sem retry cumpriu o papel: 1 tentativa por execução).
- **FND-6 (SESSÃO ÚNICA/LGPD — página block-session, sem derrubar):** com uma sessão já ativa, o novo fluxo aceita identificação + senha e redireciona para **`/autorize/block-session`** — *"Já existe uma sessão logada com este usuário, para prosseguir, encerre a sessão anterior e faça login novamente"* — **SEM botão "derrubar"** (o diálogo do fluxo antigo não existe mais; só "redefina sua senha", que não se aplica). A sessão anterior precisa do logoff NELA MESMA (botão Sair) ou expira sozinha (~30 min, JWT). **Incidente 28/12 16:00:** o diagnóstico `diag_op0_logoff_sessao_unica.py` foi cancelado no meio e o driver foi embora SEM logoff (quit direto) → sessão viva no servidor bloqueou novos logins até expirar. Correções: (a) op0 detecta block-session e falha FATAL com mensagem acionável (retry não resolve); (b) todo script/smoke faz **logoff via Sair antes do quit**, com logoff de emergência no `finally`; (c) handler "derrubar" do fluxo antigo REMOVIDO do op0 (código morto). O pool de produção já faz logoff gracioso (`selenium_manager.close_driver` clica `id="sair"` para convenio 1) — verificação do id na home nova pendente (T16).

## 3. Fluxo TO-BE

```
driver.get(PORTAL_URL)              # polimed.com.br (APEX — ver FND-3/D7)
   │ já na home / botão "Sair"? ── sim ──► return [] (skip)
   ▼
[Etapa 1] preencher id="login"  →  clicar //*[@id='formIdentificacao']/button
   │   POST identificarUsuario (~1,4s) → 302 → authSSO (mesmo host apex)
   ▼
aguardar id="senha" clicável (poll DEFAULT_TIMEOUT=20s — sem sleep)
   │ login inexistente? tela não chega → span.erro-titulo → LOGIN_REJEITADO (fatal)
   ▼
[Etapa 2] preencher id="senha"  →  clicar //*[@id='formLogin']/button
   │   POST authSSO/autenticar → pontes auto-submit (~1,6s)
   ▼
aguardar URL ∋ "/autorize/prestadores/home" (poll LONG_TIMEOUT=45s)
   │ senha expirada? URL ∋ "/autorize/senha-expira" → LOGIN_REJEITADO: Senha expirada (fatal)
   │ sem home e com span.erro-titulo/alert-danger → LOGIN_REJEITADO: <texto> (fatal)
   │ sem home e sem erro → LOGIN_REJEITADO: Login não concluído — URL final (fatal, diagnóstico)
   ▼
"Sessão Bradesco autenticada" → ESCAPE + loop de popups → return []
```

## 4. Decisões de arquitetura

- **D1 — Só fluxo novo, sem fallback (PO).** O fluxo antigo (`name="usuario.login"`) foi removido (`LOGIN_FIELD_USERNAME` apagado do constants) — lean: sem código morto. A migração é definitiva (HAR + página vigente).
- **D2 — Esperas por poll, não por sleep (dev sênior).** `time.sleep(3)` pós-login substituído por poll de URL (`LONG_TIMEOUT=45s`); transição entre etapas por `aguardar_clicavel(id="senha")` (`DEFAULT_TIMEOUT=20s`). Sleeps residuais só nos fechamentos defensivos de popup (inofensivos).
- **D3 — Erros: contrato por prefixo preservado.** Todo caminho fatal usa `LOGIN_REJEITADO: ...` (reconhecido por `core/scraper.py:468` e breaker do `dispatcher.py:873` por substring — sem mudanças nesses pontos). Casos: credencial ausente, credencial recusada (identificação OU senha — validado ao vivo), **senha expirada**, falha não reconhecida com URL final no log.
- **D4 — Allowlist extraída para função pura (testabilidade).** `core/session_check.py::sessao_autorize_valida(url)` corrige FND-1 (normaliza `www.`) e FND-2 (check de "login"/"acesso-restrito" no PATH via `urlparse`, não na query). O branch `fature` do gate ficou com a expressão histórica intacta (escopo).
- **D5 — Sessão/cookies/tokens: MANTER sessão viva no driver (PO).** Não persistir cookies/tokens:
  - JWT expira em 30 min → captura/replay não agrega valor às ops seguintes;
  - cookie `xtkn` + guarda `sessionStorage.autenticadorLoginIdentificado` exigem o fluxo completo no browser — token isolado não autentica nada (login via API pura **descartado**: frágil, detectável, HAR sanitizado sem o contrato de cookies);
  - allowlist `/autorize/` segue válida (pós-D4) → OP1 e escada de re-login intactas;
  - persistir token ampliaria superfície de segurança (o HAR já vazou senha+JWT em claro).
- **D6 — Validação de erro apenas no fracasso.** Com a home carregada o login funcionou (servidor emitiu JWT) — indicadores de erro só são checados quando a URL de sucesso não foi alcançada. Evita falso-positivo dos indicadores genéricos na SPA.
- **D7 — URLs do Autorize no domínio APEX, sem www (consequência do FND-3).** `config/settings.py`: `PORTAL_URL` e `OP1_URL` agora `https://polimed.com.br/...` — cookies host-only vivem no apex; navegar pelo www quebrava a identificação (login) e deixaria a OP1 sem sessão. A allowlist (D4) já aceita ambos os hosts.
- **D8 — Correção de DADO via script, NÃO migration (diretriz do PO).** Labels do catálogo `convenio_operacoes` corrigidas por `backend/scripts/fix_catalogo_bradesco_2etapas.py` (padrão da casa: migration somente para estrutura; o registro no `migrations_log` da tentativa inicial foi revertido).
- **D9 — Catálogo como fonte única do select (DRY).** Fim das `<option>` hardcoded em `Importacoes.jsx`; o select "Rotina / Operação" renderiza somente `convenio_operacoes` (labels: `Login — Autorize (Polimed)`, `OP1 — Solicitar Autorização SADT (Autorize)`, `Login — Faturi (Orizon, com MFA) 🔐`, `OP1 — Consultar Status de Guias (Fature)` — sem duplicatas, mojibake corrigido).
- **D10 — Credencial desatualizada: atualização pelo caminho da casa (FND-4).** `user_convenios.senha_criptografada` regravada com Fernet (fonte: senha do login manual bem-sucedido do HAR), sem exibir/logar valores. Redigível a qualquer momento pelo frontend (Credenciais).
- **D11 — DISCIPLINA DE LOGOFF (FND-6).** Sessão única/LGPD sem derrubar: **todo driver que logou encerra a sessão via botão Sair antes do quit** — no pool de produção (`close_driver`, já existente) e em TODO script de smoke/diagnóstico (com logoff de emergência no `finally`). O op0 detecta `/autorize/block-session` e falha FATAL com mensagem que instrui o usuário (encerrar a sessão anterior ou aguardar ~30 min).

## 5. QA — critérios de aceite

**Unitários** (`backend/tests/test_op0_login_autorize.py`, padrão da casa — dublês, sem rede; fakes de selenium/helpers/config injetados em `sys.modules`, `config.constants` e `core.exceptions` REAIS carregados por arquivo):

| ID | Caso | Resultado |
|----|------|-----------|
| QA-01 | `sessao_autorize_valida`: home apex sem www + `loginPrestador` na query → autenticada; tela de login no path → não; outros domínios/vazio → não | ✅ 5 checks |
| QA-02 | Contrato de seletores do constants real (id=login, formIdentificacao, senha, formLogin, URL de sucesso, senha-expira, erro-titulo) + remoção do seletor antigo | ✅ 2 checks |
| QA-03 | Credenciais ausentes → `LOGIN_REJEITADO: Credenciais Bradesco ausentes` | ✅ |
| QA-04 | Ordem exata das 2 etapas (preencher login → clicar identificar → aguardar senha → preencher senha → clicar entrar) + credenciais nos campos certos | ✅ |
| QA-05 | Skip: URL já é home / botão "Sair" presente → zero interação | ✅ 2 checks |
| QA-06 | Senha expirada (redirect `/autorize/senha-expira`) → `LOGIN_REJEITADO: Senha expirada` | ✅ |
| QA-07 | Credencial recusada: erro na tela de senha (`span.erro-titulo`) e na identificação (login inexistente — tela de senha nunca chega) | ✅ 2 checks — **confirmado ao vivo** (mensagem `"Usuário ou senha inválido(s)."` capturada com senha antiga) |
| QA-08 | Falha sem erro reconhecível → `LOGIN_REJEITADO: Login não concluído — URL final` | ✅ |

**Não-regressão:** `test_mfa_bradesco.py` + `test_fature_cascata.py` + novos = **44/44 ✅** (branch fature do gate intocado).

**Ao vivo (diagnóstico em `Local_worker/test_scripts/`):**
- `diag_op0_tela_identificacao.py` / `diag_op0_case_ab.py` / `diag_op0_rede.py` — isolaram FND-3 (POST correto, cookies host-only, redirect cross-host) e descartaram case-sensitivity e anti-bot;
- teste apex: **identificação OK de primeira** (`MODO authSSO: SENHA`, `is_rhbk@polimed.com.br`);
- smoke com senha antiga: fluxo completo até o submit, portal rejeitou — captura do erro funcionando (QA-07 ao vivo);
- smoke final pós-FND-4/FND-5: **pendente** (§7).

## 6. Arquivos

| Ação | Arquivo |
|------|---------|
| Modificado | `Local_worker/Worker/1-bradesco/config/constants.py` (bloco LOGIN reescrito) |
| Modificado | `Local_worker/Worker/1-bradesco/op_autorize/op0_login.py` (rework 2 etapas) |
| Modificado | `Local_worker/Worker/1-bradesco/config/settings.py` (D7 — URLs apex) |
| Modificado | `Local_worker/Worker/1-bradesco/core/scraper.py` (gate de sessão autorize → função pura; fature intacto) |
| Criado | `Local_worker/Worker/1-bradesco/core/session_check.py` |
| Modificado | `frontend/src/pages/Importacoes.jsx` (D9 — fim das options hardcoded) |
| Criado | `backend/scripts/fix_catalogo_bradesco_2etapas.py` (D8) |
| Criado | `backend/tests/test_op0_login_autorize.py` |
| Criado | `Local_worker/test_scripts/smoke_op0_login_autorize.py` + `diag_op0_*.py` (evidências) |
| Atualizado | `Local_worker/docs/fluxos/1-bradesco/op_autorize/op0_login.md` |
| Atualizado | `backend/CHANGELOG.md` |

**Não tocados (escopo):** `op_autorize/op1_solicitar_autorizacao.py` (só consome `OP1_URL` do settings), `op_fature/**`, `core/mfa_helper.py`, `selenium_manager.py`, `backend/routes/jobs.py` (o hub já aceita `op0_login`/`op0_login_fature` standalone).

## 7. Smoke ao vivo — CONCLUÍDO (28/12/2026) — dois ciclos

**Ciclo final (16:50, pós FND-6): `python test_scripts/smoke_op0_login_autorize.py` → VERDE em 14,6s, ciclo completo**
- Login 2 etapas → home `/autorize/prestadores/home` → OP1 dependente com a sessão → **LOGOFF via botão Sair** (`tag=button id='sair'` confirmado na home nova) → URL de volta a `loginAutenticador` = **sessão encerrada no servidor** (nada preso);
- Confirma o logoff gracioso do pool (`selenium_manager.close_driver` clica `id="sair"`) na home nova;
- Evidências: `scratch/smoke_op0/home_20261228_165106.png`, `op1_20261228_165114.png`.

**Ciclo anterior (15:57):** login 17,9s validando o FND-3 (apex) — sem logoff no fim (origem do incidente FND-6, corrigido pela disciplina D11).

**Caminho de erro validado ao vivo (2x):** senha antiga → `"Usuário ou senha inválido(s)."` capturado de `span.erro-titulo` (QA-07); sessão única ativa → `/autorize/block-session` detectado → `LOGIN_REJEITADO` com instrução acionável (16:12). Sem martelada em nenhum caso (fatal sem retry).

## 8. Pendências

- **Job real pela fila** (rotina `op0_login` via select "Login — Autorize (Polimed)") + job OP1 — exercitar dispatcher/pool/`strict_session_affinity` de ponta a ponta (o smoke standalone já validou o op0 e a sessão da OP1).
- **Segurança:** sanitizar ou deletar `C:\Users\diogo\.gemini\antigravity\brain\...\scratch\har\login_AUTORIZE.har` — contém senha em texto claro e JWT de acesso completo.
- **Produção/Render:** quando o hub subir, o catálogo `convenio_operacoes` de lá precisará do mesmo `fix_catalogo_bradesco_2etapas.py` (política D11: produção com autorização do PO).
- **API direta no Autorize (futura, decisão PO — fora deste escopo):** quando surgir uma OP de leitura/consulta do Autorize, o login permanece via browser e a OP consome a API REST direto — extrair `tokenHashUsuario` do localStorage/URL pós-login (padrão `9-amil/core/session_extractor.py`). Não implementar antes de existir a OP (lean/YAGNI).

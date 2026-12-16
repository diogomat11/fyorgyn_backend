# PLANO DE IMPLANTAÇÃO — Ajustes & Correções (Agenda_hub_MultiConv)

> Data: 2026-08-15 · Status: **EXECUTADO E APLICADO** · Fonte: análise de código com causas-raiz verificadas

## STATUS DE EXECUÇÃO (2026-08-15)

- ✅ Fases 0-4 implementadas (código backend, backend_worker N/A, Local_worker, frontend)
- ✅ Migrations **0096-0100 aplicadas no banco** (via `scripts/run_migrations_0096_0100.py`; registradas em `migrations_log`)
- ✅ Validação pós-migration: `test_scripts/validate_migrations_0096_0100.py` — **todas as verificações OK**
- ✅ Backfill corpo_clinico: **0 pendências** (catálogo ampliado com Assistente Terapêutico, AT/ABA, Avaliação Neuro, Nutrição); 39 vínculos de área + 139 de usuário semeados
- ✅ Estado do banco: apenas Unimed Goiânia (3) com `guias_multiprestador=true`; todos com `prazo_pei_dias=180` (ajustável no painel)
- ✅ QA: 32 testes pytest passando; build frontend OK; smoke imports op1-op4 Goiânia OK; main.py importa com 182 rotas (incl. /api/crons, /api/agendamentos/areas, .../vinculos)
- ⚠️ Nota deploy: ao reiniciar o backend de produção, o cron do integrador 3 dispara a partir de 23:01 (fuso America/Sao_Paulo) com catch-up se reiniciar após o horário
- ⚠️ QA-03 manual pendente (fluxos E2E no ambiente): Edit Worker, GUI local, abas corpo clínico, vínculos, cron "Executar agora", op2 com guia de outro prestador — checklist detalhado em `Local_worker/docs/Testes_QA.md` (seção Goiânia + Sistema/Painel)
- 📄 Documentação atualizada (2026-08-15): `CHANGELOG.md` (raiz), `DEPLOY.md` (seção 8), `fluxos.md` (seções 8-12), `docs/vinculacao_guias_agendamentos.md`, `docs/api_integration_guide.md` (op1/op2 Unimed), `Local_worker/docs/fluxos/3-unimed_goiania/op1_consulta.md` e `op2_captura.md`, `Local_worker/docs/Testes_QA.md`

## 0. DIAGNÓSTICO CONSOLIDADO (causas-raiz verificadas no código)

| ID | Item | Causa-raiz |
|----|------|-----------|
| BUG-01 | Edit Worker → página em branco | `GestaoIntegradores.jsx:4` — ícone `X` do lucide-react usado 4x (linhas 834, 841, 990, 997) mas NÃO importado → ReferenceError ao renderizar alerta pós-save → crash da árvore React |
| BUG-02 | GUI worker não reflete servers da API | `Local_worker/gui.py:407-436` — `register_worker_api` só loga `max_servers/servers/tipo`; `refresh_server_grid` (480-498) usa slider local + labels hardcoded `[AGD]` (portas 9005/9006); `start_system` (620+) ignora config da API |
| BUG-03 | Achado: op2/op3 Goiânia quebrados | `3-unimed_goiania/op/op2_captura.py` e `op3_execucao.py` importam `infra.selenium_helpers` e `config.settings.NavSelectors` que NÃO existem em `3-unimed_goiania/` (só em `2-unimed_anapolis/`); `_isolate_env()` agrava → ModuleNotFoundError em runtime |
| LEG-01 | worker.convenios/convenio_operacoes | VIEWS de retrocompat criadas na migration 0086 (item 4) sobre as tabelas renomeadas `worker.integradores`/`worker.integrador_operacoes`. Sem uso no código → drop seguro + limpeza de aliases `WorkerConvenio`/`WorkerConvenioOperacao` (`models.py:801-802`) e getattr defensivos (`routes/convenios.py:377,408,514-522`) |

**Decisões de negócio validadas com o PO:**
1. Prazo PEI = coluna `convenios.prazo_pei_dias` (select 30–365, step 30). Afeta validade PEI no hub (`pei_service`) E cutoff do scraper (`op1_consulta`), injetado nos params do job.
2. Cron = genérico por integrador (seed integrador 3 / Unimed Goiânia), SEM importar a limpeza de guias do clmf_hub_basic. Rotina: `op1_consulta` (sem relação com CLMF).
3. Multiprestador: a guia capturada por outro prestador NÃO é exibida no portal Unimed (errosSapia só detecta inexistência). Logo: op2 retorna status próprio `"Capturada por outro prestador"` quando guia não localizada no grid E convênio multiprestador; o hub cria job `op1_consulta` ao processar o resultado.
4. Relações profissional↔procedimento = tabela explícita N:N além das N:N de áreas/convênios/users.

## 1. ÉPICOS

- **EP-01 Correções**: BUG-01, BUG-02, BUG-03
- **EP-02 PEI configurável**: `convenios.prazo_pei_dias`
- **EP-03 Cron diário**: jobs `op1_consulta` para carteirinhas ativas dos convênios do integrador + painel admin
- **EP-04 Corpo clínico**: abas Profissionais|Médicos + relações N:N
- **EP-05 Multiprestador**: `convenios.guias_multiprestador` + regra "capturada por outro prestador"
- **EP-06 Limpeza legado**: drop views retrocompat + aliases

## 2. TASKS POR EQUIPE/REPO

### 🗄️ EQUIPE DB — migrations (0096-0099) + `backend/models.py`

**DB-01 (0096)** — `convenios` + `prazo_pei_dias INTEGER DEFAULT 180 CHECK 30..365`, `guias_multiprestador BOOLEAN DEFAULT false`; seed Goiânia (id 3) multiprestador=true. ORM `Convenio`.

**DB-02 (0097)** — `corpo_clinico.id_area` FK `areas_atuacao` + backfill texto→id (case-insensitive/trim); N:N `corpo_clinico_areas`, `corpo_clinico_convenios`, `corpo_clinico_procedimentos`, `corpo_clinico_users` (FK `corpo_clinico.id` CASCADE, UNIQUE por par); seeds a partir dos dados existentes. Preservar coluna `area` textual (compat).

**DB-03 (0098)** — `public.cron_configs`: id, `id_integrador UNIQUE NOT NULL` (ref lógica, sem FK cross-schema — padrão 0071), `enabled`, `horario TIME DEFAULT '23:01'`, `fuso TEXT DEFAULT 'America/Sao_Paulo'`, `rotina TEXT DEFAULT 'op1_consulta'`, `ultimo_run DATE`, timestamps. Seed `(3, true, '23:01')`. ORM `CronConfig`.

**DB-04 (0099)** — `DROP VIEW IF EXISTS worker.convenios, worker.convenio_operacoes;` *(após BE-06c)*.

### ⚙️ EQUIPE BACKEND (hub FastAPI)

**BE-01** — Expor config: GET retorna novos campos; `PUT /api/convenios/{id}/config` (validação 30–365).
**BE-02** — `pei_service.py:83`: `validade = autorizacao + timedelta(days=convenio.prazo_pei_dias or 180)`.
**BE-03** — `job_service.py`: `_enrich_params_with_procedimentos` → `_enrich_params_with_convenio_config` (DRY; injeta `prazo_pei_dias`, `guias_multiprestador`, `procedimentos_habilitados`) em bulk/all/temp + `routes/jobs.py`.
**BE-04** — `PUT /api/agendamentos/profissionais/{id}/vinculos` (substituição transacional); GET com relações; `GET /api/agendamentos/areas` (se faltar).
**BE-05** — `services/cron_service.py` (SRP) + loop 60s tz-aware no `main.py` + rotas `GET/PUT /api/crons`, `POST /api/crons/{id}/run-now` (admin). Guarda `ultimo_run` no BANCO (idempotente pós-restart) + catch-up. Cria jobs agrupados por (user, convenio), pula grupos sem credenciais (log).
**BE-06** — (a) resultado op2 `status=="Capturada por outro prestador"` → criar job `op1_consulta` (`depending_id`) e NÃO gravar guia como capturada; (b) vinculação/saldo: `guias_multiprestador=false` → restrito ao `cod_prestador` da guia; (c) remover aliases WorkerConvenio + getattr defensivos.

### 🖥️ EQUIPE WORKER (Local_worker)

**WK-01** — `gui.py`: aplicar config da API (`api_servers`, `max_servers`); grid por `tipo_operacao` (remove hardcode `[AGD]`); `start_system` usa config; thread-safety Tk (`root.after`); log "aplicará no próximo start" se rodando.
**WK-02** — `op1_consulta.py:204`: `cutoff = params.get("prazo_pei_dias", 270)`.
**WK-03** — `op2_captura.py`: guia não localizada + `params.guias_multiprestador` → retorna `{status: "Capturada por outro prestador", multiprestador: true}` (sem PermanentError); sem flag → comportamento atual.
**WK-04** — criar `3-unimed_goiania/config/settings.py` (NavSelectors) + `infra/selenium_helpers.py` + `__init__.py`s (adaptar de Anápolis); smoke import op2/op3.

### 🎨 EQUIPE FRONTEND (React)

**FE-01** — `GestaoIntegradores.jsx`: import `X`; pós-save fecha modal imediatamente + reload + permanece na aba workers.
**FE-02** — `GestaoConvenios.jsx`: select "Prazo PEI (dias)" (quando `pei_automatico`) + toggle "Guias Multiprestador".
**FE-03** — Aba "Agendamentos" (Cron) em `GestaoIntegradores.jsx`: lista, toggle enable, horário, run-now, último run.
**FE-04** — `CorpoClinico.jsx`: abas `Profissionais | Médicos` (criar fixa tipo da aba; colunas adaptadas).
**FE-05** — Modal "Vínculos": multiselect Áreas/Convênios/Procedimentos (filtrados por áreas∩convênios)/Usuários.
**FE-06** — Badge "Capturada por outro prestador" (BaseGuias/Importacoes).

### ✅ EQUIPE QA

**QA-01** — pytest `backend/tests/`: cron (due/catch-up/idempotência/sem credencial), pei prazo, enrich params, multiprestador→job consulta, vinculos transacional.
**QA-02** — scripts validação migrations (backfill counts, FKs, constraints).
**QA-03** — checklist E2E manual (bugs, abas, vínculos, cron run-now, op2 fixture on/off).
**QA-04** — `npm run build` + ESLint + smoke imports worker.

## 3. DAG DE EXECUÇÃO

```
Fase 0 (paralelo): FE-01, WK-01, WK-04, BE-06c
Fase 1 (banco):    DB-01, DB-02, DB-03
Fase 2 (backend):  BE-01, BE-02 (pós DB-01) | BE-03 (pós DB-01) | BE-04 (pós DB-02)
                   → BE-05 (pós DB-03+BE-03) → BE-06a/b (pós BE-03)
Fase 3:            WK-02, WK-03 (pós BE-03) | FE-02 (pós BE-01) | FE-03 (pós BE-05)
                   | FE-04→FE-05 (pós BE-04) | FE-06 (pós BE-06a+WK-03)
Fase 4:            DB-04 (pós BE-06c) → QA completo
```

## 4. DoD GLOBAL

1. Migration SQL idempotente, numerada; ORM `backend/models.py` sincronizado (cópias backend_worker/Local_worker inalteradas — workers recebem flags via `params`);
2. Padrões do repo: Pydantic no topo das rotas, services SRP, DRY, nomenclatura consistente;
3. QA-01 verde; QA-02 sem divergências; QA-03 assinado;
4. Sem regressão: endpoints existentes de profissionais/procedimentos funcionais; coluna `area` textual mantida.

## 5. RISCOS & MITIGAÇÕES

- Migrations manuais: 0096-0099 confirmados livres; aplicar na ordem da Fase 1;
- Timezone cron (Render=UTC): `zoneinfo` + `cron_configs.fuso`;
- Volume jobs cron: agrupar por user/convenio + batch (rate limit 10k/min cobre);
- `corpo_clinico.area` texto: mantida para compat; FK `id_area` é fonte da verdade;
- Rollback: 0096-0098 aditivas; DB-04 só após confirmação de zero uso das views.

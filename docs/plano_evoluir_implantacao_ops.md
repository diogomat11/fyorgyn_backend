# Plano — Integrador Evoluir (100): consolidar a OP9 e implantar as OPs de escrita da agenda

> **Data:** 2026-12-28 · **Revisão PO:** 2026-12-28 — tasks executáveis no template da casa (`plano_integradores_agendamento.md` §13/§14)
> **Status:** PLANO REVISADO PO — pronto para execução DEV/QA
> **Docs-pai:** `plano_integradores_agendamento.md` §12.2 (backlog E1–E4) · `plano_estrategia_mapeamento_integracoes.md` (Fase 2)
> **Uso em outra janela:** ler §2 → §2.4 → executar §5 na ordem do DAG (§7), marcando §0 e o CHANGELOG a cada task. Números = retrato de 19–28/12; E-01 atualiza.
> **Pendente de edição editorial:** as docs-pai ainda não apontam para este plano e não há entrada no `CHANGELOG.md` (a criação deste arquivo foi autorizada isoladamente) — entra em E-60.

## 0. STATUS DE EXECUÇÃO

| Task | Papel | Descrição | Status |
|---|---|---|---|
| E-01 | QA | Snapshot read-only de produção (§2.1/§3 atualizados com números datados) | ✅ 28/12 |
| E-02 | DEV | Commit + push por tema nos 3 repos | ✅ 28/12 — backend `5ebeded` (Evoluir) · `9f15f6f` (IPASGO) · `4d44db3` (Autorize); worker `7ce3f27` · `ba29dec` · `d8072a3`; frontend `2df4914` · `c01620e`+`0d614f3` · `d38b8a0`; pushes conferidos; `npm run build` verde; único pendente = instalador SumatraPDF (fora do git de propósito) |
| E-03 | QA | Testes da OP9 para dentro dos repos (81 + 55 checks) | ✅ 28/12 — worker `Local_worker/tests/`, consumer `backend/tests/` (wrapper subprocesso); suíte 352 passed · 2 falhas pré-existentes (op18, retention_cron — fora desta onda) |
| E-04 | PO | Fila do de-para do Evoluir (convênios → profissionais → pacientes) | ⏳ contínuo |
| E-10 | DEV | Sondagem dos endpoints de escrita da agenda (gate PO: agendamento fictício) | ✅ 28/12 — mapa completo com capturas AO VIVO (confirmar/remover confirmação/falta/remover falta + idempotência + shapes de erro) no fictício `74446725-…`, estado restaurado; `mapa_agenda_escrita_2026-12.md` revisado; types de falta com UUID + shape JSON de `/api/tiposfalta` capturados |
| E-11 | DEV | Catálogo `tipos-falta` + de-para `motivo_falta` | ✅ 28/12 LOCAL — worker `_parsear_tipos_falta` validado no HTML real (10/10); `motivo_falta` no de-para (auto-match por nome só Ativo; criar→400; novo `resolver_externo`); **migration 0142** (entidade_check, aplicada LOCAL por script+`migrations_log`; **produção = gate PO**); pytest 8 novos (360 passed) · QA-F1 7/7; frontend intocado (fila/resumo são data-driven) — 422 sem vínculo sai no E-22 com `resolver_externo` |
| E-20 | DEV | OP11 `registrar_falta` — worker | ✅ 28/12 — `core/agenda.py` (fonte única: chave completa/norm/erros tipados/post com interpretação), op9 refatorado para o módulo único (**81 checks verdes**), `op11_registrar_falta.py` (grade→chave→ja_estava→simulacao→POST→re-leitura), unitários QA-E01 sem rede (todas as checks, incl. 400/500/401/lote misto), **smoke ao vivo em simulação PASS** (UUID `74446725…` resolvido pela chave, payload exato, zero POST), doc de fluxo |
| E-21 | DEV | OP11 — catálogo (`ativo=false`) | ✅ 28/12 — **seed via script** `scripts/seed_op11_evoluir.py` (correção PO: seed NUNCA via migration — 0143 desfeita do formato errado; worker+public `ativo=false`, re-run idempotente 0 inseridos; sem `migrations_log`) |
| E-22 | DEV | OP11 — estratégia + rotas + consumer | ✅ 28/12 — `EvoluirStrategy.registrar_falta` (gate do catálogo primeiro → 403; motivo pelo de-para com `id_externo_do_canonico` novo; descritores por tenant+integrador → 400; sem vínculo → 422 orientado), rota passa `motivo_canonico_id=motivo.id` (contrato de resposta intacto), consumer `_sync_evoluir_escrita_agenda` genérico para OP10/11/12 (só itens `ok` efetivos; Falta desvincula guia + zera `evolucao_registrada`; ignora simulação/erro/outro tenant; `_trigger_next_workflow_node`); pytest 11 novos (373 passed) |
| E-23 | DEV/QA | OP11 — ativação LOCAL (QA-E04a) | 🟡 28/12 — ativação LOCAL feita (`--ativar`: `ativo=true` nos 2 esquemas; `registrar_falta` nas capabilities; 403 verificado ANTES da ativação); **QA-E02 (essência) PASS** — consumer real contra LOCAL com rollback (10 checks: Falta+guia desvinculada+saldo+1, remover→A Confirmar, simulação/erro não aplicados, rollback zero); **QA-E04a (E2E com frota) pendente** — exige worker local 9005/9006 rodando |
| E-30 | DEV | OP12 `remover_falta` — worker | ✅ 28/12 — runner único `core.agenda.executar_lote_escrita` (op11 refatorado para wrapper: **81/81 + TUDO OK** sem mudança de comportamento; contagem `no_estado` uniforme), `op12_remover_falta.py` (endpoint remover-falta, payload `{}`, estado esperado `nova`), unitários próprios **TUDO OK** |
| E-31 | DEV | OP12 — catálogo (`ativo=false`) | ✅ 28/12 — seed via script `scripts/seed_op12_evoluir.py` (worker+public `ativo=false`, idempotente) |
| E-32 | DEV | OP12 — estratégia + rotas + consumer | ✅ 28/12 — `EvoluirStrategy.remover_falta` (gate do catálogo primeiro; `id_paciente`/`data_inicial`/`data_final` do contrato CLMF ignorados; descritores por tenant+integrador → 400); **consumer já suporta** (`nova` → "A Confirmar", sem religar guia); +3 testes (376 passed) |
| E-33 | DEV/QA | OP12 — ativação LOCAL (QA-E04b) | 🟡 28/12 — ativação LOCAL feita (`--ativar`: ativo nos 2 esquemas; `remover_falta` nas capabilities junto com `registrar_falta`); **QA-E04b (E2E com frota) pendente** |
| E-40 | DEV | OP10 `confirmar_agendamento` — worker | ✅ 29/12 — `op10_confirmar_agendamento.py` com DUAS ações pela flag `remover` (confirmar → `confirmada`; `remover=true` → `remover-confirmacao` → `nova`), payloads `{}`, runner único; unitários próprios **TUDO OK** (ambos os modos, ja_estava por estado, simulação, recusa 400) |
| E-41 | DEV | OP10 — catálogo (`ativo=false`) | ✅ 29/12 — seed via script `scripts/seed_op10_evoluir.py` (worker+public `ativo=false`, idempotente; ordem 10 no espelho) |
| E-42 | DEV | OP10 — estratégia + rotas + consumer | ✅ 29/12 — `EvoluirStrategy.confirmar_agendamentos(…, remover=False)` (gate do catálogo primeiro → 403; descritores por tenant+integrador → 400); rota `/confirmar-portal` já era fachada fina (zero mudança); **consumer já suporta** (`confirmada` → "Confirmado"; `nova` → "A Confirmar"); +4 testes (387 passed) |
| E-43 | DEV/QA | OP10 — ativação LOCAL (QA-E04c) | 🟡 29/12 — ativação LOCAL feita (`--ativar`: ativo nos 2 esquemas; **as 3 OPs de escrita ativas no 100**: confirmar/registrar_falta/remover_falta); **QA-E04c (E2E com frota) pendente** |
| E-50 | DEV | Gating por linha por integrador (frontend) | ✅ 29/12 — `opDisponivelPara` compara `id_integrador` da linha com fallback ao convênio (legado); 5 call sites; build verde (runtime na Vercel pós-deploy) |
| E-60 | DEV/PO | Limpeza `chunk_op9` + docs + docs-pai + CHANGELOG | ✅ 29/12 — branch `chunk_op9` removido do webhook (grep limpo); drift `OP_consultaDocs`×`op7` alinhado LOCAL+prod (uma rotina com a canônica); matriz §5.2/§12.2, runbook §5, `fluxos.md` e docstrings atualizados ("onda 2 implantada"); CHANGELOG da onda; commits por tema |
| E-70 | DEV | Particionamento do sync OP9 em jobs diários + feedback de processamento no frontend | ✅ 29/12 — janela >1 dia = **1 job/dia** (cada um com `plano_detalhe_ids` do próprio dia, cap 500; diretriz PO pós-job 32488 lento); rota `/sincronizar` responde `job_ids`+`particoes` (contrato antigo `job_id` preservado); `Agendamentos.jsx` sinaliza "processando em background" + polling 15s (teto 40 min) com alerta de conclusão/erro; `GET /jobs/{id}` aceita sub-usuário (posse pelo usuário efetivo); +6 testes (389 passed) |
| E-71 | QA/DEV | "Só 44 confirmados do IPASGO" — diagnóstico + bug do heal guiado | ✅ 29/12 — **regra evoluído/concluído = Confirmado CONFIRMADA intacta** (diag read-only `diag_status_confirmados_evoluir.py`: job 32488 entregou 2.601 concluídas + 56 confirmadas e o hub gravou todas como Confirmado); o "44" é o filtro por convênio: 2.520 confirmadas dez com `id_convenio` NULL + nome vazio (plano perdido fora do "em aberto"; o 32488 curou só os 200 detalhes mais antigos = dia 01/12). **Bug do heal corrigido**: worker casava `plano_detalhe_ids` por `agenda_id` (UUID) mas o hub manda `id_externo` (chave composta, D-E1) → casamento agora pela chave recomputada (norm: texto antigo também casa) + contadores `plano_detalhe_ids_recebidos/casados` no log; worker op9 **92 checks**; §3 incidente 29/12 (c) |
| QA-E01..06 | QA | §6 (E04a/b/c por OP) | ⏳ |

> Gates de produção: ativação de cada OP em produção exige **autorização expressa do PO** (script idempotente, dry-run + `--apply`); OP11 só vai à produção com a OP12 homologada (D-E6).

## 1. Escopo e objetivos

- **G1** OP9 V4→V5.1 versionada e testada dentro dos repos. **G2** Paridade com o CLMF **no domínio** da agenda: `confirmar_agendamento`, `registrar_falta` e `remover_falta` saem do 403 no 100 — paridade de catálogo canônico, **não** de código (D-E7). **G3** Escrita segura: homologada em agendamento fictício, idempotente, sem retry cego, sem segredo/HAR versionado.
- **Guarda de escopo (CLMF intocado):** nesta onda **nenhuma OP, arquivo ou catálogo do 101 ABA CLMF é alterado** — o 101 é referência de rito e alvo de regressão read-only (QA-E05). Evoluir e CLMF são integradores independentes: a única semelhança é o conceito de operadores/profissionais; de-para, credenciais e catálogo são por tenant × integrador.
- **Fora desta onda:** `agendamento_itens` (§8, gate D11); remarcar/cancelar/check-in/evolução (só inventariados em E-10).

## 2. Diagnóstico AS-IS

### 2.1 Estado por camada

| Camada | Estado | Evidência |
|---|---|---|
| OP9 — worker | **V5.1**: grade `GET /api/obtem-agenda-calendario` (fatias de 7 dias) = esqueleto e status; relatório `/painel/relatorios/agendamentos` só empresta o plano; guia por item (Pré-Faturamento `/painel/relatorios/guias-subiram` + detalhe até 150); `excluidos` e `indicadores` no payload; UUID do portal descartado de propósito | `Local_worker/Worker/100-evoluir/op/op9_sincronizar_agendamentos.py:726` |
| OP9 — hub | upsert `(user_id, id_integrador, id_externo)` com chave composta `nome|data|sala|profissional`; status da grade → A Confirmar / Confirmado (+`evolucao_registrada`) / Falta; ausente da grade → Excluído; guia autoritativa com débito de saldo; log `hub × legenda → batem` | `services/guias_sync_service.py:1342` |
| Migration 0141 | `agendamentos.evolucao_registrada` — LOCAL e **produção** (autorização do PO, 18/12) | arquivo ainda untracked |
| Catálogo do 100 | ativas: `importar_pacientes`, `atualizar_data_pts`, `importar_corpo_clinico`, `baixar_faturados`, `consultar_documentos`, `importar_catalogo` (0137), `sincronizar_agendamentos` (0139). **Ausentes = 403:** `confirmar_agendamento`, `registrar_falta`, `remover_falta` | seeds 0103/0137/0139 |
| Ao vivo (19/12, 14–18/12) | 1.447 linhas = 89 · 26 · 857 · 379 · 96 (a confirmar · confirmado · evoluído · falta · excluído) = legenda do portal; 720 com guia; 2ª sincronia idempotente | jobs #32117–#32126 |
| Snapshot E-01 (28/12, read-only) | **Nada mudou desde 19/12**: 1.447 linhas (A Confirmar 89 · Confirmado 24+859 evoluído · Falta 379 · Excluído 84+12); 237 vivas sem convênio; 720 com guia; último job OP9 = #32127 (19/12, todos `success`+consumed) → Render segue sem deploy; migrations_log tem 0135–0141 (0141 aplicada em produção 18/12 17:09 UTC). **Achado novo:** drift do espelho do catálogo do 100 — `public` tem `OP_consultaDocs` com a canônica `consultar_documentos` e não tem `op7`; `worker` tem `op7_consultaDocs` **com** a canônica e `OP_consultaDocs` sem canônica. Limpar no E-60 (abaixo do rito das OPs — não bloqueia) | `scratch/snapshot_e01_prod.py` (descartável) |
| De-para tenant 14 / 100 (28/12) | convênio 8 ativo · **6 pendente**; profissional 55 ativo · 5 conflito · **13 pendente**; paciente 251 ativo · 19 conflito · **86 pendente**; área 6 ativo · 4 pendente — fila do E-04 | `integracao_mapeamentos` |
| Testes | worker 81 checks · consumer 55 checks — **agora dentro dos repos** (E-03 ✅ 28/12) | `Local_worker/tests/test_op9_evoluir_worker_unit.py` · `backend/tests/test_op9_evoluir_consumer_local.py` + `tests/scripts/op9_evoluir_consumer_local.py` |

### 2.2 Git — o risco nº 1

| Repo | HEAD | Não commitado |
|---|---|---|
| backend | `eea73e6` (18/12 11:23) | 7 modificados (`guias_sync_service.py` +357 linhas, `routes/agendamentos.py`, `models.py`, `routes/jobs.py`, `routes/guias.py`, `routes/carteirinhas.py`, `CHANGELOG.md`) + 4 untracked (0141, planos Evoluir e do Autorize, teste do Autorize) + `tests/test_op9…` (E-03) |
| Local_worker | `cc40dbd` (18/12, OP9 **V3**) | `op9…py` (V5.1), `mapa_agenda_2026-12.md`, `tests/` (E-03) + trabalho IPASGO/Autorize das outras janelas; `SumatraPDF-…exe` untracked **não comitar** (instalador) |
| frontend | `afd0787` (18/12) | `Agendamentos.jsx`, `PipelineAgendamentos.jsx`, `EditCarteirinhaModal.jsx` (selo "Evoluído", aviso "Guia não cadastrada", campo Convênio), `Importacoes.jsx`, `BaseGuias.jsx` + `GuiaNaoCadastrada.jsx` (untracked e **importado por `Agendamentos.jsx:8`**); `utils/guiaPdf.js` (untracked, **tema IPASGO** — hunks de `abrirPdfGuiaIpasgo` em Agendamentos/Pipeline/BaseGuias) |

Worker/frontend: estado reconstruído por data de modificação — E-02 confere com `git status` real.

### 2.3 "272 só em 18/12" — resolvido em 18/12

A V3 lia um relatório que só lista o que está **em aberto** (concluídos saem dele ao longo do dia); 199 das 272 linhas eram de 18/12 e a lista ordena por data decrescente. `janela None..None`: o consumer lia a raiz do `result_data`, mas o dispatcher embrulha em `{"status","data"}`. **Nada a fazer.**

### 2.4 Gaps que bloqueiam as OPs de escrita

| # | Gap | Encaminhamento |
|---|---|---|
| G-1 | Endpoints de **escrita** da agenda nunca capturados; `mapa_agenda_2026-12.md` só mapeia leitura | E-10 |
| G-2 | O hub não guarda o UUID do portal (identidade = chave composta; `op9…py:726-727` remove `agenda_id`) | D-E1 |
| G-3 | Gating por linha compara o **convênio** da linha com o canônico do integrador (`PipelineAgendamentos.jsx:84-85`); linha do Evoluir traz o plano do paciente → o botão **nunca aparece** | E-50 |
| G-4 | `motivos_faltas.id_mapeado` é específico do CLMF | E-11 |
| G-5 | Branch `chunk_op9` (`routes/jobs.py:2161-2182`, receptor da V2 sem remetente) faz dedupe por `id`, que o item da OP9 não tem | E-60 |
| G-6 | Retry genérico do dispatcher (3 tentativas) sobre um POST de escrita | D-E2 |

## 3. Pendências transversais (dono)

| Pendência | Retrato 19/12 | Dono |
|---|---|---|
| **INCIDENTE 29/12 — pacientes não-IPASGO exibidos como IPASGO** (Kelman Gama/"Bradesco Especial", Pacheco Bessa/"PlanAssist Especial" + outros): o `_sync_evoluir_op9` inferia o convênio pelas carteirinhas do paciente quando o plano não resolvia no de-para, carimbando conv 6 e sobrescrevendo o nome do plano. **Corrigido 29/12** — fallback removido (diretriz PO: de-para ausente = SEMPRE pendente p/ ajuste manual; plano do portal preservado; +4 testes `test_op9_convenio_depara.py`; check do consumer local atualizado). **Heal dos dados = 1 re-sync OP9 após o deploy do backend no Render** (upsert regrava com a regra nova; cache TTL 20s não interfere) | fix no repo aguardando deploy | PO (deploy) |
| **INCIDENTE 29/12 (b) — paciente exibido "sem carteirinha" apesar de cadastrada** (ANA BEATRIZ MENDES MOREIRA vs "ANA BEATRIZ MENDES"; portal carteirinha "6671760-09" com traço não casa por nome): **corrigido** — resolução do paciente ganhou fallback por `Carteirinha.id_paciente` (UUID do portal, exato) entre o de-para e o match por nome; `id_carteirinha` da linha agora usa a carteirinha resolvida por qualquer caminho (+3 testes). **Alternância Ipasgo/— nas linhas dela** = gap conhecido: o plano só vem do relatório "em aberto" — linhas Confirmadas ficam sem plano → NULL (pendente). Proposta futura: OP9 V5.2 enriquece itens sem plano pelo detalhe `/api/agenda/{uuid}` (já mapeado) | fix no repo aguardando deploy | PO (deploy) |
| **INCIDENTE 29/12 (c) — "frontend mostra só 44 confirmados do IPASGO"** (suspeita PO: regra evoluído/concluído = Confirmado teria mudado): **a regra NÃO mudou** — diagnóstico read-only (`scripts/diag_status_confirmados_evoluir.py`): job 32488 entregou `concluida` 2.601 + `confirmada` 56 e o hub gravou **todas como Confirmado** (2.601 com `evolucao_registrada`, janela dez). O "44" é o **filtro por convênio**: 2.520 confirmadas com `id_convenio` NULL + nome vazio — plano perdido (saem do relatório "em aberto"; o 32488 curou só os 200 detalhes mais antigos = dia 01/12, os 44 IPASGO). **Bug do heal guiado corrigido 29/12**: o hub manda `plano_detalhe_ids` = `id_externo` (chave composta) e o worker casava contra `agenda_id` (UUID interno) → 0 casados quando o Render pegasse o código novo; agora casa pela chave recomputada (norm) + contadores `recebidos/casados` no log. **Heal = re-syncs diários pós-deploy** (até 200 detalhes/job guiados pelos pendentes do dia) | fix no repo aguardando deploy | PO (deploy) |
| **Nota de mapeamento (E-04):** `Bradesco Especial` = BRADESCO · `Bradesco Convencional` = BRADESCO. ⚠️ Revisar vínculo atual `Bradesco Convencional → convênio 20 (ativo, auto)` — se o correto é BRADESCO, ajustar na Gestão de Mapeamentos | fila do de-para | PO |
| **Agendamento fictício no portal** (paciente de teste, data distante) — destrava as capturas ao vivo dos POSTs do E-10 e depois o QA-E04a/b/c | aguardando PO | PO |
| Planos do Evoluir sem vínculo (`Bradesco Especial`, `Caesan Especial ( De 6 A 8 Sessões)`, `Casag - Oab`, `Fusex Convencional`, `Samp Especial`, `Saúde Caixa - Individual`) | 237 linhas vivas sem convênio (28/12, estável) | PO — E-04 |
| Guias não cadastradas na base | 313 guias / 416 atendimentos | importar (OP11 IPASGO) ou cadastrar |
| Multi-procedimento: só a 1ª guia cabe em `agendamentos` | 14 atendimentos na janela | `agendamento_itens` — gate D11 |
| Carteirinhas IPASGO `NAO_ENCONTRADA` · guia final 650532 com saldo −1 · KPI "Confirmados" somando evoluídos | 127 · 1 · 2.657 = 56 + 2.601 (dez, diag 29/12 — por DESIGN: concluída = Confirmado + flag `evolucao_registrada`) | caso a caso / já decide no frontend (badge "evoluído") |
| Render sem nada pós-17/12 | último job OP9 = 19/12 (#32127) | deploy quando voltar |
| Docs defasadas (docstrings de `evoluir.py` e `op_catalogo_importar.py`, plano-mestre §7, runbook §5, matriz §5.2/§12.2) | — | E-60 |

## 4. Decisões de desenho

- **D-E1 — UUID resolvido em execução.** A OP recebe do hub os descritores do agendamento (`Nome_Paciente`, `data`, `hora_inicio`, `sala`, `Nome_profissional`), lista a grade do dia e casa pela **chave completa normalizada** — a regra do OP9 (`_chave_completa`), extraída para `100-evoluir/core/agenda.py`. Sem migration, sem mexer na identidade (D8).
- **D-E2 — Escrita idempotente, confirmada por re-leitura.** Antes do POST relê o status (já no estado pedido → `ja_estava`); depois relê e exige o estado esperado. Resultado por item `{id, ok, status_antes, status_depois, erro}`. Recusa do portal → `PermanentError`; 401 → `SessaoExpirada` (login + 1 retry).
- **D-E3 — Modo simulação.** Sem `confirmar: true` a OP só resolve o UUID e devolve `{"status":"simulacao", …}` com o payload que enviaria (padrão da OP24 do IPASGO).
- **D-E4 — Motivo de falta pelo de-para.** Entidade nova `motivo_falta` (`id_externo` = tipo de falta do Evoluir, `id_canonico` = `motivos_faltas.id`) + `mapeamento_service.resolver_externo(...)`. Sem vínculo ativo → 422 orientado. Nada muda na semântica CLMF de `motivos_faltas.id_mapeado` (G-4).
- **D-E5 — Rito por OP, `ativo=false` até homologar.** `100-evoluir/op/opN_*.py` com `run(scraper, job_data)` → linha em `worker.integrador_operacoes` + espelho `public` (padrão 0139) → método em `EvoluirStrategy` → branch em `_consume_evoluir` → botões via `/integradores/meus`. Numeração: **OP10** confirmar, **OP11** falta, **OP12** remover falta.
- **D-E6 — Ordem por valor de uso (validar com o PO):** falta → remover falta → confirmar (379 faltas × 26 confirmados na janela; OP11/OP12 são par — uma é a reversão da outra). **OP11 só vai à produção com a OP12 homologada.** Inverte E2→E3→E4 do plano de 25/08.
- **D-E7 — Independência Evoluir × CLMF.** Evoluir (100) e ABA CLMF (101) são integradores **distintos e independentes**; a semelhança é só o conceito de operadores/profissionais. Paridade = mesma **OP canônica**, com implementação própria em cada camada: catálogo do 100, `EvoluirStrategy`, `_consume_evoluir`, de-para por `(user_id, id_integrador, entidade)` — **nunca** compartilhado com o 101. **Guarda de escopo — explicitamente NÃO tocados nesta onda:**
  - `Local_worker/Worker/101-aba_clmf/**` (incl. `op/op3_confirmar_agendamento.py`, `op4_registrar_falta.py`, `op5_remover_falta.py`, `core/scraper.py`, `config/constants.py`);
  - `backend/services/integrador_strategy/clmf.py` e `_consume_aba_clmf`/`_sync_aba_clmf_*` em `guias_sync_service.py`;
  - catálogo do 101 (`worker.integrador_operacoes` / `public` com `id_integrador=101`);
  - semântica CLMF de `motivos_faltas.id_mapeado`.
  - Em arquivos **compartilhados** (`guias_sync_service.py`, `routes/agendamentos.py`, `PipelineAgendamentos.jsx`), só os branches/linhas do Evoluir são editados; a rede de proteção é a regressão read-only QA-E05.

## 5. Tasks DEV

> Padrões obrigatórios em todas as tasks (plano-mestre §8.2/N1–N10, plano de integradores §13, D3 dos seeds): Pydantic no topo do arquivo de rota; `HTTPException` com `detail` em português; queries com `get_effective_user_id`; **migration idempotente SÓ para estrutura** — seed é SEMPRE via script dedicado, sem `migrations_log`; **LOCAL primeiro**, produção só com autorização expressa do PO (D11); nenhum literal `100`/`101` nas **rotas**; credencial só via `user_convenios` (Fernet, nunca em params quando `HUB_PARAMS_SEM_CREDENCIAIS=1`); log persistido em `worker.logs` com prefixo `[Evoluir]`; `CHANGELOG.md` + `graphify update .` na entrega; **nenhum arquivo do 101 tocado** (D-E7).

### Fase 0 — proteger o que existe

**E-01 — Snapshot read-only de produção** · *QA/DB · 0,5h*

- **Arquivos:** script descartável (fora do git) — padrão `backend/test_scripts/validate_migrations_*.py`.
- **Roteiro:**
  1. Conexão com `default_transaction_read_only=on` (somente leitura garantida no servidor).
  2. Consultas: catálogo 100/101 (`worker.integrador_operacoes` + espelho `public`); agendamentos do 100 por `Status` × `evolucao_registrada`, sem convênio, com guia; `integracao_mapeamentos` (tenant 14 / integrador 100) por entidade × status; últimos jobs da OP9; `migrations_log` (0139–0141).
- **Critérios de aceite:** números datados colados em §2.1/§3 deste plano; nenhuma escrita emitida (evidência do flag read-only na saída).

**E-02 — Commit + push por tema** · *DEV · 1h*

- **Arquivos:** os 3 repos (`backend`, `Local_worker`, `frontend`) — branch `feat/padronizacao-tiss`.
- **Roteiro:**
  1. Pré: `git status` real nos 3 repos; alinhar com as janelas ativas o que está estável; reler antes de editar e `git add` seletivo.
  2. Um commit por tema em cada repo: Evoluir (backend: `models.py`, `migrations/0141_…sql`, `routes/agendamentos.py`, `routes/carteirinhas.py` e hunks de `guias_sync_service.py`; worker: op9 + mapa; frontend: os 3 arquivos do Evoluir **com** `GuiaNaoCadastrada.jsx` no mesmo commit), IPASGO e Autorize separados.
  3. **Confirmar que nenhum arquivo do 101 entrou no staged** (D-E7) — `git diff --cached --stat | grep 101-aba_clmf` vazio.
  4. Varredura de segredos no staged; `.env*`, `system_config.json`, HAR e `evoluir_sessao.json`/`clmf_sessao.json` fora.
- **Critérios de aceite:** `git status` limpo nos 3 repos; `npm run build` verde a partir do commit; push conferido em `origin/feat/padronizacao-tiss`; nada do 101 no push.

**E-03 — Testes da OP9 dentro dos repos** · *QA · 1h*

- **Arquivos:** `scratch/test_op9_evoluir_worker_unit.py` → `Local_worker/tests/`; `scratch/test_op9_evoluir_consumer_local.py` → `backend/tests/`.
- **Roteiro:** mover sem reescrever a lógica; consumer com skip se `SUPABASE_DB_HOST` não for localhost (padrão `conftest.py` — sem banco real nos unitários).
- **Critérios de aceite:** 81 e 55 checks verdes de dentro do repo; suíte `pytest tests` sem regressão (contagem reportada no CHANGELOG).

**E-04 — De-para do Evoluir** · *PO · contínuo*

- **Superfície:** `GestaoMapeamentos.jsx` + `routes/mapeamentos.py` (fila por `(user_id, id_integrador=100, entidade)`).
- **Roteiro:** convênios primeiro (5 planos → convênio global ou "criar e vincular"), depois profissionais/áreas em conflito, pacientes. Vínculo é por tenant × integrador — nenhum reaproveitamento do de-para do 101 (D-E7).
- **Critérios de aceite:** re-sync de 14–18/12 → linhas sem convênio ≈ 0.

### Fase 1 — descoberta e fundação

**E-10 — Sondagem dos endpoints de escrita da agenda** · *DEV · 1d*

- **Arquivos:** criar `Local_worker/docs/fluxos/100-evoluir/mapa_agenda_escrita_2026-12.md`; scripts de captura ficam em `scratch/rae_clmf/` (fora do git).
- **Roteiro:**
  1. Rede capturada por CDP no Chrome dedicado com login automatizado (padrão `scratch/rae_clmf/sondar_evoluir_*.py`), na Agenda (`/painel/cadastros/agenda`): confirmar, pré-confirmar (se houver), registrar falta (tipo, justificativa, anexo), remover falta; inventário de remarcar/cancelar/check-in.
  2. Cadastros: `/painel/cadastros/{tipos-falta,planos-saude,catalogo-procedimentos,areas-atendimento}`.
  3. Documentar por ação: método, caminho, headers (`dashboardAuthHeader`), payload, resposta, erros; lista completa de `tipos-falta`.
  4. HAR sanitizado ou apagado ao final; `evoluir_sessao.json` nunca versionado.
- **Gate PO:** sujeito de teste = agendamento **fictício** (paciente de teste, data distante) criado pelo PO; nenhum atendimento real é alterado.
- **Critérios de aceite:** requisição/resposta capturadas por ação; mapa revisado pelo PO; nenhum segredo/HAR no git.

**E-11 — Catálogo enriquecido + de-para `motivo_falta`** · *Backend + worker · 1d*

- **Arquivos:** `Local_worker/Worker/100-evoluir/op/op_catalogo_importar.py` (100) ganha `tipos-falta` (e os cadastros confirmados no E-10); `backend/services/mapeamento_service.py` (`ENTIDADES` += `motivo_falta`, auto-match por nome contra `motivos_faltas`, `criar_e_vincular` de motivo → 400, novo `resolver_externo`); `backend/routes/mapeamentos.py`; `frontend/src/pages/GestaoMapeamentos.jsx` (entidade na fila/resumo).
- **Roteiro:**
  1. Worker: coleta `tipos-falta` no mesmo formato de item de catálogo (`id_externo`, nome) e devolve no `result_data` da OP de catálogo.
  2. Hub: `importar_itens_catalogo` aceita `motivo_falta`; auto-match por nome normalizado; sem match → fila `pendente`.
  3. `resolver_externo(db, user_id, id_integrador, "motivo_falta", id_externo)` → `id_canonico` de `motivos_faltas` ou `None` (chamador converte em 422).
- **Critérios de aceite:** tipos de falta na fila do de-para; `registrar_falta` sem vínculo → 422 orientado; QA-F1 (de-para) continua verde; nada muda no `id_mapeado` do CLMF (G-4/D-E4).

### Fase 2 — OPs de escrita (rito único; uma OP por vez; 4 tasks por OP)

> Referência de rito (somente leitura): CLMF `op4_registrar_falta.py`/`op5_remover_falta.py`/`op3_confirmar_agendamento.py` e `clmf.py` — **não copiar endpoints nem semântica**; o contrato é o portal do Evoluir mapeado no E-10 e a interface de `base.py`.

**E-20 — OP11 `registrar_falta` — worker** · *Local_worker · 1d*

- **Arquivos:** criar `Local_worker/Worker/100-evoluir/op/op11_registrar_falta.py`; criar `Local_worker/Worker/100-evoluir/core/agenda.py`; doc de fluxo `Local_worker/docs/fluxos/100-evoluir/op11_registrar_falta.md`.
- **Roteiro:**
  1. Extrair `_chave_completa` (normalização caixa/acento) de `op9…py:726` para `core/agenda.py` e reusá-la no op9 (mesma normalização única, sem duplicar).
  2. OP com `run(scraper, job_data)`: recebe `{"agendamentos":[{id, Nome_Paciente, data, hora_inicio, sala, Nome_profissional}], "tipo_falta_id", "justificativa", "confirmar"}`; resolve o UUID pela grade do dia (D-E1); re-leitura antes/depois (D-E2); `simulacao` sem `confirmar` (D-E3); resultado por item `{id, ok, status_antes, status_depois, erro}`.
  3. Erros: recusa do portal → `PermanentError` (sem retry); 401 → login + 1 retry; nenhum POST repetido pelo dispatcher (G-6 — a OP é idempotente por re-leitura).
- **Critérios de aceite:** QA-E01 (unitários com dublês, sem rede) verdes; smoke local contra agendamento fictício em modo `simulacao` devolve UUID resolvido e payload; `graphify update .` rodado.

**E-21 — OP11 — catálogo (`ativo=false`)** · *Backend/DB · 0,5h*

- **Arquivos:** **seed VIA SCRIPT** (padrão da casa: migration só para estrutura; ref. `seed_amil_ops.py` D3) — `backend/scripts/seed_op11_evoluir.py`: `worker.integrador_operacoes` (`rotina="op11_registrar_falta"`, `operacao_canonica="registrar_falta"`, `ativo=false`) + espelho `public.integrador_operacoes`; idempotente (NOT EXISTS); SEM registro em `migrations_log`.
- **Critérios de aceite:** idempotente (re-run sem erro, 0 inseridos); `ativo=false` nos dois esquemas; nenhuma linha do 101 tocada; `registrar_falta` no 100 ainda → 403 até E-23.

**E-22 — OP11 — estratégia + rotas + consumer** · *Backend · 1d*

- **Arquivos:** `backend/services/integrador_strategy/evoluir.py`; `backend/services/guias_sync_service.py` (branch do Evoluir em `_consume_evoluir`); `backend/routes/agendamentos.py` (rota `/registrar-falta-portal` :1535 — fachada fina, sem literal 100).
- **Roteiro:**
  1. Estratégia: `registrar_falta(user_id, portal_ids, id_paciente=None, motivo_mapeado=None, doc_justificativa=None, **kw)` (assinatura de `base.py`); `ids` todos do tenant e do integrador (padrão `_resolver_integrador_dos_agendamentos` :1455); OP11 resolve o motivo com `resolver_externo` (D-E4); job via `_criar_job` (403 automático com catálogo inativo); credenciais fora dos params quando `HUB_PARAMS_SEM_CREDENCIAIS=1` (worker carrega de `user_convenios`).
  2. Consumer: `_sync_evoluir_escrita_agenda(db, job, synced_counts)` no branch do Evoluir — filtra por `Agendamento.id` + tenant + integrador (**não** por `id_agendamento`); só atualiza itens `ok`; falta → `Status="Falta"`, `evolucao_registrada=False`, `_unlink_guia_if_eligible` (devolve saldo); `_trigger_next_workflow_node`; `result_consumed=True`; falha de consumo → `_quarantine_job` (padrão da casa).
- **Critérios de aceite:** QA-E02 e QA-E03 verdes; contrato de resposta da rota preservado (`{status, message, job_id}`); nenhum arquivo do 101 tocado.

**E-23 — OP11 — ativação LOCAL** · *DEV/QA · 0,5h*

- **Roteiro:** catálogo `ativo=true` **no LOCAL** (script idempotente) → E2E local (QA-E04a) → fica pronto para o gate PO de produção (que também exige OP12 homologada, D-E6).
- **Critérios de aceite:** com `ativo=false` → 403 + botão oculto; com `ativo=true` LOCAL → E2E assinado no fictício; re-sync da janela termina em `→ batem`.

**E-30 — OP12 `remover_falta` — worker** · *Local_worker · 0,5d*

- **Arquivos:** criar `Local_worker/Worker/100-evoluir/op/op12_remover_falta.py`; doc de fluxo `Local_worker/docs/fluxos/100-evoluir/op12_remover_falta.md`.
- **Roteiro:** mesma OP base de E-20 (UUID por `core/agenda.py`, re-leitura D-E2, `simulacao` D-E3); params idem E-20 **sem** motivo; endpoint de remoção do mapa E-10.
- **Critérios de aceite:** QA-E01 verdes para OP12; `simulacao` resolve UUID e payload sem escrever.

**E-31 — OP12 — catálogo (`ativo=false`)** · *Backend/DB · 0,25h*

- **Arquivos:** seed padrão 0139 (`rotina="op12_remover_falta"`, `operacao_canonica="remover_falta"`, `ativo=false`) + espelho; script + `migrations_log`.
- **Critérios de aceite:** idempotente; nada do 101 tocado; 403 até E-33.

**E-32 — OP12 — estratégia + rotas + consumer** · *Backend · 0,5d*

- **Arquivos:** `evoluir.py` (`remover_falta(user_id, portal_ids, id_paciente=None, data_inicial=None, data_final=None, **kw)`); `guias_sync_service.py` (branch Evoluir); rota `/remover-falta-portal` :1595.
- **Roteiro:** idem E-22, consumer → `Status="A Confirmar"` (sem mexer em guia — remoção de falta **não** religa guia automaticamente; a re-sync decide).
- **Critérios de aceite:** QA-E02/E-03 verdes para OP12; contrato preservado.

**E-33 — OP12 — ativação LOCAL** · *DEV/QA · 0,25h*

- **Roteiro:** `ativo=true` LOCAL → QA-E04b.
- **Critérios de aceite:** reversão da falta confirmada no fictício; `→ batem` na re-sync.

**E-40 — OP10 `confirmar_agendamento` — worker** · *Local_worker · 0,5d*

- **Arquivos:** criar `Local_worker/Worker/100-evoluir/op/op10_confirmar_agendamento.py`; doc de fluxo `op10_confirmar_agendamento.md`.
- **Roteiro:** idem E-20; params `{"agendamentos":[…], "confirmar", "remover"}` — `remover=true` reverte para `A Confirmar` (paridade de comportamento com a assinatura `confirmar_agendamentos(user_id, portal_ids, remover=False)` de `base.py`).
- **Critérios de aceite:** QA-E01 verdes para OP10; `simulacao` OK.

**E-41 — OP10 — catálogo (`ativo=false`)** · *Backend/DB · 0,25h*

- **Arquivos:** seed padrão 0139 (`rotina="op10_confirmar_agendamento"`, `operacao_canonica="confirmar_agendamento"`, `ativo=false`) + espelho; script + `migrations_log`.
- **Critérios de aceite:** idempotente; nada do 101 tocado; 403 até E-43.

**E-42 — OP10 — estratégia + rotas + consumer** · *Backend · 0,5d*

- **Arquivos:** `evoluir.py` (`confirmar_agendamentos(user_id, portal_ids, remover=False, **kw)`); `guias_sync_service.py` (branch Evoluir); rota `/confirmar-portal` :1482.
- **Roteiro:** idem E-22; consumer → `Status="Confirmado"` / `"A Confirmar"` quando `remover`.
- **Critérios de aceite:** QA-E02/E-03 verdes para OP10; contrato preservado.

**E-43 — OP10 — ativação LOCAL** · *DEV/QA · 0,25h*

- **Roteiro:** `ativo=true` LOCAL → QA-E04c.
- **Critérios de aceite:** confirmação e reversão (`remover=true`) assinadas no fictício; `→ batem`.

### Fase 3 — frontend e limpeza

**E-50 — Gating por linha por integrador** · *Frontend · 0,5h*

- **Arquivos:** `frontend/src/pages/PipelineAgendamentos.jsx` (linhas 84–85 — `opDisponivelPara`).
- **Roteiro:** `opDisponivelPara` compara `i.id_integrador === agenda.id_integrador`, com fallback para o convênio quando `id_integrador` for nulo (linha legada). `Agendamentos.jsx` intocado (as ações "Confirmar/Falta" ali são locais: `PUT /agendamentos/batch-status`).
- **Critérios de aceite:** OP ativa → botão por linha visível para Evoluir **e** para o CLMF (comportamento do 101 preservado — regressão visual do pipeline CLMF no QA-E05); inativa → oculto; `npm run build` + lint OK.

**E-60 — Limpeza e docs** · *DEV/PO · 0,5h*

- **Arquivos:** `backend/routes/jobs.py` (remover branch `chunk_op9` :2161-2182); espelho do catálogo do 100 (drift `OP_consultaDocs` × `op7_consultaDocs` entre `public` e `worker` — ver §2.1, snapshot 28/12); docstrings de `evoluir.py` e `op_catalogo_importar.py`; `backend/docs/plano_integradores_agendamento.md` §7 e §5.2/§12.2 (E1 ✅; op8/op9/`importar_catalogo` na matriz); `backend/docs/runbook_integradores_agendamento.md` §5; `backend/fluxos.md`; docs-pai apontando para este plano; `backend/CHANGELOG.md`.
- **Roteiro:** remover `chunk_op9` após confirmar que nenhum job da V2 pendente o referencia; alinhar o espelho do `consultar_documentos` no 100 (uma rotina, canônica num lugar só — nada do 101); atualizar docs; entrada no CHANGELOG com Pedido/Correção/Verificação/Pendências.
- **Critérios de aceite:** `grep chunk_op9` sem resultado; nenhuma doc diz que "sincronizar do Evoluir segue 403"; docs-pai apontam para este plano; `graphify update .` rodado.

## 6. Tasks QA

> Cada cenário: pré-condição → passos → resultado esperado. Resultados registrados no relatório de QA da onda (padrão `relatorio_QA_E8_TISS.md`) e no `Local_worker/docs/Testes_QA.md`.

| ID | Cenário | Pré-condição | Resultado esperado |
|---|---|---|---|
| QA-E01 | Unitários do worker (OP10/11/12), dublês sem rede | E-20/E-30/E-40 commitados; `core/agenda.py` extraído | UUID pela chave completa (inclusive atendimento paralelo); `ja_estava`; `simulacao` sem `confirmar`; recusa do portal → `PermanentError`; 401 → login + 1 retry; payload igual ao do E-10 |
| QA-E02 | Consumer no LOCAL com rollback (`ENV_FILE=.env_local`) | E-22/E-32/E-42 implementados; banco local no ar | só itens `ok` atualizados; falta desvincula guia e devolve saldo; ids de outro tenant/integrador ignorados; idempotente; rollback deixa o banco igual |
| QA-E03 | Enforcement: sem vínculo / catálogo inativo / integradores mistos | vínculos `user_integradores` preparados; catálogo `ativo=false` | 403 "Integrador … não habilitado" / 403 "Operação não suportada pelo integrador Evoluir." / 400 "Selecione agendamentos de um mesmo integrador."; nenhum Job criado |
| QA-E04a | E2E ao vivo OP11 falta | E-23 (catálogo LOCAL ativo); agendamento fictício do PO | falta → grade `falta` + hub Falta + guia desvinculada; log com `status_antes/depois` |
| QA-E04b | E2E ao vivo OP12 remover falta | E-33; mesmo fictício da 04a | remover falta → `nova` + A Confirmar |
| QA-E04c | E2E ao vivo OP10 confirmar | E-43; fictício do PO | confirmar → `confirmada` + Confirmado; `remover=true` → A Confirmar |
| QA-E05 | Regressão CLMF — **read-only** | git diff vazio em `101-aba_clmf/**`, `clmf.py` e catálogo do 101 (D-E7) | CLMF OP3/OP4/OP5 com payloads iguais ao pré-onda (nenhuma mudança de comportamento); OP9 idempotente e `→ batem`; pytest verde; `npm run build`/lint OK |
| QA-E06 | Consonância com padrões | PRs/commits das tasks | checklist do cabeçalho de §5; CHANGELOG atualizado; `graphify` atualizado; nenhum segredo/HAR no staged; nenhum arquivo do 101 modificado |

## 7. DAG

```
E-01 (snapshot) ─┐
E-02 (commit) ───┼─→ E-03 (testes no repo) ─────────────────────────────┐
E-04 (de-para, PO, contínuo) ───────────────────────────────────────────┤
E-10 (sondagem · gate PO: agendamento fictício)                         │
  └─→ E-11 (tipos-falta → de-para motivo_falta)                         │
       ├─→ E-20 → E-21 → E-22 → E-23 (OP11 falta)    ─ QA-E04a ─┐       │
       ├─→ E-30 → E-31 → E-32 → E-33 (OP12 remover)  ─ QA-E04b ─┴─ ativar (gate PO;
       │                                                          │   OP11 exige OP12 homologada)
       └─→ E-40 → E-41 → E-42 → E-43 (OP10 confirmar) ─ QA-E04c ─┘
E-50 (gating por linha) ←───────────────────────────────────────────────┘
E-60 (limpeza/docs) ← E-02
Gates PO: agendamento fictício (E-10) · catálogo em produção (por OP) · agendamento_itens (D11) · deploy no Render
Guarda transversal: nenhuma task altera o 101 (D-E7); QA-E05 assina a onda.
```

## 8. Backlog (fora desta onda)

`agendamento_itens` (1 linha por procedimento com a própria guia; a OP9 passa a gravar `guias_itens`); remarcar/cancelar/check-in/evolução, caso o E-10 mostre que o portal expõe; persistir o UUID do portal no hub.

## 9. Riscos e rollback

| Risco | Mitigação / rollback |
|---|---|
| Portal muda os endpoints de escrita | mapa datado; recusa vira `PermanentError` com a mensagem do portal; desativar a linha no catálogo desliga a OP sem deploy |
| Falta lançada em atendimento real por engano | homologação só em fictício; `simulacao` sem `confirmar`; reversão = OP12 |
| Retry duplicando a escrita · token expira no lote | D-E2 · login por job + 1 retry; itens não processados voltam como `erro` |
| Chave composta não casa (caixa/acento) | mesma normalização do OP9 em módulo único; sem correspondência → `erro`, nada escrito |
| Edição em arquivo compartilhado vaza para o CLMF | hunks seletivos no `git add` (E-02) + QA-E05 read-only; rollback = revert do tema Evoluir |

## 10. DoD

1. OP9 V4→V5.1 commitada e pushed nos 3 repos, com os testes (81 + 55 checks) dentro dos repos e verdes.
2. OP10/OP11/OP12 ativas no catálogo do 100; botão por linha visível para o Evoluir; 403 para quem não tem vínculo.
3. Cada OP assinada no E2E com agendamento fictício; CLMF **sem nenhuma alteração** (D-E7) e sem regressão (QA-E05).
4. Re-sync da janela termina em `→ batem`, sem linha duplicada.
5. Docs coerentes; nenhuma migration em produção sem autorização expressa do PO (D11); nenhum segredo/HAR versionado.

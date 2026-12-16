# Plano CAESAN — Convênio 16 ↔ Integrador 102 (2026-09-30)

PO: plano de implantação do integrador CAESAN no HUB Multitenant, com correção da
unicidade de carteirinha por convênio. Referências: `fluxos.md` §14,
`docs/api_integration_guide.md` (seção CAESAN), fluxos por OP em
`Local_worker/docs/fluxos/102-caesan/`.

## STATUS DE EXECUÇÃO (2026-09-30)

- ✅ TASK 0 — Planilha-modelo lida (aba `modelo_csv`): `ID Paciente, Nome do Paciente, CID, data_atendimento, Técnica, PROFISSIONAL, Espc_Autorização, BASE_RC.ABREV, codigo, Total, dia_semana, caminho, JUSTIFICATIVA`. Técnica: Convencionais→tabela 22; Especiais→tabela 00.
- ✅ TASK 1 — Migration `0109_caesan_integrador.sql`: integrador **102** em `worker.integradores` + `public.integradores`; convênio 16; relação `convenios.id_integrador=102`; catálogo 102 (`op1_autorizacao`, `op2_consultar_guia`) em `worker.integrador_operacoes` + espelhos; `user_convenios` (14, 15). Aplicada e verificada (idempotente).
- ✅ TASK 2 — Migration `0110_carteirinha_unique_convenio.sql`: índice único `uq_carteirinha_conv_user (carteirinha, COALESCE(id_convenio,0), user_id)` substitui `uq_carteirinha_user_id`; ORM ×2, `bulk_insert_carteirinhas`, `routes/carteirinhas.py` (dedup/POST por convênio). Teste da constraint: mesma carteirinha em convênios distintos OK; mesma no mesmo convênio rejeitada.
- ✅ TASK 3 — Scripts: `apply_migration_0109_0110.py` (+`migrations_log`) e `seed_caesan.py` (credenciais user 14 × convenio 16: login/cod_prestador `8016249`, senha Fernet — **dados sensíveis fora de migration**; env `CAESAN_*` sobrescreve). Decriptografia validada.
- ✅ TASK 4 — Pacote `Local_worker/Worker/102-caesan/` (constants com todos os xpaths/URLs/índices; settings; scraper com op_map/retry/re-login; op0_login; op1_autorizacao; op2_consultar_guia + `core/bios_client.py`). Envelope: `job_service._stamp_id_integrador` (hub) + `backend_worker._create_job_db` (ponte) + `server.py`/`factory.py` (consumo; 102 → `102-caesan`; fallback legado).
- ✅ TASK 5 — `backend/services/solicitacao_strategy/` (base/registry/caesan): rotina canônica `solicitar_autorizacao` no `POST /jobs/` → integrador 102 → `op1_autorizacao` (IPASGO/demais: legado, sem regressão). Rota `POST /api/jobs/import/caesan-autorizacoes` (xlsx/csv, 1 job/linha via strategy; **auto-resolução de profissional por área** quando a coluna PROFISSIONAL vem vazia — usa o corpo clínico do tenant × `areas_atuacao`; área com profissional único resolve, área ambígua/sem profissional vira erro da linha com candidatos listados). `is_standalone` += 16 (`2`, `op2_consultar_guia`). Consumo de resultados pelo caminho genérico do `guias_sync_service` (Autorizado→base_guias; Pendente/Negado→solicitacoes; vínculo por `job_id`).
- ✅ TASK 6 — Frontend: `NovaSolicitacaoModal` (rotinaMap 16→`solicitar_autorizacao`, campos Data Atendimento + Tabela 22/00, justificativa, caminho_doc via anexo) e `Importacoes` (upload planilha CAESAN → nova rota; isStandalone 16). Build ✓.
- ✅ TASK 7 — Documentação: fluxos por OP (102-caesan), `fluxos.md` §14, guia de integração (seção CAESAN), CHANGELOG.
- ⏳ TASK 8 — QA em produção: disparo real OP1/OP2 contra o portal (requer credenciais válidas e worker local no ar).

## Requisitos (resumo PO)

1. Novo integrador CAESAN com id próprio no worker (102), relacionado ao convênio 16 — sem confundir espaços de ID.
2. Habilitar convênio 16 para users 14 (Evoluir) e 15 (Brincando e Aprendendo); credenciais apenas user 14, via script (não migration).
3. Corrigir unicidade de carteirinha: (carteirinha, id_convenio, user_id) — mesmo nº em convênios distintos são itens distintos.
4. OP0 login + extração de sessão; OP1 autorização SP-SADT (fluxo completo do portal); OP2 consulta de guia via webservice BIOS — pendente→solicitação, autorizado→guia (paridade IPASGO).
5. Backend: rota de importação por planilha criando jobs OP1 (params completos incl. login/senha); consumo do JSON de retorno nas tabelas.
6. Frontend: interface em Importações (upload da planilha) e form de solicitação individual; convênio 16 cria job CAESAN.
7. Padrões: constants, modularidade, clean/DRY, lean; docs .md por OP no padrão existente.

## Critérios de Aceite — QA

| # | Critério | Status |
|---|---|---|
| QA-1 | `worker.integradores`/`public.integradores` têm 102='CAESAN' tipo convenio ativo; `convenios.id_integrador=102` para 16 | ✅ verificado |
| QA-2 | Catálogo 102 (`op1_autorizacao`, `op2_consultar_guia`) presente em worker/public/convenio_operacoes (dropdown) | ✅ verificado |
| QA-3 | user_convenios: (14,16) com credenciais decriptáveis; (15,16) habilitado sem credenciais | ✅ verificado |
| QA-4 | Constraint: INSERT mesma carteirinha convenios 16 e 6 (user 14) OK; duplicada no mesmo convênio rejeitada | ✅ verificado |
| QA-5 | py_compile de todos os arquivos novos/alterados (backend, backend_worker, Local_worker) | ✅ OK |
| QA-6 | Smoke: strategy resolve 16→CaesanSolicitacaoStrategy(102)→op1_autorizacao; IPASGO→None (legado); validação de params (400 com mensagens claras) | ✅ OK |
| QA-7 | Frontend `npm run build` sem erros | ✅ OK |
| QA-8 | Envelope: job criado carrega `params.id_integrador=102` (hub carimba; ponte garante) | ⏳ validar em produção |
| QA-9 | OP0 real: login no portal e extração de sessão | ⏳ produção |
| QA-10 | OP1 real: formulário completo gravado; nº da solicitação capturado | ⏳ produção (PENDÊNCIA: xpath do frame de confirmação) |
| QA-11 | OP2 real: consulta BIOS retorna status; Autorizado→base_guias; Pendente/Negado→solicitacoes; Solicitacao atualizada com nº real | ⏳ produção |
| QA-12 | Importação planilha: linhas válidas → jobs + Solicitações pendentes; linhas inválidas reportadas | ⏳ produção |

## Pendências conhecidas

1. **XPath do nº da solicitação** (frame pós-Gravar da OP1) — prompt original marcado "pendente de envio"; implementado best-effort (alert/sweet-alert/modal/toast + regex `\d{5,10}`) com fallback status `submetido` e recuperação via OP2.
2. QA-8..QA-12 dependem de execução contra o portal real (worker local + credenciais válidas).
3. **Qualidade da planilha do cliente**: a aba `modelo_csv` atual (71 linhas) tem `PROFISSIONAL` vazio em 70 — com o corpo clínico do user 14 (PSI=10, FONO=9, FISIO=3, MUSICO=2 profissionais por área) a auto-resolução só fecha áreas únicas (TO, NUTRICAO). Ação do cliente: preencher PROFISSIONAL na planilha (a importação reporta as linhas pendentes com os candidatos de cada área).

## Riscos & Rollback

- **Rollback catálogo/integrador**: `UPDATE worker.integradores SET ativo=FALSE WHERE id_integrador=102; UPDATE convenios SET id_integrador=NULL WHERE id_convenio=16;` (jobs deixam de rotear; sem dado perdido).
- **Rollback constraint**: recriar `uq_carteirinha_user_id` exige pré-verificação de duplicatas por (carteirinha, user_id) entre convênios — avaliar antes; a 0110 é mais permissiva, sem risco de quebra de dados existentes.
- **Credenciais**: reexecutar `seed_caesan.py` com env `CAESAN_*` atualizados.

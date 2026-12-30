# CHANGELOG — Agenda_hub_MultiConv

> **Nota de caminhos:** este documento vive no repo `backend/` (workspace `Agenda_hub_MultiConv` tem 4 repos irmãos). Caminhos como `Local_worker/…` e `frontend/…` são relativos à raiz do workspace, um nível acima do repo.

## [2026-12-29] — Evoluir (100): "só 44 confirmados do IPASGO" — regra intacta; heal do plano guiado corrigido (casamento por chave composta)

- **Pedido**: frontend mostra apenas 44 confirmados do IPASGO na janela dez; suspeita PO de que a regra "evoluído/concluído = Confirmado" teria mudado em algum momento.
- **Diagnóstico** (read-only, novo script `backend/scripts/diag_status_confirmados_evoluir.py`): **a regra NÃO mudou** — o job 32488 entregou `concluida` 2.601 + `confirmada` 56 e o hub gravou **todas como Confirmado** (2.601 com `evolucao_registrada=True`; KPI da rota conta `Status == 'Confirmado'`, incluindo evoluídos). O "44" é o **filtro por convênio**: 2.520 das 2.601 confirmadas da janela estão com `id_convenio` NULL e `nome_convenio` vazio — plano perdido (confirmadas/concluídas saem do relatório "em aberto", a única fonte de plano; o 32488 leu só os 200 detalhes mais antigos = dia 01/12, exatamente os 44 IPASGO com convênio).
- **Bug corrigido — heal guiado (V5.2b/cf02408)**: o hub manda `plano_detalhe_ids` = `id_externo` = **chave composta** nome|data|sala|prof (o hub não guarda o UUID do portal, D-E1), mas o worker casava contra `agenda_id` (UUID interno da grade) → **0 casados** assim que o Render pegasse o código novo (regressão silenciosa: leria zero detalhes). Agora o worker recomputa a chave do hub e casa por `norm` (texto gravado antigo, com caixa/acento diferente, também casa); novos contadores `plano_detalhe_ids_recebidos/casados` + log "N de M casaram na grade" — heal silencioso não volta a passar despercebido.
- **Hub**: `_ids_pendentes_de_plano` desempata por `id DESC` (determinístico na partição diária, mesma data).
- **Verificação**: worker op9 **92 checks** TUDO OK (+11 do bloco `_planos_do_detalhe`: chave composta casa, UUID não casa, norm cobre texto antigo, lista vazia, limite por job, 401→SessaoExpirada); op10/11/12 TUDO OK; backend **389 passed** (mesmas 2 falhas pré-existentes op18/retention_cron); evidências Q1–Q5 no plano §3.
- **Heal esperado pós-deploy**: re-syncs diários (E-70) — cada job/dia lê até 200 detalhes dos pendentes daquele dia → plano volta → de-para resolve → confirmadas reaparecem no filtro IPASGO (convergindo para ~2.601 conforme os vínculos de plano do E-04 forem ajustados).

## [2026-12-29] — IPASGO: OP25 Reapresentar guia negada/cancelada (ícone no frontend com justificativa; gera NOVA guia no portal)

- **Pedido**: reapresentação de guia (HAR `Reapresentar_solicitacao_ipasgo.har`, 29/12) válida para guias **negadas ou canceladas** — ícone com tooltip no frontend que abre campo de observação (justificativa); ao enviar, cria 1 job da OP e devolve os dados da OP11 da guia no JSON do resultado, **sem criar job de OP1** (tudo via requisição JSON, sem browser).
- **Worker** (`6-ipasgo`): nova `op25_reapresentar_guia.py` — bootstrap/OP11-chain reaproveitados da OP24; `Localizar` → valida `Situacao` Negad/Cancelad → `GET /ReapresentacaoGuia/GetProcedimentosToReapresentacao?param=<base64>{"NumeroGuiaOperadora","NumeroGuiaPrestador","TipoGuia"}` → monta payload fiel ao HAR (Quantidade←quantidadeSolicitada, Valor←valorUnitario, Tabela←tipoDeTabelaTiss, motivoReapresentacao=1, cancelarGuiaOriginal=false) → `POST /ReapresentacaoGuia/ReapresentarGuia` → `IsValid=true`+`Status=1` devolve a **NOVA guia** (NumGuiaOperadora/Prestador) → encadeia **OP11 da guia original E da nova** (falha de sync não invalida). Sem `confirmar` → simulação com o payload pronto. Métodos novos no `WebPlanClient` (`get_procedimentos_reapresentacao`, `reapresentar_guia`); rotina `"25"`/`op25_reapresentar_guia` no `op_map` do scraper.
- **Hub** (`routes/guias.py`): `POST /api/guias/reapresentar` — Body `{"aba":"solicitacoes"|"autorizadas","ids":[…],"observacao":"…"}` (máx. 100): só convenio 6; status precisa conter Negad/Cancelad; observação obrigatória (≤4000); dedupe por job OP25 pendente/em execução da mesma guia; job `rotina="25"` com `confirmar:true` e `solicitacao_id`/`base_guia_id`. Dispatcher normaliza `op11_data` → import genérico grava em `base_guias` (mesmo caminho OP15/OP22/OP24).
- **Frontend** (`BaseGuias.jsx` + novo `ReapresentarGuiaCell.jsx`): ícone **RotateCcw** com tooltip nas duas abas para IPASGO negada/cancelada; clique abre popover (portal em document.body, mesma mecânica da SolicitacaoObservacoesCell) com textarea de justificativa; Enviar chama o endpoint e o polling atualiza a lista.
- **Catálogo**: migration `0143_reapresentar_guia.sql` + `scripts/apply_migration_0143.py` (seeds `worker.integrador_operacoes`, `public.integrador_operacoes`, `convenio_operacoes`; dispatch do conv. 6 não depende do seed — guard de catálogo é só para integradores de agendamento). **Não aplicada ainda** (produção).
- **Verificação**: 7 unitários offline OK (`Local_worker/tests/test_op25_reapresentar_guia_unit.py` — stubs de scraper/client contra os valores do HAR: mapeamento do payload, parse Key/Value, nova guia, guards de elegibilidade/observação, simulação sem POST, chain OP11 ×2); `py_compile` worker+backend ok; vite build verde. Doc do fluxo: `Local_worker/docs/fluxos/6-ipasgo/op25_reapresentar_guia.md`.
- **Pendências**: aplicar migration 0143 na produção; QA ao vivo com uma guia negada real (simulação → `confirmar`).

## [2026-12-29] — CAESAN: importação trocava dia/mês da `data_atendimento` (pd.to_datetime sem dayfirst)

- **Pedido**: jobs do CSV de hoje (dd/mm/aaaa) chegaram ao portal CAESAN com **01/04/2026** no lugar de **04/01/2026**.
- **Causa**: `fmt_data` em `_import_caesan_sync` (`routes/jobs.py`) usava `pd.to_datetime(val)` sem `dayfirst` — `pd` lê `04/01/2026` como **1º de abril** (padrão US) e devolvia `01/04/2026`, que ia no job. O `aaaa-mm-dd` visto no portal é o contrato normal do `input[type=date]` na OP1 (dd/mm/aaaa → ISO) — não era o bug. Datas com dia ≤ 12 trocavam silenciosamente; dia > 12 o pandas já caía em day-first (por isso nem toda linha falhava). O guard de data passada da strategy não pega o caso: a data trocada cai no futuro em relação ao dia da importação.
- **Correção**: parse explícito day-first (`%d/%m/%Y`, `%d/%m/%y`, ISO, `%d-%m-%Y`) + fallback `pd.to_datetime(dayfirst=True)`; mesma correção em `format_excel_date` do import Fature (mesma classe de bug latente para strings dd/mm/aaaa).
- **Verificação**: casos de teste inline (04/01/2026→04/01/2026; ISO de célula xlsx `2027-01-04`→`04/01/2027`; `13/01/2027` idem; vazios/`nan`→''). `py_compile` ok.
- **Atenção**: jobs já importados com a data trocada têm o parâmetro gravado errado — re-importar o CSV (ou corrigir o job) para as linhas afetadas.

## [2026-12-29] — Evoluir (100): OPs de escrita da agenda (OP10/OP11/OP12) + correção de vínculo IPASGO

**Pedido:** paridade de domínio com o CLMF na agenda (plano_evoluir_implantacao_ops.md, backlog E2–E4 do plano de integradores §12.2) e correção de pacientes não-IPASGO exibidos como IPASGO.

**Correção:**
- OP9: removido o fallback que inferia o convênio pelas carteirinhas do paciente — carimbava IPASGO (conv 6) em pacientes de outros planos e apagava o nome do plano do portal (diretriz PO: de-para ausente = SEMPRE pendente p/ ajuste manual). Log do sync passa a contar pendentes.
- OP9: resolução do paciente ganhou fallback por `Carteirinha.id_paciente` (UUID do portal, exato) — caso ANA BEATRIZ (nome divergente + carteirinha com traço); `id_carteirinha` da linha usa a carteirinha resolvida por qualquer caminho.
- Reparo de dados (28/12): 55 agendamentos do Evoluir com plano pendente no de-para mas convênio velho (6/1/16) → NULL (script `reparar_convenio_agendamentos_evoluir.py`).

**Novidade (escrita da agenda):**
- OP10 `confirmar_agendamento` (duas ações: confirmar; `remover=true` desfaz), OP11 `registrar_falta` (motivo pelo de-para `motivo_falta` — sem vínculo → 422), OP12 `remover_falta`. Mecânica comum: identidade pela chave completa do agendamento (sem UUID), re-leitura antes/depois, simulação sem `confirmar`, 401 → login+retry, recusa → erro no item.
- Estratégia `EvoluirStrategy` ganha os 3 métodos; consumer único `_sync_evoluir_escrita_agenda` (só itens ok efetivos; Falta desvincula guia e devolve saldo); seeds via script (`seed_op1{0,1,2}_evoluir.py`, ativo=false → ativação por `--ativar`); E-50 gating por linha por `id_integrador` com fallback ao convênio (PipelineAgendamentos).
- Limpeza: receptor `chunk_op9` (V2) removido do webhook; docs (matriz/runbook/fluxos) alinhadas à onda 2 implantada.
- OP9 V5.2: itens sem plano (grade não o traz; relatório só lista 'em aberto') recebem `nome_plano_saude`/`plano_saude_id` pelo detalhe `/api/agenda/{uuid}` (limite 200/job) — sem isso Confirmadas ficavam sem convênio (causa de 'confirmados = 0' e da alternância Ipasgo/—).
- `GET /convenios/active-in-range` deduplica por id_convenio (grafia mais frequente) — corrigia 'IPASGO duas vezes' no filtro.

**Verificação:** pytest 387 passed (+18 novos: convenio de-para, escrita, estratégias) · consumer OP9 LOCAL TUDO OK · unitários de worker op9 (81) / op10 / op11 / op12 TUDO OK · capturas ao vivo dos endpoints de escrita no agendamento fictício (`Local_worker/docs/fluxos/100-evoluir/mapa_agenda_escrita_2026-12.md`) · build frontend verde.

**Pendências:** deploy Render (leva o heal do IPASGO/carteirinha — após, 1 re-sync OP9) · seeds de produção das OPs de escrita (ativo=false; ativação pós QA-E04) · QA-E04a/b/c com frota local · revisão PO do vínculo `Bradesco Convencional → 20` (diretriz: = BRADESCO).

Formato: Keep a Changelog adaptado. Datas em AAAA-MM-DD. Detalhes completos de cada release nos docs referenciados.

## [2026-12-28] — IPASGO: guia parcialmente autorizada mostrava "0 autorizado"; cancelar guia na aba Autorizadas (restrito a guia com execução)

- **Pedido**: guia 28195488 mostrava 25 solicitado / **0 autorizado** no hub sendo que o portal exibe **20**; e faltava o ícone de cancelar na aba **Autorizadas**, com a restrição de só guias que já possuem alguma execução.
- **Causa** (OP11, `op11_import_guias_api.py`): na liberação **parcial** o portal marca as sessões aprovadas como **`Liberado`** e as demais como `Negado`/`Pendente` (28195488: 25 itens = 20 `Liberado` + 5 `Negado`; `CodigoAMBESituacoes: ["20 - 0.00.11.19-3 - Liberado", "5 - … - Negado"]`; `SituacaoTiss = "Parcialmente autorizada"`). O contador só somava itens exatamente `Autorizado` → 0.
- **Correção — worker**: contador agora soma itens `Autorizado` **ou `Liberado`**. Re-sincronia ao vivo da guia (job #32340): `base_guias` e `solicitacoes` passaram de `sessoes_autorizadas = 0` → **20** (exibição 25/20). Demais guias parciais antigas corrigem na próxima re-sincronia da guia. Nota: `base_guias.saldo` da linha segue 25 (o trigger só recalcula saldo em INSERT para convênios fora de Unimed) — o **saldo exibido** na aba é recalculado como autorizado − (realizadas + a confirmar) e já reflete o 20.
- **Correção — cancelar na aba Autorizadas**: endpoint `POST /api/guias/autorizadas/cancelar` (Body `{"ids": [base_guias.id]}`) — cria jobs OP24 (`confirmar: true`) **restrito a guias que já possuem execução** (agendamento `Confirmado`/`Faturado`/`Faturamento Solicitado` vinculado pelo `numero_guia` — mesmo critério da coluna "Realizadas"); sem execução → ignorada (`sem_execucao`); já `Cancelad` → ignorada; job OP24 da mesma guia na fila → ignorada. Frontend (`BaseGuias.jsx`): ícone **Ban** por linha na aba Autorizadas só quando `sessoes_realizadas > 0`, com `confirm` avisando a quantidade de execuções e que o portal pode recusar (ex.: guia em lote faturado → job com erro, guia intacta). O endpoint das Solicitações segue o da entrada anterior.
- **Verificação**: micro-teste do contador (parcial 25/20; plena 3/2); re-sync ao vivo (#32340 → 20 em `base_guias` e `solicitacoes`); endpoint por chamada direta só nos caminhos seguros — ids vazios → 400, id inexistente → ignorada, **2 guias autorizadas sem execução → `sem_execucao` sem criar job** (jobs OP24 inalterados). JSX/vite ok; health :8000/:8001. Nada commitado.

## [2026-12-28] — UI de cancelar solicitações IPASGO: checkbox (uma ou várias) + ícone por linha na aba Solicitações

- **Pedido**: não havia como cancelar solicitação/guia pelo frontend; queria checkbox para selecionar uma ou várias e cancelar as selecionadas.
- **Backend** (`routes/guias.py`): `POST /api/guias/solicitacoes/cancelar` — Body `{"ids": [...]}` (máx. 100). Por solicitação do tenant no convenio 6: já com status 'Cancelad' → ignorada; com job OP24 pendente/em execução para a mesma guia → ignorada (sem duplicar na fila); senão cria 1 job rotina `24` com `confirmar: true` + `solicitacao_id`. O cancelamento real continua no worker (OP24 com idempotência/confirmação); o status do hub vira `Cancelado` pela OP11 encadeada (comprovado: guia 28167848 já aparece `Cancelado (Aguardando documentação)` na aba).
- **Frontend** (`BaseGuias.jsx`, aba Solicitações, só convenio 6): coluna de checkbox (selecionar todas as canceláveis visíveis no cabeçalho), ícone **Ban** por linha nas ações e barra de lote acima da tabela quando há seleção ("N selecionada(s)" + **Cancelar selecionadas**, vermelho) — ambas com `confirm` listando as guias antes de enviar; chamam o endpoint novo e reutilizam o polling de 10 s (`handleJobCreated`) para atualizar os status. Linhas já canceladas não são selecionáveis.
- **Verificação**: JSX/vite ok; endpoint testado por chamada direta (somente caminhos seguros): ids vazios → 400, ids inexistentes → ignoradas, já canceladas → `ja_canceladas` **sem criar job** (contagem de jobs OP24 inalterada). Nada commitado.

## [2026-12-28] — Bradesco Autorize: novo autenticador em 2 etapas; URLs no domínio APEX (causa raiz ao vivo); senha do hub desatualizada; select de rotinas sem duplicatas

- **Pedido**: o autenticador do Autorize (Polimed/Orizon) mudou de página e de fluxo — em `loginAutenticador` o login agora exige primeiro o campo `id="login"` + botão `//*[@id='formIdentificacao']/button` e, na tela nova que carrega, `id="senha"` + botão `//*[@id='formLogin']/button`. O `op0_login` vigente preenchia usuário+senha numa tela única (`name="usuario.login"`) → login quebrado e todas as ops dependentes comprometidas. HAR do fluxo novo fornecido (`login_AUTORIZE.har`, 94 entries). Na sequência: o select "Rotina / Operação" do Bradesco estava confuso (2 opções para cada login + mojibake).
- **Mapeamento (HAR + diagnóstico ao vivo, `Local_worker/test_scripts/diag_op0_*.py`)**: (1) `POST /autenticadorOrizon/identificarUsuario` (~1,4s) → 302 → tela de senha `authSSO` que **exige `sessionStorage.autenticadorLoginIdentificado`** (só a etapa 1 seta); (2) `POST /authSSO/autenticar` → 2 páginas-ponte auto-submit → **home `/autorize/prestadores/home?tokenHashUsuario=<JWT>`** = login completo. Sessão: cookie `xtkn` + JWT exp 30 min; sessão única por navegador (`sessaoUnica=BLOQUEIO`); erro de credencial em `span.erro-titulo`; senha expirada → redirect `/autorize/senha-expira`.
- **Correção — worker** (`Local_worker/Worker/1-bradesco`): `op_autorize/op0_login.py` reescrito para as 2 etapas com **esperas por poll, sem `time.sleep` fixo** — tela de senha via `aguardar_clicavel` (`DEFAULT_TIMEOUT`) e pós-login via poll da URL de sucesso (`LONG_TIMEOUT`); "já logado" defensivo pela URL da home/botão Sair; **senha expirada → `LOGIN_REJEITADO: Senha expirada — atualize sua senha no portal Autorize`**; erro de credencial na identificação OU na senha capturado de `span.erro-titulo` → `LOGIN_REJEITADO: <texto>` (confirmado ao vivo); sem home e sem erro reconhecido → fatal com URL final no log. `config/constants.py`: novos seletores + `LOGIN_FIELD_USERNAME` antigo REMOVIDO (sem fallback — migração definitiva).
- **Causas raiz ao vivo (FND-3/FND-4)**: (1) **URLs no www quebravam o login novo**: cookies host-only (`JSESSIONID@www.polimed.com.br`) + redirect do POST para o **apex** (`polimed.com.br/authSSO`) → authSSO servida sem sessão, em "modo identificação", sem erro visível. O manual funcionava porque navega pelo apex. Correção: `config/settings.py` → `PORTAL_URL`/`OP1_URL` agora `https://polimed.com.br/...` (validado ao vivo: pelo apex a identificação passa de primeira). O F5/BIG-IP deste portal é balanceamento, não anti-bot (o caso F5/anti-bot é o da AMIL — PO). (2) **Senha do hub desatualizada** (10ch vs atual 12ch): única tentativa com a senha antiga foi rejeitada com `"Usuário ou senha inválido(s)."` (capturada pelo novo tratamento — o contrato fatal sem retry cumpriu o papel de não martelar o portal); credencial regravada com Fernet via script, fonte = senha do login manual bem-sucedido do HAR, sem exibir valores.
- **Correção — allowlist de sessão (2 bugs latentes do fluxo novo)**: `core/session_check.py` (NOVO, função pura) → `sessao_autorize_valida(url)` usada pelo gate de `need_login` do `core/scraper.py`: (a) home nova no domínio **apex sem www** → `startswith("https://www.polimed...")` nunca bateria; (b) home carrega **`loginPrestador=<user>` na query** → check de "login" no **PATH** (`urlparse`), não na URL inteira. Branch `fature` do gate intocado (escopo).
- **Correção — select de rotinas (PO: dado via script, NÃO migration — registro inicial no `migrations_log` revertido)**: `backend/scripts/fix_catalogo_bradesco_2etapas.py` corrige o catálogo `convenio_operacoes` do convenio 1 — labels únicas por fluxo com o portal indicado (`Login — Autorize (Polimed)` / `OP1 — Solicitar Autorização SADT (Autorize)` / `Login — Faturi (Orizon, com MFA) 🔐` / `OP1 — Consultar Status de Guias (Fature)`), mojibake ("AutorizaÃ§Ã£o") eliminado. `frontend/src/pages/Importacoes.jsx`: fim das 2 `<option>` hardcoded (o select renderiza só o catálogo — fonte única/DRY; o hub já aceita `op0_login`/`op0_login_fature` standalone).
- **Sessão/cookies/tokens (decisão PO, no plano)**: mantida a sessão viva no driver (pool + allowlist + `strict_session_affinity`); **nada persistido** — JWT 30 min + guardas de `sessionStorage` tornam captura/replay sem valor (login via API pura descartado). Pendência futura: OP de leitura do Autorize via API REST com `tokenHashUsuario` extraído do browser (padrão `9-amil/session_extractor`), só quando existir a OP.
- **Verificação**: unitários **45/45** (`test_op0_login_autorize.py` 16 — ordem das 2 etapas, skips, fatais `LOGIN_REJEITADO` incl. block-session, allowlist apex/query, contrato de seletores; `test_mfa_bradesco.py` + `test_fature_cascata.py` não-regressão 29). **Ao vivo — smoke final VERDE (28/12 16:50, 14,6s, ciclo completo)**: login 2 etapas → home `/autorize/prestadores/home` → OP1 dependente com a sessão → **logoff via Sair (`id='sair'` confirmado na home nova) → sessão encerrada no servidor** — valida também o logoff gracioso do pool. Diagnóstico isolou FND-3/FND-4 com performance log CDP; caminhos de erro validados ao vivo: senha antiga (`"Usuário ou senha inválido(s)."` → fatal) e sessão única (`block-session` → fatal com instrução, 16:12). Sem martelada em nenhum caso.
- **SESSÃO ÚNICA/LGPD + logoff obrigatório (FND-6, incidente 28/12 16:00)**: com sessão já ativa, o portal novo aceita identificação+senha e redireciona para **`/autorize/block-session`** — *"Já existe uma sessão logada com este usuário..."* — **sem botão "derrubar"** (o diálogo do fluxo antigo foi removido pelo portal; LGPD 1 login/usuário). Um smoke que terminou em `driver.quit()` sem logoff deixou sessão presa no servidor por ~30 min, bloqueando novos logins (relato do PO). Correções: op0 detecta block-session e falha `LOGIN_REJEITADO` FATAL com mensagem acionável ("encerre a sessão anterior ou aguarde ~30 min" — retry não resolve); handler "derrubar" morto removido do op0; **disciplina de logoff** — pool (`close_driver` já clica `id="sair"`) + todo smoke/diag fazem logoff via Sair antes do quit, com logoff de emergência no `finally` (`smoke_op0_login_autorize.py` atualizado; `diag_op0_bloqueio_ativo.py` novo registra a página de bloqueio; `diag_op0_logoff_sessao_unica.py` cancelado e removido). Unitários 45/45 (novo caso block-session).
- **Pendências**: (1) job real pela fila (select "Login — Autorize (Polimed)") + job OP1 para exercitar dispatcher/pool/affinity de ponta a ponta; (2) **segurança** — sanitizar/deletar o HAR (senha em claro + JWT completo); (3) produção/Render: rodar o mesmo script de catálogo quando o hub subir (política D11); (4) nada commitado. Detalhes: `backend/docs/plano_login_autorize_2etapas.md` e `Local_worker/docs/fluxos/1-bradesco/op_autorize/op0_login.md`.

## [2026-12-26] — IPASGO: OP23 (dados da fatura/NF no WebPlan) e OP24 (cancelar guia/solicitação, com `confirmar: true`)

- **Pedido**: transformar em OP a consulta de fatura validada ao vivo (e-mail do IPASGO pedindo NF de fatura que já tinha sido emitida — caso 1915273/NF 451) e criar a OP de cancelar guia/solicitação a partir do HAR `cancelar_solicitacao_ipasgo.har`.
- **Descoberta do HAR** (`Local_worker/docs/fluxos/6-ipasgo/op24_cancelar_guia.md`): o botão Cancelar da tela `LocalizarProcedimentos` faz `POST /LocalizarProcedimentos/Cancelar` com **~489 campos** — a serialização jQuery do **viewmodel da linha** que a tela já carregou (escalares + `ChavesUtLib[]`/`Situacoes[]`/`Itens[i][18 campos]` + ~58 flags de tela), sem token anti-forgery, sem campo de motivo obrigatório; resposta `{"Guias":[{"NumeroGuiaPrestador","StatusCancelamentoGuia":0}]}` e a guia passa a `Cancelado`.
- **Worker** (`Local_worker/Worker/6-ipasgo`): **`op23_dados_nota_fatura.py`** — bootstrap em `GuiasTISS/Relatorios/ViewRelatorioServicos` + `POST /Relatorios/GetDadosNotaFatura` (`chave=<fatura>&codigoEntidade=<prefixo do prestador>&tipoEntidade=2`); leitura apenas. **`op24_cancelar_guia.py`** — consulta a guia no `/LocalizarProcedimentos/Localizar`, **serializa a linha do portal** no formato jQuery (bool minúsculo, `null`→`""`, `/Date(ms)/`, `k[]`, `Itens[i][campo]` + flags de item) e anexa o bloco de viewmodel do HAR só para chaves que a linha não trouxer; `StatusCancelamentoGuia != 0` → erro; confirmação por re-consulta (`Situacao` com "Cancelad"); idempotente (`ja_cancelada`); encadeia a OP11 (`skip_login`) — o import genérico do hub grava `Cancelado` na `solicitacoes.status_solicitacao` (mesmo caminho da OP15/OP22). `core/webplan_client.py`: `get_dados_nota_fatura` e `cancelar_guia` (lista de pares preserva ordem/duplicatas). `core/scraper.py`: `op_map` += `"23"`/`"24"` (e nomes completos).
- **Hub**: `routes/jobs.py` — rotinas `23`/`24` na lista standalone do convenio 6 com validações (OP23 exige `fatura`; **OP24 exige `guia` + `confirmar: true`** — sem isso 400, o cancelamento nunca sai por acidente); `services/guias_sync_service.py` — OP23 em `ROTINAS_NAO_IMPORTAVEIS` (resultado só em `result_data`; evita linha fantasma em `base_guias`).
- **Segurança**: sem `confirmar` o worker devolve `{"status":"simulacao"}` sem nenhum POST; a guia já cancelada é `ja_cancelada` idempotente (bootstrap + Localizar, nada destrutivo).
- **Verificação**: unitários **34 checks** (`scratch/test_ipasgo_op23_op24_unit.py`, dublês sem rede: serialização, viewmodel sem duplicar, simulação, recusa do portal, não-confirmação, relogin, client com FakeSession); hub — `create_jobs` direto recusa os 3 casos inválidos com 400 e aceita o válido; ao vivo — OP23 na fatura 1915273, OP24 sem `confirmar` → `simulacao` e OP24 com `confirmar` na guia 28167848 (já cancelada) → `ja_cancelada`. Docs `docs/fluxos/6-ipasgo/op23_*.md`/`op24_*.md`. Formas numéricas "23"/"24" no `op_map` valem após o próximo restart dos workers (as formas completas `op23_…`/`op24_…` funcionam a quente pelo fallback).
- **Pendências**: nada commitado; Render sem estas mudanças. Botão de cancelar na aba Solicitações ficou para depois (disparo hoje via `POST /api/jobs/`/fila).

## [2026-12-19] — Paciente do Evoluir aparecendo como IPASGO (era Bradesco); CRUD de Carteirinhas ganha o campo de convênio na edição

- **Relato**: Júlia Cardoso Fernandes aparecia como **IPASGO** no frontend, mas é paciente **Bradesco**; ao editar carteirinhas, o convênio do paciente não aparecia — suspeita de erro de frontend ou de vínculo perdido no banco.
- **Diagnóstico** (somente leitura, produção): (1) **CRUD** — o vínculo carteirinha↔convênio está intacto (**0 de 612** carteirinhas do tenant 14 com `id_convenio` nulo); o que faltava é o modal de edição (`EditCarteirinhaModal.jsx`) **não ter campo de convênio nenhum** — ele lê `id_convenio` do registro só por baixo (máscara/validação) e o `PUT /carteirinhas/{id}` já aceita `id_convenio`. (2) **Júlia** — carteirinha 5889 estava com `id_convenio = 6` (IPASGO) desde uma **importação em lote de 18/08** que criou 153 carteirinhas com o número da carteirinha colado em `codigo_beneficiario`; o próprio portal IPASGO responde **`NAO_ENCONTRADA`** para 127 das 153 (e hoje: 127 de 410 carteirinhas IPASGO). O tenant não tem NENHUMA carteirinha Bradesco (só IPASGO 410 + CAESAN 202). Como o Evoluir só traz o plano no relatório (a grade não traz) e `'Bradesco Especial'` está **sem binding no de-para**, o consumer fechava o convênio pela **única carteirinha do paciente** → IPASGO.
- **Correção — frontend** (`EditCarteirinhaModal.jsx`): campo **Convênio** (Select pré-preenchido com o do registro; se a lista do usuário não o incluir, entra como opção para não aparecer vazio), salvo no PUT e usado na validação/máscara/bloco de código IPASGO; nota de que mudar o convênio revalida o código do beneficiário.
- **Correção — backend** (`routes/carteirinhas.py` PUT): mudança de convênio agora passa pela **mesma checagem de permissão da listagem** (`get_allowed_convenio_ids`) — sub-usuário não pode mover a carteirinha para um convênio que não gerencia.
- **Correção — dados (produção, 1 linha, autorizado no relato)**: carteirinha 5889 `id_convenio` **6 → 1 (BRADESCO)**; re-sincronia da janela 14–18/12 reescreve `id_convenio`/`nome_convenio` dos agendamentos dela (o upsert sobrescreve a cada sync; linhas `Excluído` mantêm o histórico). Cache do tenant invalidado.
- **Pendências (decisão do PO)**: (1) as demais **127 carteirinhas IPASGO com `NAO_ENCONTRADA`** — pacientes de outros planos; corrigir caso a caso no próprio CRUD (agora com o campo de convênio; salvar revalida no IPASGO). (2) de-para: `'Bradesco Especial'`, `'Caesan Especial ( De 6 A 8 Sessões)'`, `'Fusex Convencional'`, `'Samp Especial'`, `'Saúde Caixa - Individual'` seguem sem binding — 221 vivos na janela sem convênio e 27 com plano no nome sem `id_convenio`; vincular no de-para (ex.: Bradesco Especial → 1) corrige em bloco na próxima sincronia. (3) nada commitado; Render sem estas mudanças.

## [2026-12-19] — Evoluir OP9 V5.1: número da guia chega ao hub (rota Pré-Faturamento; a guia é por ITEM de procedimento); guia fora da base sinalizada no frontend

- **Pedido**: agendamentos do Evoluir vêm com número de guia, mas o frontend não exibia; guia importada que não consta na base → ícone com tooltip "guia não cadastrada ou digitada incorretamente". Detalhe do PO: no Pré-Faturamento um agendamento com mais de um procedimento tem **um item por procedimento** (cada um com a sua guia) — é o motivo da `agendamento_itens` planejada (plano TISS §0.3).
- **Sondagem** (jobs #32120–#32123 + sonda standalone fora do worker, 14–18/12, tenant 14): a grade não traz `numero_guia`. Fontes: **Pré-Faturamento** `GET /painel/relatorios/guias-subiram?paciente_id=0&data_inicial&data_final` (~3,5 MB / 30 s por 5 dias; **não mandar `plano_saude_id`** → HTTP 500; filtra pela data de *faturamento*) e **detalhe** `GET /api/agenda/{uuid}` (1–4 s). O Pré-Faturamento tem uma linha por item: `td.guia-cell` com `data-id` = UUID do agendamento e `data-item-id` = UUID do item; o detalhe traz `procedimentos_guias [{id, numero_guia, …}]` só quando há mais de um procedimento. Na janela: 927 linhas, 913 atendimentos, **14 com 2 itens**. A célula "Guia" também traz `Em Analise` (143) e `Particular` (27) — não são número de guia.
- **Worker** (`Local_worker/Worker/100-evoluir/op/op9_sincronizar_agendamentos.py`, V5.1): Pré-Faturamento em fatias semanais + detalhe só para concluído/confirmado fora do relatório (até `DETALHE_LIMITE` = 150; nunca derruba o job). Item vivo sai com `numero_guia` = a 1ª guia do atendimento, ou `''` quando o portal não tem número (nova/pré-confirmada/falta fora do relatório, `Em Analise`, `Particular`); com mais de um procedimento sai também `guias_itens: [{item_id, numero_guia}]`; sem a chave = sem informação. Log `Guias do portal (Pré-Faturamento + detalhe): …`.
- **Consumer** (`_sync_evoluir_op9`): a chave `numero_guia` do item é **autoritativa** — número → `agendamentos.numero_guia` com **saldo −1** na `base_guias` do tenant (nova `_descontar_saldo_guia`, espelho exato do +1 de `_unlink_guia_if_eligible`; as duas agora pegam a mesma linha por `id`); `''` → desvincula e devolve o saldo; sem a chave → não mexe; `Falta` fica sem guia (regra do hub) mesmo se o portal lista uma; lote enviado/fechado mantém a guia do hub; relê a linha antes (`populate_existing`). O INSERT do upsert não carrega mais guia (antes gravava a do portal sem descontar saldo). Log `guias do portal: N atendimentos com guia — vinculadas/trocadas/removidas/mantidas | X de Y guias não cadastradas na base do hub`.
- **Backend** (`routes/agendamentos.py`): `GET /agendamentos/` devolve **`guia_cadastrada`** (a guia existe na `base_guias` do mesmo tenant — `EXISTS`) e passa a trazer **uma linha por agendamento**: o `OUTER JOIN` direto com `base_guias` repetia o agendamento para cada registro da guia quando os registros tinham saldo diferente (o `Query` legado só descarta linhas idênticas) — efeito pré-existente, que as guias do Evoluir recém-vinculadas tornaram visível (12 agendamentos dobrados em 14–18/12). Saldo/captura agora vêm de subconsultas escalares (registro de menor id, o mesmo que o consumer debita/credita); nas guias de registro único o valor é o mesmo de antes (7.959 conferidos no LOCAL).
- **Frontend**: novo `components/GuiaNaoCadastrada.jsx` (predicado `guiaNaoCadastrada` + ícone `AlertTriangle` com tooltip **"Guia não cadastrada ou digitada incorretamente"**, mesmo padrão do aviso de carteirinha) em `Agendamentos.jsx` e `PipelineAgendamentos.jsx`, ao lado do chip da guia. Payload sem o campo (cache de 20 s / backend antigo) infere o cadastro pelo saldo/captura — não acende falso.
- **Verificação**: unitários — worker **81 checks**, consumer **55 checks** contra o LOCAL com rollback (nova seção de guias: vínculo com débito, guia fora da base, `''` desvincula com crédito, item sem a chave intocado, Falta sem guia, multi-procedimento, lote enviado mantém, troca, exclusão por ausência devolve saldo, idempotência, rollback limpa `base_guias`). **Ao vivo** (tenant 14, janela 14–18/12): #32125 — worker `720 com guia (relatório 715, detalhe 5) | 464 sem guia | 140 com guia em análise no portal (sem número) | 27 particular | 0 sem informação | 14 atendimentos com mais de um procedimento`; hub `vinculadas 720 | 313 de 464 guias não cadastradas na base do hub | hub na janela 89 / 26 / 857 / 379 / 96 × legenda do portal → batem`. Banco: 720 linhas Evoluir com guia, 0 falta com guia; saldos das 151 guias cadastradas (todas IPASGO) 2.509 → 2.205 = **exatamente −1 por cada um dos 304 atendimentos** (151/151 guias conferidas contra o retrato de antes); KPI "pendentes" (Confirmado sem guia) 883 → 163; `GET /agendamentos/` da janela: 1.447 linhas = 1.447 agendamentos (antes 1.459), `guia_cadastrada` em todas (304 com guia cadastrada, 416 com guia e não cadastrada, nenhuma sem guia sinalizada). #32126 (mesma janela, idempotência): `vinculadas 0, trocadas 0, removidas 0, mantidas 0`, saldos e contagens idênticos.
- **Pendências**: (1) **Multi-procedimento**: `agendamentos` é 1:1 com procedimento — hoje só a 1ª guia entra em `numero_guia`; os itens (`guias_itens`) ficam só no payload do job (jobs são limpos, não é armazenagem). O destino é a `agendamento_itens` planejada; criar a tabela é migration em produção (D11 — aguarda autorização do PO). (2) **313 guias (416 atendimentos) não cadastradas** na base do hub → acendem o aviso; importar as guias do IPASGO (OP11) ou cadastrá-las apaga o aviso e passa a baixar saldo. (3) Uma guia IPASGO (final 650532) ficou com **saldo −1**: o portal registra 2 atendimentos vivos nela e a base tinha saldo 1 (deriva anterior, agora visível). (4) 140 atendimentos com guia **em análise** e 27 **particulares** ficam sem guia no hub (não há número no portal). (5) O backend implantado no Render segue sem o consumer/rota novos (nada foi commitado).

## [2026-12-19] — Evoluir OP9 V5: a grade é a fonte do status; hub fecha com a legenda da Agenda do portal (89 · 26 · 857 · 379); reposição/substituída/ausente da grade/duplicata → Excluído

- **Sintoma** (re-sincronia de 14–18/12): hub com **183 "A Confirmar"** contra **89 Agendados** na legenda da Agenda do Evoluir; atendimentos `confirmada` (ex.: Júlia Cardoso Fernandes, 18/12 16:00) entravam como "A Confirmar".
- **Diagnóstico** (modo `diag` da OP9, jobs #32114–#32116): a legenda do portal é literalmente a contagem do campo `status` da grade — e é o que `GET /api/obtem-indicadores-agenda?dataInicial&dataFinal` devolve: `nova`=Agendados, `confirmada`=Confirmados, `concluida`=Evoluídos, `falta`=Faltas, `substituida`=Substituições, `reposicao`=Reposições (além de `qtdepreconfirmados`). A V4 casava relatório × grade por (paciente, horário) e, quando constava nos dois, entregava o status **do relatório** (`Nova`); o relatório só lista o que está em aberto, então 94 linhas já `confirmada`/`falta`/`concluida` entravam como "A Confirmar". A deduplicação por (paciente, horário) ainda descartava o **2º atendimento paralelo** do mesmo paciente (41 casos com sala/profissional diferentes). As 50 linhas `Reposicao` do relatório eram gravadas como agendamento. As 279 faltas do print eram de um momento anterior: o próprio portal passou a informar 379.
- **Correção — worker** (`Local_worker/Worker/100-evoluir/op/op9_sincronizar_agendamentos.py`, V5): a **grade é a fonte** (esqueleto e status); o relatório só empresta o plano, casando pela **chave completa** `nome|data/hora|sala|profissional` (texto normalizado; 1×1 por paciente+horário quando a sala/profissional mudou, mantendo o texto já gravado no hub); `reposicao` (marcador — a reposição realizada é um filho com status normal e continua entrando), `substituida` e canceladas vão em `excluidos`; mesma chave completa repetida fica o status mais avançado; consulta os **indicadores do portal** e loga `portal × entregue` (WARN se divergir); grade indisponível → só o relatório em aberto, sem exclusão. Payload ganha `indicadores`.
- **Correção — consumer** (`_sync_evoluir_op9`): status sempre da grade; **chave canônica** (item cuja chave normalizada bate com uma linha já gravada reusa o `id_externo` gravado — relatório "Dos Santos" × grade "dos Santos" não duplica mais); com a grade lida inteira (`contagem.grade_na_janela`, grade vazia com relatório não-vazio não conta), a linha do portal que **sumiu da grade na janela** vira `Excluído` e a **duplicata antiga** do mesmo atendimento (texto diferente, 33 casos) também; `Faturado`/`Faturamento Solicitado` são poupados da exclusão por ausência; **`numero_guia` e `Tipo_atendimento` do hub não são mais apagados** pelo upsert (a grade não os traz — antes cada sincronia zerava a guia vinculada sem devolver o saldo); log final `hub na janela × legenda do portal → batem | DIVERGEM` (WARN), com `flush` antes da contagem (sessão sem autoflush).
- **Verificação**: unitários — worker **54 checks** (`scratch/test_op9_evoluir_worker_unit.py`), consumer **38 checks** contra o LOCAL com rollback (`scratch/test_op9_evoluir_consumer_local.py`). **Ao vivo** (tenant 14, janela 14–18/12): #32117 entregou 89/26/857/379 e bateu com o portal em todas as categorias, mas o hub ficou 34/869/392 — 33 atendimentos gravados em dobro por sincronias antigas (texto do relatório × da grade); com a recolhida de duplicatas, #32118: `hub na janela: a confirmar 89, confirmado 26, evoluído 857, falta 379, excluído 96 × legenda do portal: 89, 26, 857, 379 → batem`; #32119 (idempotência) idem, nada excluído a mais. Banco: 1.447 linhas Evoluir na janela = 1.351 vivas + 96 `Excluído`, **0 duplicatas vivas**.
- **Pendências**: (1) 237 das 1.351 linhas vivas sem `id_convenio` (16 com o nome do plano do relatório sem binding): de-para pendente do tenant, inalterado. (2) O backend implantado no Render segue sem o consumer novo (nada foi commitado): enquanto não houver deploy, o consumer antigo grava o status certo (o worker entrega `confirmada`/`confirmed_at`), mas sem o flag, sem `Excluído` e sem chave canônica. (3) No hub o KPI "Confirmados" soma confirmados + evoluídos (883) porque os dois são `Confirmado` com o selo "Evoluído" — a legenda do portal os separa (26 + 857). (4) A sincronia continua com "portal vence": re-sincronizar uma janela devolve ao status do portal o que foi trocado à mão no hub (convenção também do CLMF).

## [2026-12-18] — Evoluir OP9: agendamentos Concluídos (com evolução) chegam como Confirmado + flag `evolucao_registrada`; grade completa substitui o relatório "em aberto" — migration 0141 no LOCAL e em Produção (autorização expressa do PO)

- **Sintoma** (jobs #31980/#31981): a OP9 V3 trazia só 272 de ~1.400 agendamentos da janela 14–18/12 (dias 14–17 com 10/11/9/43 linhas) e o log do hub dizia `janela None..None`. Na tela, 199 das 272 linhas eram de 18/12 e a lista é ordenada por data decrescente — parecia "tudo em 18/12".
- **Causa**: a V3 (fonte única = `/painel/relatorios/agendamentos`) lia um relatório que só lista agendamentos **em aberto** (`Nova`/`Reposicao`): quando o agendamento recebe registro de evolução o status vai de Confirmado para Concluído e a linha sai do relatório (18/12: 199 linhas às 11h24 → 127 às 13h24). A grade real da janela (`GET /api/obtem-agenda-calendario`) tem 1.416 itens. `janela None..None`: o consumer lia `janela` na raiz do `result_data`, mas o dispatcher embrulha o payload em `{"status","data"}`.
- **Correção — worker** (`Local_worker/Worker/100-evoluir/op/op9_sincronizar_agendamentos.py`, V4): grade completa da janela em fatias semanais como esqueleto + relatório para o plano/convênio (casamento por paciente + data/hora); `concluida`/`confirmada`/`falta` só existem na grade e passam a ser entregues; `cancelada`/`substituida` vão na lista `excluidos`; grade indisponível → relatório-only (V3) com WARN; 401 com token → login + retry. Identidade continua a chave composta (não duplica as linhas já gravadas).
- **Correção — migration `0141_agendamentos_evolucao_registrada.sql`**: `agendamentos.evolucao_registrada BOOLEAN NOT NULL DEFAULT FALSE` (aditiva, idempotente). Aplicada no LOCAL e em Produção, registrada em `public.migrations_log`.
- **Correção — consumer** (`_sync_evoluir_op9`): Concluído → `Confirmado` + `evolucao_registrada = TRUE`; Confirmado no portal → `Confirmado`; `janela`/`contagem` lidas do envelope certo; convênio de item sem plano fechado pela carteirinha quando o paciente tem um único; `excluidos` marcam `Excluído` a linha já gravada (convenção do CLMF, desvincula a guia se elegível) sem criar linha nova.
- **Correção — frontend**: selo "Evoluído" ao lado do status (`Agendamentos.jsx`, `PipelineAgendamentos.jsx`) e aviso no modal de sincronizar de que só o período informado é importado.
- **Verificação**: unitários — worker 39 checks (`scratch/test_op9_evoluir_worker_unit.py`), consumer 24 checks contra o LOCAL com rollback (`scratch/test_op9_evoluir_consumer_local.py`). **Ao vivo** (jobs #31983/#31985, tenant 14, janela 14–18/12): grade 1.416 = 1.400 vivos + 16 substituídos; hub `1.383 agendamentos sincronizados … | 744 já evoluídos | 5 marcados Excluído`; banco: 1.412 linhas Evoluir (823 Confirmado, 368 Falta, 216 em aberto, 5 Excluído), 0 chaves duplicadas.
- **Pendências**: (1) 24 linhas de 18/12 gravadas pelos jobs da manhã (#31980/#31981) **não existem mais na grade** (removidas no portal sem status de cancelamento) e seguem `A Confirmar` — resolvido em 19/12: ausente da grade na janela → `Excluído` (entrada de 2026-12-19). (2) O backend implantado no Render precisa de deploy para consumir com o mapeamento novo (o worker já entrega `concluida`/`confirmed_at`, então o consumer antigo grava Confirmado, mas sem o flag). (3) 251 das 1.412 linhas sem convênio e 481 sem carteirinha: de-para pendente do tenant.

## [2026-12-17] — IPASGO: fechamento do aviso pós-login do WebPlan trata a fila de avisos (fim do WARN "unexpected keyword argument 'level'")

- **Sintoma**: `Aviso: checagem do modal aviso-pos-login falhou: run.<locals>.<lambda>() got an unexpected keyword argument 'level'` em jobs do convênio 6 (3 ocorrências em 17/12: #31846, #31916, #31917; 64 fechamentos normais no mesmo período). Os jobs terminavam, com ~8 s perdidos.
- **Causa (duas falhas somadas)**: (1) o WebPlan exibe os avisos pós-login **em fila, no mesmo modal** — o bundle `views/shared/_home` (`showTemplates`) fecha o aviso atual, aguarda `hidden.bs.modal` e abre o próximo em ~0,5 s, removendo o elemento só no fim da fila; a rotina fechava o primeiro, via "modal ainda visível" (era o aviso seguinte), esperava 8 s e desistia — o aviso seguinte acabava fechado pela varredura pré-OP, cujas linhas iam sem job_id; (2) `scraper.py` e `op0_login.py` passavam `log=lambda m: ...` (sem `level`) e o WARN virava um `TypeError` que escondia o motivo. Não era iframe: o único frame da página é o widget de atendimento (Veriys), oculto.
- **Correção (`Local_worker/Worker/6-ipasgo/core/utils.py`)**: `fechar_aviso_webplan` fecha a fila inteira — clica, aguarda o modal sair (≤ 6 s) e aguarda até 2 s por um próximo aviso (ou a remoção do elemento); limite de 8 fechamentos com WARN. Só clica em botão **visível e habilitado** (Recusar → X → Fechar → close; o portal desabilita `#btnRecusar` no aviso comum e X/Fechar no que exige leitura) e **nunca em `#btnAceitar`**; aviso que só oferece Aceitar fica aberto com WARN explicativo. `_avisar` torna o logger tolerante a `level`. Loggers das duas chamadas corrigidos (`level` + job_id nas linhas da varredura); sucesso volta como INFO, não mais WARN. Log: `Modal aviso-pos-login fechado (#btnXis, #btnXis; 2 aviso(s))`.
- **Verificação**: unitários com dublês — 32 checks (`scratch/test_aviso_webplan_unit.py`); **navegador real** contra uma réplica local do viewmodel do portal (Bootstrap 3.4.1 + Knockout, `scratch/test_aviso_webplan_fixture.py`, 10/10): a rotina antiga reproduz o defeito (fila de 2 → 8,4 s, falha, 2º aviso aberto; Recusar desabilitado → 8,4 s sem efeito) e a nova fecha 1/2/3 avisos em 0,4–1,9 s, respeita botão desabilitado e não aceita termos. **Ao vivo no worker** (login real, usuário 14): o portal tinha 2 avisos na fila → `Modal aviso-pos-login fechado (#btnRecusar, #btnRecusar; 2 aviso(s))`, sem WARN. Diagnóstico feito com um OP descartável no worker real (código do portal capturado do bundle ao vivo); o OP e as linhas de log de teste foram removidos. Detalhes em `docs/fluxos/6-ipasgo/op0_login.md` (seção 4).
- **Observação**: nos avisos que exigem leitura o único botão sem aceite é o Recusar (`Lido=false`), então o portal volta a exibi-los a cada novo carregamento/login; a rotina os recusa a cada vez (comportamento anterior mantido — aceitar é decisão do usuário).

## [2026-12-17] — IPASGO: PDF oficial da guia na hub (OP11 → OP12 assíncrona); botão Imprimir abre o PDF

- **Causa raiz do sintoma (job #31840)**: a OP12 disparava `window.print()` em Chrome headless (no-op silencioso) e marcava "impresso" sem aparecer em fila de impressora nenhuma. As correções intermediárias do mesmo dia (printToPDF + SumatraPDF no spooler; depois PDF gerado dentro da OP11 com `Page.printToPDF` em A4 retrato + zoom 90%) armazenavam um **print da aba**, não o PDF do portal (guia 27896383).
- **Achado**: `Relatorios/NovaViewRelatorioGuiaSPSADT?NumGuiaOperadora=..&NumGuiaPrestador=..` responde o próprio **arquivo PDF** (A4 paisagem, `Microsoft Reporting Services PDF Rendering Extension`) — é o campo `Url` que o `Localizar` devolve por guia.
- **Worker (`Local_worker/Worker/6-ipasgo`)**: novo `core/guia_pdf.py::armazenar_pdf_guia` — baixa o PDF com a sessão do portal (`WebPlanClient.download_pdf_relatorio_guia`; segunda via por `fetch` no contexto da página), valida `%PDF`/tamanho, registra a orientação e armazena em `anexos/ipasgo_guias/<guia>/guia_<guia>.pdf` (`infra/supabase_store.chave_pdf_guia`, fonte única do formato da chave). O campo `Url` do portal chega como caminho relativo (`/Relatorios/...`) e é completado com a origem do portal; URL de outro host é ignorada. **OP12 e OP5 viraram invólucros desse núcleo — não imprimem mais** (sem plano B de "print": sem PDF do portal, `PermanentError`); OP5 resolve `GuiaPrestador` em `base_guias`. **OP11 não gera mais PDF**: devolve `{"data": linhas, "guias_sem_pdf": [...]}` (guias com senha sem PDF armazenado; checagem paralela no Storage, sem navegação extra). OP1/OP15/OP22, que chamam a OP11 por dentro, adaptados ao novo formato (OP1 repassa `guias_sem_pdf`). `op/_print_spooler.py` removido, junto com `pywin32`/SumatraPDF das dependências.
- **Backend**: `guias_sync_service._agendar_op12_pdf_guias` — no consumo do resultado da **OP11 e da OP1** (convênio 6), cria um job OP12 encadeado (`depending_id`) por guia com senha sem PDF, com params herdado do job de origem (login/senha/prestador/webhook), guarda contra OP12 pendente/em processo para a mesma guia, `Log` no job de origem e savepoint (falha nesse passo não quarentena a importação). Mesmo padrão do job de consulta do multiprestador. `GET /guias/anexos/view` passa a ter mensagem 404 específica para PDF de guia. **Sem migration** (chave determinística no Storage; endpoint de anexos reaproveitado).
- **Frontend**: `utils/guiaPdf.js::abrirPdfGuiaIpasgo` — abre o PDF em nova aba (token no header, não na URL; aba aberta no gesto do clique) e avisa quando o PDF ainda não foi armazenado; para guia autorizada **sem senha** (`BaseGuias` informa `temSenha`) o aviso é específico — a hub só armazena PDF de guia com senha, importar de novo não resolveria. Usado pelos três botões "Imprimir": `BaseGuias`, `Agendamentos` e `PipelineAgendamentos` (estes dois últimos ainda criavam job de impressão via `POST /agendamentos/imprimir-ipasgo`). **Nenhum botão cria job.** O endpoint `/agendamentos/imprimir-ipasgo` foi mantido para compatibilidade.
- **Limpeza**: removidos os 39 objetos `ipasgo_guias/*/guia_*.pdf` gerados pela versão intermediária (prints) e re-agendada a OP12 para essas guias via `_agendar_op12_pdf_guias` (jobs #31846 e #31871–#31908, encadeados ao OP11 #31843): **39/39 sucesso**, todos `pdf_direto` e `paisagem` (140–144 KB).
- **Verificação**: unitários com mocks — 28 checks no worker (`scratch/test_pdf_oficial_unit.py`) e 17 no backend (`scratch/test_agendar_op12_unit.py`). **E2E do encadeamento com jobs reais** (`scratch/e2e_encadeamento_op11_op12.py`, 30/30): (A) guia com PDF → OP11 #31909 devolve `guias_sem_pdf=[]`, nenhuma OP12; (B) guia sem PDF → OP11 #31910 → consumidor cria OP12 #31911 com `depending_id` em 2 s → PDF de volta em paisagem; (C) duas OP11 da mesma guia (#31912/#31913) → 1 OP12 só (#31914). **Fluxo real já observado**: OP11 #31845 (usuário 1) → "[SYNC] 24 guia(s) …" → 24 OP12 (#31847–#31870) com PDF. Botões conferidos no dev (Playwright): `BaseGuias` (com PDF e sem senha), `Agendamentos` e `Pipeline` — nenhum POST para `/api/jobs` ou `/agendamentos/imprimir-ipasgo`. Estado final do Storage em 17/12: 63 guias com PDF, todos `pdf_direto`/`paisagem`. `vite build` OK.
- **Pendências conhecidas**: guias importadas antes desta data recebem o PDF na próxima importação que as abranger (backfill em massa não feito — são ~7,4 mil guias autorizadas com senha nos 3 usuários do convênio; ~1 OP12 de 8–10 s por guia no portal); nos botões de `Agendamentos`/`Pipeline`, agendamentos antigos cuja guia não foi reimportada mostram o aviso "PDF ainda não armazenado"; `Importacoes.jsx` mantém o rótulo "Impressão" para a OP12 manual; o WARN do worker sobre o modal aviso-pos-login foi tratado na entrada seguinte.

### Aplicado em Produção (`ourddwzetcbdjnbvamgj`) — 2026-12-18, autorização expressa do PO
- **Snapshot pré-escrita** (`backend/scripts/snapshots/pre_gate_20261218_102508_*`).
- **`0139_catalogo_op9_evoluir.sql` + `0140_agendamentos_pk_final.sql`** aplicadas via gate (`migrations_log` 123 → **125**).
- **D8 FINAL em produção**: PK de `agendamentos` = surrogate `id`; **`id_externo` backfill 24.163/24.163**; 3 FKs rebind na `uq_agendamentos_id_agendamento`; índice universal `(user_id, id_integrador, id_externo)` criado (não-parcial — ON CONFLICT da OP9/legado infere direto); OP9 catalogada nos 2 schemas (**espelho público sem id_convenio — D10 na prática**).
- **Pós-verificação 100% verde.** Pendente operacional: **reiniciar backend (ORM novo) + worker** para carregar a OP9; depois criar job real para o tenant 14.

## [2026-12-17] — Onda 2 Evoluir: OP9 sincronizar_agendamentos + D8 FINAL (PK = surrogate) — aplicado no LOCAL

- **D8 FINAL (`0140_agendamentos_pk_final.sql`)** (local, `migrations_log` 145): **PK de `agendamentos` agora é o surrogate `id`** (BIGINT da 0138); `id_agendamento` (INT) vira coluna legada com **UNIQUE constraint** (mantém o ON CONFLICT do upsert CLMF e o anti-duplicado do import em massa); **`id_externo` TEXT** = identidade universal no portal (espelho do schedule_id para CLMF — backfill 20.728/20.728; UUID para Evoluir); identidade única **(user_id, id_integrador, id_externo)** substitui o guard de expressão da 0138; 3 FKs (faturamento_lotes, lote_agendamento_itens, protocolo_itens) derrubadas e recriadas rebind na nova UNIQUE. Motivação: agendamentos do Evoluir têm **id UUID** — não cabem no INT.
- **OP9 (`0139_catalogo_op9_evoluir.sql`)**: catálogo `op9_sincronizar_agendamentos` → `sincronizar_agendamentos` (worker+public; **espelho público sem id_convenio** — primeiro uso prático do relax D10/0135). `EvoluirStrategy.sincronizar_agendamentos` destravada (janela via params do job).
- **Worker `100-evoluir/op/op9_sincronizar_agendamentos.py`**: listagem `obtem-agenda-calendario` → **detalhe `GET /api/agenda/{uuid}` em paralelo** (6 workers, orçamento 500s) → envelope `{"agendamentos": [...]}`; guard de janela invertida; 401 → retry com login.
- **Consumer `_sync_evoluir_op9`**: upsert `ON CONFLICT (user_id, id_integrador, id_externo)`; de-para por **chaves universais do portal** (`plano_saude_id`→convênio, `paciente_id`→carteirinha, `profissional_id`→corpo clínico); `numero_guia` → vinculação guia↔agendamento; mapa de status (falta→Falta, concluida/confirmed_at→Confirmado); **`id_agendamento` = surrogate INT** para compatibilidade do frontend; pendências tolerantes na fila.
- **Smoke local verde**: dedupe, upsert idempotente (UUID), pendentes tolerantes, `id_agendamento` preenchido com surrogate; regressão **QA-F1 7/7 PASS**; CLMF `id_externo` 0 nulos.
- Inclui blocos IPASGO OP12 (PDF de guias) em desenvolvimento paralelo no mesmo arquivo.
- **Produção intocada** — migrations 0139/0140 entram no gate junto com o deploy.

## [2026-12-16] — Gate F1→F3: 6 migrations do de-para aplicadas em Produção (autorização expressa do PO)

### Aplicado em Produção (`ourddwzetcbdjnbvamgj`) — D11 completo
- **Snapshot pré-escrita** (`backend/scripts/snapshots/pre_gate_20261216_162410_*`): schema completo `public`+`worker` (240 KB) + dados das tabelas de configuração (26 KB, credenciais excluídas) + manifesto de contagens (agendamentos 20.728, carteirinhas 2.400, base_guias 10.504, migrations_log 117, última = 0130).
- **Dry-run read-only** confirmou as 6 pendentes antes da escrita.
- **Aplicadas com `--apply` (1 transação por arquivo + `migrations_log`)**: `0131_integracao_mapeamentos.sql`, `0133_user_integradores_config.sql`, `0135_relax_integrador_convenio.sql`, `0136_procedimentos_user_id.sql`, `0137_catalogo_importar_evoluir.sql`, `0138_agendamentos_surrogate.sql`.
- **Incidente durante o gate (resolvido)**: 1ª tentativa da 0131 falhou limpa (rollback completo, exit 1) — a tabela já existia vazia em produção, criada antes por `create_all` do SQLAlchemy **sem** a constraint UNIQUE (ORM não a declarava). Correção: bloco de reparo idempotente `DO $$ ... ADD CONSTRAINT` na 0131 (testado no-op no local) + `UniqueConstraint` declarada no ORM `IntegracaoMapeamento`. Re-apply: **6/6 [OK]**.
- **Pós-verificação (read-only, 100% verde)**: `migrations_log` 117 → **123** (termina em 0138); seeds de paridade — 6 convênios KNOWN_IDS `exato/ativo` (tenant 1 × {3,6,8,9,21,31}) + 3 unidades CLMF; OP `op_catalogo_importar` catalogada nos schemas worker (101 e 100) e public; `uq_integracao_mapeamento` presente; `user_integradores.config` JSONB ok; `integradores.id_convenio` e `integrador_operacoes.id_convenio` **nullable** (D10); `procedimentos.user_id` ok; `agendamentos.id` (surrogate) + `id_integrador` com **backfill 20.728/20.728 = 101** e `ux_agendamentos_tenant_integrador_externo` presente (D8).
- **Código ainda NÃO deployado em produção** — próximo passo operacional: deploy do backend/worker (branches `feat/padronizacao-tiss`), depois ativar HMAC (`HUB_WEBHOOK_HMAC_SECRET` nos dois lados) e, após estabilidade, `HUB_PARAMS_SEM_CREDENCIAIS=1`.

## [2026-12-16] — Fase 3 (passo 3): credenciais-saem-do-params (D9/vault, passo compat) + gate acumulado F1→F3

- **Descoberta que viabiliza**: o scraper CLMF **já tem fallback de banco** (`101-aba_clmf/core/scraper.py::_load_credentials` lê `user_convenios` quando params não trazem credenciais — padrão que o Evoluir já usava) e os OPs confirmar/falta **não leem credenciais dos params** (usam a sessão do scraper). Credenciais nos params eram redundantes.
- **`clmf.py::_params_credenciais`** — gated por `HUB_PARAMS_SEM_CREDENCIAIS`: ON → `login/senha_criptografada/cod_prestador` **não viajam** no `job.params` das OPs 3/4/5 (worker carrega do banco); OFF (default) → comportamento atual preservado. Smoke local: flag ON sem `login` nos params; flag OFF idêntico ao atual.
- **Sequência de ativação (pós-deploy)**: 1) atualizar workers com o código atual; 2) setar `HUB_PARAMS_SEM_CREDENCIAIS=1` no `.env` do hub; 3) validar OPs 3/4/5 na semana (uma execução real por OP).
- **Gate acumulado**: `apply_migration_f1_mapeamento_prod.py` agora cobre **0131→0138** (6 migrations: F1 0131/0133, F2 0136/0137, F3 0135/0138) — dry-run local: 6/6 SKIP (todas já aplicadas no local). Produção: dry-run read-only disponível; `--apply` segue exigindo autorização expressa do PO.

## [2026-12-16] — Fase 3 (passo 2): HMAC no canal worker→hub (fim dos webhooks sem autenticação)

- **Backend (`services/webhook_security.py`)** — verificação HMAC-SHA256 do body bruto + timestamp com janela anti-replay (±300s, `HUB_WEBHOOK_MAX_SKEW_S`): headers `X-Hub-Signature-256` / `X-Hub-Timestamp`; dependency assíncrona aplicada em **9 rotas** (5 endpoints: `/api/jobs/webhook`, `/{id}/result`, `/{id}/result/partial`, `/webhook/goiania/op4` e o fallback global no `main.py`).
- **Modo compat (rollout gradual)**: sem `HUB_WEBHOOK_HMAC_SECRET` configurado no hub, a verificação fica **desligada** (aceita não-assinado) e avisa 1x. Quando o **MESMO** secret for setado nos dois lados, o enforcement é automático — sem novo deploy.
- **Local_worker (`Worker/hub_sign.py`)** — `sign_headers`/`post_signed` (serializa e assina o body bruto); `post_hub` do **hub_client** e a cópia do **dispatcher** agora enviam assinado quando o secret existe; os posters diretos (OP4 chunks, Bradesco MFA) já passam por `post_hub` — cobertura única.
- **Smoke local verde**: sem headers → 401; replay → 401; assinatura errada → 401; correta → OK; compat → OK; **interop worker→hub** (assinatura do `hub_sign` validada pelo `verificar_assinatura`) → OK. Regressão QA-F1 7/7 PASS.
- **Checklist de ativação (deploy)**: 1) deploy backend + worker com este código; 2) gerar secret (`python -c "import secrets; print(secrets.token_hex(32))"`) e setar `HUB_WEBHOOK_HMAC_SECRET` no `.env` do hub E no ambiente do worker; 3) `HUB_WEBHOOK_MAX_SKEW_S` opcional (default 300s); 4) monitorar 401 nos logs após ativar. **Credenciais-fora-de-params segue deferido** (vault do plano de implantação).

## [2026-12-16] — Fase 3 (passo 1): desacoplamento integrador↔convenio (D10) e identidade composta de agendamentos (D8) — aplicado no LOCAL

- **`0135_relax_integrador_convenio.sql`** (local, `migrations_log` 143): `public.integradores.id_convenio` e `public.integrador_operacoes.id_convenio` agora **nullable** — o vínculo convenio↔integrador é obrigatório só para `tipo_operacao='convenio'` (D10); placeholders 0073b/0084b intactos; `worker.jobs.id_convenio` segue NOT NULL nesta etapa. Papéis dos schemas definidos pelo PO registrados no plano (worker = cadastro dos integradores; public = relações tenant↔integrador e convenio↔integrador).
- **`0138_agendamentos_surrogate.sql`** (local): fim do terreno da PK global — `agendamentos.id` (surrogate BIGSERIAL do HUB) + `agendamentos.id_integrador` (backfill **20.728/20.728** linhas = 101/CLMF; Evoluir setará o próprio na onda 2) + **unique composto guard** `(COALESCE(user_id,0), id_integrador, id_agendamento)` (colisão passa a falhar explícita em vez de sobrescrever silenciosamente). ORM + op1 gravam `id_integrador=101`. Troca final da PK (consumers no surrogate) fica para o passo final de D8.
- **Regressão**: QA-F1 **7/7 PASS** (QA-02 já exercita o INSERT do op1 com a coluna nova). **Produção intocada** — gate acumulado: 0131/0133/0136/0137/0135/0138.

## [2026-12-16] — Fase 2 (Evoluir onda 2): de-para do catálogo Evoluir + fim do hardcode user_id=14 — aplicado no LOCAL

### Backend
- **DEV-13 (D9)** — fim do hardcode de tenant na importação de corpo clínico Evoluir (`guias_sync_service.py` op5): `user_id=14` → `job.user_id` e os 4 lookups de `CorpoClinico` escopados por tenant (antes podiam cruzar clínicas); `UF="GO"` → `NULL` (tenant preenche). Comportamento idêntico enquanto só o tenant 14 usa Evoluir; correto quando o 2º entrar.
- **DEV-12 (D4)** — **`0136_procedimentos_user_id.sql`** (local, `migrations_log` 140): `procedimentos.user_id` com NULL = catálogo legado compartilhado / NOT NULL = catálogo do tenant (sem backfill duplicante); ORM + `mapeamento_service` prioriza catálogo do tenant com fallback ao legado.
- **DEV-10 (D5)** — **`0137_catalogo_importar_evoluir.sql`** (local, `migrations_log` 141): OP `op_catalogo_importar`/`importar_catalogo` catalogada para o 100 (worker + espelho public); `EvoluirStrategy.importar_catalogo` (job p/ tenant); consumer `_sync_evoluir_catalogo` → `mapeamento_service.importar_itens_catalogo(db, user, 100, ...)`; rota admin `POST /api/mapeamentos/importar-catalogo/100` liberada via capabilities.
- **Smoke local verde**: capabilities 100 ✓; strategy cria job ✓; consumer importa catálogo (área auto-bind por nome único; profissional/paciente → pendentes na fila) ✓; regressão **QA-F1 7/7 PASS**.

### Local_worker
- **`100-evoluir/op/op_catalogo_importar.py`** — catálogo derivado dos endpoints existentes do portal: áreas (`/painel/cadastros/especialidades`), profissionais (lista + `/api/usuario/{id}?perfil=profissionais`: CPF/registro/especialidades) e pacientes (paginado, "Plano:" vai no payload p/ binding futuro de convenio). Contrato igual ao CLMF: `{"catalogo": [...]}`.

### Bloqueio honesto — DEV-11 (agenda Evoluir)
- **`sincronizar_agendamentos`/confirmar/falta do Evoluir continuam 403**: o portal **não expõe nenhum endpoint de agenda** (varredura no scraper, docs e repo origem `clmf_hub_basic`). Backlog E1–E4 (`plano_integradores_agendamento` §12.2) exige sondagem ao vivo do `sistemaevoluir.com.br` (candidato: affordance de grade/disponibilidade por profissional + rotas `/api/*` do SPA). Nenhum endpoint foi inventado.

### Produção
- **Intocada.** Migrations 0131/0133 (gate F1) e agora 0136/0137 aguardam a mesma autorização expressa do PO — runner do gate a ser estendido para a lista da Fase 2 quando autorizado.

## [2026-12-15] — Centralização de docs no repo backend + snapshot `feat/padronizacao-tiss` dos 4 repos + Plano estratégico de mapeamento v1.1

### Implementado — Fase 1 do plano de mapeamento (DEV-01..09, apenas LOCAL — produção intocada)
- **Migrations aplicadas no LOCAL** (D11: `ENV_FILE=.env_local`, guard localhost; `migrations_log` 139):
  - **`0131_integracao_mapeamentos.sql`** — tabela genérica de de-para (tenant×integrador×entidade, `id_externo` TEXT → `id_canonico`, fila pendente/conflito, snapshot `payload_externo`), índices parciais + `pg_trgm`; **seeds de paridade**: KNOWN_IDS {3,6,8,9,21,31} → bindings `exato/ativo` para o tenant CLMF (via unidades {1,3,5}) + unidades CLMF; OP `op_catalogo_importar`/`importar_catalogo` catalogada (worker + espelho public).
  - **`0133_user_integradores_config.sql`** — `user_integradores.config JSONB` (D6: `auto_criar_jobs`, `cron_habilitado`, `unidades_permitidas`...).
- **Backend**: `services/normalizacao.py` (normalização única); `services/mapeamento_service.py` (resolver com auto-match determinístico §5.3, vincular/criar-e-vincular/ignorar, fila, sugestões trigram, `reconciliar`, `importar_itens_catalogo`, config por tenant); `routes/mapeamentos.py` (10 endpoints admin) + registro no `main.py`; `models.py` (`IntegracaoMapeamento`, `UserIntegrador.config`); strategy layer (`importar_catalogo` canônico + CLMF); **`_sync_aba_clmf_op1` agora resolve convenio/unidade EXCLUSIVAMENTE pelo de-para** (KNOWN_IDS via seeds = paridade; desconhecido → pendente + placeholder, **auto-create silencioso removido**); filtro de unidades `{1,3,5}` → `config.unidades_permitidas`; consumo do catálogo (`_sync_aba_clmf_catalogo`); cron respeita config por tenant.
- **Frontend**: página `GestaoMapeamentos.jsx` (fila de revisão com sugestões, ações em lote, reconciliar), rota `/gestao-mapeamentos` (`AdminRoute`) e menu Administração.
- **Local_worker**: `101-aba_clmf/op/op_catalogo_importar.py` — catálogo derivado do payload de atendimentos (±90d) + `/pagamentos/home` (o portal não expõe AJAX de listagem — **QA validar contra o portal real**).
- **Validação local**: smoke test do serviço verde (paridade KNOWN_IDS, pendente sem criar, trigram, binding manual soberano, catalog import, reconciliar); `pytest` coleta 339 testes, suites rápidos 13 passed / 11 skipped (Redis).
- **QA-01..08 executados (2026-12-15/16, LOCAL) — 7/7 PASS** (`scripts/qa_f1_mapeamento.py`, guard localhost): QA-01 paridade KNOWN_IDS; QA-02 desconhecido→pendente+placeholder SEM auto-create; QA-03 nome ambíguo→conflito; QA-04 binding manual soberano + snapshot atualiza (ajuste no `mapeamento_service`: `nome_externo` reflete a última visão do portal); QA-05 `cron_habilitado=false` pula grupo do tenant; QA-06 `unidades_permitidas` sem hardcode; QA-08 isolamento multi-tenant (auto-bind por nome válido p/ convenio — D3). **QA-07**: gate `scripts/apply_migration_f1_mapeamento_prod.py` criado (padrão E9, dry-run read-only default) e validado — dry-run local: 0131/0133 SKIP (já aplicadas); dry-run produção read-only: ambas PENDENTES, **nada gravado**.
- **Produção NÃO alterada** — `--apply` do gate F1 exige autorização expressa do PO (D11 etapa 7).

### Documentação
- **Docs agora são versionados no repo `backend`**: `CHANGELOG.md`, `DEPLOY.md`, `fluxos.md` e `docs/` (planos, runbooks, `padronizacao_TISS/`) movidos do root do workspace para o repo — antes não estavam em nenhum versionamento. Nota de convenção de caminhos adicionada ao topo dos 3 docs raiz.
- **Higiene de segredos nos docs**: literais de secrets citados na auditoria de `docs/plano_de_implantacao_arquitetura.md` (senha postgres, GEMINI/FERNET/JWT/BPO/API_TOKEN) e senha default do banco local (`docs/padronizacao_TISS/ambiente_local.md`) substituídos por `<REDACTED>`/placeholders.
- **`docs/plano_estrategia_mapeamento_integracoes.md` v1.1** (`Revisão 2`): semântica oficial dos schemas worker/public e "integrador tipo agendamento ≠ convenio" (§2.6, D10); **D11 — política de migrations local-first** (`ENV_FILE=.env_local`, Docker 127.0.0.1:5433, guard localhost de `apply_all_migrations.py`) com produção **somente após autorização expressa do PO** (runner padrão `apply_migration_e9_tiss_prod.py`, dry-run default / `--apply`); escala corrigida (6–10 integradores tipo agendamento + o próprio; tipo convenio ilimitado); tasks DEV-01..09 (Fase 1) e QA-01..08 no padrão do projeto, com DAG, DoD e escopo backend/frontend/Local_worker.

### Snapshot das branches `feat/padronizacao-tiss` (4 repos, commit + push)
- **backend**: pipeline TISS (rotas `tiss.py`/`execucoes.py`, `xml_tiss_service`, validações pré-faturamento, solicitações externas), migrations `0124`–`0130` + snapshots âncora (`0043`/`0073b`/`0077b`/`0084b`/`0100b`), ajustes de guias/carteirinhas/convenios/recurso_glosa e testes E7/E8.
- **frontend**: UI Autorizações/Execuções TISS (`AutorizacaoItens.jsx`, `Execucoes.jsx`, `TissChecklistPanel.jsx`, `AutorizacaoDetalheModal.jsx`, serviço `tiss.js`), ajustes BaseGuias/Sidebar/Carteirinhas/Lotes/RecursoGlosa.
- **Local_worker**: captcha solver IPASGO, melhorias op17/anexos/op0, settings bradesco/amil/caesan, `run_gui_local.bat`; **higiene: `.env` e `BaseGuias_backend.env` deixaram de ser trackeados** (já estavam no histórico — rotação recomendada).
- **backend_worker**: `ENV_FILE` no `database.py`, gitignore (`.env_local`, `graphify-out/`), `run_backend_worker_local.bat`; **higiene: `clmf_hub_unimed-backend.env` deixou de ser trackeado no frontend**.

## [2026-12-14] — Gate E9: Migrations TISS, Saneamento Cronológico, Backfill IPASGO e `VALIDATE CONSTRAINT` aplicados em Produção

### Aplicado em Produção (`ourddwzetcbdjnbvamgj`)
- **Snapshot pré-E9** gerado antes da escrita (`schema` + `data` do schema `public`, incluindo `migrations_log`).
- **Correção de sequence**: `public.users_id_seq` alinhada de `21` para `99` (`GREATEST(MAX(users.id), 1)`).
- **Migrations registradas e aplicadas (`backend/scripts/apply_migration_e9_tiss_prod.py`)**:
  - `0043_base_guias_status_guia.sql` e `0124_reconcilia_drift_producao.sql` (no-op estruturais comprovados, fechando a linhagem em `public.migrations_log`);
  - `0125_tiss_origem_config_convenio.sql`, `0125b_reconcilia_create_all_tiss.sql`, `0126_tiss_dominios_tabela38_cbo.sql`, `0127_tiss_carteirinha_cronologia.sql`, `0128_tiss_headers_pipeline.sql`, `0129_normaliza_fk_procedimentos.sql` e `0130_indices_orm_tiss.sql` (`public.migrations_log` em produção: `108` → `117` registros).
- **Domínios, Saneamento e Backfill TISS (`backend/scripts/backfill_cadeia_externa.py --fase todas --apply --confirm-prod-e9`)**:
  - `convenios.registro_ans = '424188'` preenchido para o IPASGO (`id_convenio=6`); `tabela38_glosas` (`9` códigos ANS) e `cbo_ocupacoes` (`10` ocupações) populados;
  - Saneamento cronológico aplicado em `3.260` linhas de `base_guias` e `1.814` linhas de `solicitacoes` (`data_solicitacao := LEAST(data_solicitacao, data_autorizacao)`);
  - Cadeia TISS construída para `100%` das `7.504` guias IPASGO (`7.412` `solicitacao_pedidos`, `7.412` `autorizacoes`, `7.412` `guias`, `5.992` `solicitacoes` externas criadas, `0` guias sem `autorizacao_id`/`guia_documento_id`);
  - **`4/4` constraints `0127` validadas (`VALIDATE CONSTRAINT`, `convalidated = true`)**.
- **Pós-validação de catálogo (`diff_schema_local_prod.py`)**: conjuntos `E5_*` esvaziados e diff semântico local × produção aprovado com **`exit 0`** (identidade total de schema).

## [2026-12-14] — Padronização UI/UX do Pipeline TISS: Solicitações, Autorizações, Autorização Itens e Execuções

### Adicionado e Padronizado
- **Menu `Autorizações` (`Sidebar.jsx`, `BaseGuias.jsx`, `AutorizacaoDetalheModal.jsx`, `AutorizacaoItens.jsx`)**:
  - **`Solicitações`** (`/guias?aba=solicitacoes`, `agrupar=true`): listagem consolidada exibindo **1 linha por Solicitação** (sem misturar itens individuais na linha mestre), com ícone `Eye` (*"Visualizar itens da solicitação"*) e badge clicável `N item(ns)` que abrem `AutorizacaoDetalheModal` exibindo os itens solicitados (código, procedimento, quantidades e status);
  - **`Autorizações`** (`/guias?aba=autorizadas`, `agrupar=true`, renomeada de *"Guias"*): listagem consolidada das **Guias/Senhas autorizadas**, com ícone `Eye` (*"Visualizar itens da guia"*) exibindo `AutorizacaoDetalheModal` (procedimento, quantidades solicitada/autorizada/executada/saldo, validade, status e aba de sessões executadas vinculadas) e atalho direto para `Autorização Itens` e `Execuções`;
  - **`Autorização Itens`** (`/autorizacoes/itens`, `AutorizacaoItens.jsx`, nova página): listagem dedicada de todos os itens individuais das senhas/guias autorizadas (`agrupar=false`), com KPIs, filtros (convênio, paciente, nº guia, senha, código/procedimento, origem TISS, status e período de autorização), exportação `.xlsx` e atalhos para visualizar a guia completa ou abrir as execuções vinculadas.
- **Menu `Faturamento` (`Execucoes.jsx`, `routes/execucoes.py`, `App.jsx`, `Sidebar.jsx`)**:
  - **`Execuções`** (`/faturamento/execucoes`, nova página + `GET /api/execucoes/` e `GET /api/execucoes/export`): listagem paginada e exportação Excel de itens/sessões executadas (`Confirmado`, `Faturado`, `Faturamento Solicitado`), com 5 cards de KPI clicáveis (`Total Executadas` + valor R$, `Com Guia / Senha`, `Aguardando Lote`, `Apresentadas em Lote`, `Sem Guia Vinculada`), visualização direta dos itens da guia autorizada (`Eye`) e link para o lote de faturamento (`Lote #N`).
- **Backend (`routes/guias.py`, `run_backend_local.bat`)**:
  - `GET /api/guias/` com parâmetro `agrupar: bool = False` (retrocompatível para consumidores por item; `agrupar=true` consolida Solicitações e Autorizações) e cálculo de sessões realizadas por `(numero_guia, codigo_terapia)` em guias multi-item;
  - `GET /api/guias/detalhe` (`tipo='solicitacao'|'autorizacao'`) retornando cabeçalho consolidado, itens e sessões executadas vinculadas;
  - `backend/run_backend_local.bat` para iniciar o hub local (`:8000`) com `ENV_FILE=.env_local` e `--reload`.

## [2026-12-13] — Worker IPASGO: resiliência a falhas de rede (`net::ERR_CONNECTION_RESET`, job #31730)

### Corrigido
- **`Local_worker/Worker/6-ipasgo/core/scraper.py`**: erros de rede do Chrome (`net::ERR_*`) disparados em `driver.get()` (login/bootstrap, antes de qualquer upload) agora têm até **2 re-tentativas em processo** com backoff (10s/20s), **reciclagem completa da instância do Chrome** no pool (`sel_manager.close_driver`, descartando sockets TCP/TLS corrompidos que falhavam em ~90ms na mesma instância) e re-login forçado — sem consumir as 3 tentativas do dispatcher e sem o fail-fast imediato das OPs de anexo (OP19/OP21). Contagem de tentativas capturada em `max_attempts` (OP19/OP21 sobrescrevem `self.max_retries=1`).
- **`Local_worker/run_gui_local.bat`** (novo): atalho para iniciar `gui.py` com `ENV_FILE=.env_local` conectado ao banco Docker local (`127.0.0.1:5433`) e ao hub local (`:8000`), evitando subir o worker apontando para produção (`:6543`) durante testes locais.
- **`op/_anexos_common.py`**: novo `is_falha_rede()`; erros de rede classificados como **soft** (sessão invalidada, rótulo `falha de rede/conexão com o portal IPASGO`), nunca como bloqueio hard.
- **`op/op17_importar_conferencia.py`**: `bootstrap_conferencia_context` não prefixa mais erros de rede com `"Bloqueio ou timeout"` — o prefixo fazia `is_bloqueio_hard()` abortar em cascata toda a fila de anexos do protocolo por um reset TCP transiente.

## [2026-12-13] — Padronização TISS: E7 (frontend completo + contratos REST) e E8 (QA formal 31/31 + regressão pytest 336 passed) executadas

### E7 — Frontend TISS e contratos complementares de backend
- **`BaseGuias.jsx` + `routes/guias.py`**: badge `OrigemBadge` (`Portal`, `Plataforma`, `Importação`) e filtro `Origem TISS` **nas duas abas** (`Solicitações` e `Guias` — cobrindo 100% das `7.504` guias IPASGO: `6.862` externas + `642` plataforma); filtros por `Nº Guia Operadora` e `Nº Guia Prestador` em ambas as abas; identificadores distintos visíveis (Operadora, Prestador quando distinto, Principal e tooltip com Senha); badge `Parcial` e cores semânticas por status do item; estados explícitos de `loading`, `vazio` e `erro` com botão de retry.
- **`TissChecklistPanel.jsx` (novo) + `LoteItens.jsx` + `GestaoLotes.jsx`**: painel reutilizável de Checklist Pré-Lote TISS (`V1`–`V9`), diagnóstico de anexos (`pendencias_anexo` com botão `Filtrar sem anexo`), override opcional de CNES e geração de XML TISS integrado diretamente em `LoteItens.jsx` (tela real de itens do lote), além de badge de versão TISS vigente e atalho `TISS / XML` na tabela de `GestaoLotes.jsx`.
- **`GestaoConvenios.jsx` + `routes/convenios.py`**: nova aba **`Padrão TISS / ANS`** para gestão de `Registro ANS` por convênio (`D1`), configuração de vigências (`versao_tiss` `3.05.00`/`4.03.00`, `versao_tuss`, `politica_guia`, `vigencia_inicio` e `opcoes.centro_custo` exigido na `4.03.00`) e exibição do histórico completo de vigências sem sobrescrever registros anteriores.
- **Captura de campos TISS obrigatórios na UI (`D2`, `D5`, `P-07`)**:
  - `Credenciais.jsx` + `/convenios/credentials`: seção de identificação TISS do prestador executante (`cnes`, `cbo_exec` com sugestões de `GET /api/tiss/cbo`, `conselho_exec`, `numero_conselho_exec`, `uf_exec`, `nome_profissional_exec`) e coluna `CNES / Executante TISS`;
  - `Carteirinhas.jsx` + `EditCarteirinhaModal.jsx` + `/carteirinhas`: campos opcionais `CNS` (validação 15 dígitos) e `Validade da Carteirinha`;
  - `RecursoGlosa.jsx` + `/recurso-glosa` + `GET /api/tiss/tabela38`: vínculo opcional de justificativas ao código ANS **Tabela 38** (`justificativas_glosa.codigo_tabela38`) e exibição de badge `Tab.38 #código` nos itens glosados.
- **Build do Frontend**: `vite build` concluído sem erros (`1.938` módulos transformados).

### E8 — QA formal, saneamento e correção de portabilidade do XML
- **Fix de portabilidade em `services/xml_tiss_service.py`**: removida a obrigatoriedade do caminho Windows hardcoded `C:\dev\Facil.Saude.FacTiss\...` (que causaria HTTP 500 em deploy Linux/Render); agora resolve `TISS_XSD_3_05_00` → `backend/resources/xsd/V3_05_00/tissV3_05_00.xsd` → espelho local FacTiss, com fallback seguro de validação de XML bem-formado (`lxml.etree.parse`) + hash MD5 quando o XSD externo não está instalado no servidor.
- **Alinhamento `solicitacao_pedidos.origem`**: `solicitacao_externa_service.py` preserva `pedido.origem='PLATAFORMA'` quando a solicitação tem `job_id` da plataforma (`QA_IPASGO_EXT_03`).
- **Suíte formal `backend/scripts/qa_e8_tiss.py`**: **`31/31 PASS`** (`QA_001`–`QA_020`, `QA_IPASGO_EXT_01`–`04`, `QA_F0_CRON_01` com `4/4` CHECKs `0127` `VALIDATE`d, `QA_F0_XML_01/02`, `QA_F0_ORFAOS_01`, `QA_F0_EXEC_01`, `QA_F0_ANEXO_01`, `QA_E7_CONTRATOS`). Relatório e runbook da E9 em `docs/padronizacao_TISS/relatorio_QA_E8_TISS.md`.
- **Suíte `pytest tests`**: **`336 passed, 1 skipped, 0 failed`** (`tests/test_tiss_e7_e8.py` adicionado). Produção 100% intocada (`N9`).

## [2026-12-13] — Padronização TISS: E6 executada (backend/OPs — cadeia de guias externas completa, XML por versão, rotas /api/tiss) — baixa dada

### Cadeia TISS idempotente para guias externas (o gap P0 do F0: 5.992/7.504 guias IPASGO)
- **`services/solicitacao_externa_service.py`** — `garantir_cadeia_tiss()`: get-or-create por chave de negócio (documento senha×convênio, pedido guia×convênio, autorização 1:0..1 por pedido, `solicitacoes.origem=EXTERNA_PORTAL` apenas quando não há solicitação da plataforma); savepoint por guia — falha em uma guia **nunca derruba o job**. Integrado em `bulk_upsert_guias_from_json` (guias autorizadas sem `autorizacao_id`).
- **Backfill** `scripts/backfill_cadeia_externa.py` (fases `dados`/`saneamento`/`cadeia`; em prod = E9): registro ANS IPASGO **424188** + 10 CBOs; saneamento de 3.260 base_guias + 1.813 solicitacoes; cadeia **7.504/7.504 OK, 0 falhas** — externas sem cadeia 5.992→0; `VALIDATE CONSTRAINT` dos 4 CHECKs 0127 executado no local.
- **Hipótese D3 fechada com evidência**: o sync do portal gravava o dia da CAPTURA como `data_solicitacao` (28/42 itens do job 31718 com sol > aut).

### Correção de regressão capturada pelo QA (achado central da E6)
- Com o CHECK 0127 ativo, o **consumo real de job ficou em quarentena** (`chk_base_guias_cronologia`, worker.log 2026-12-13 13:50:57) — o payload do portal traz datas invertidas por construção. **Fix:** `datas_saneadas_val` (sol := min(sol, aut)) aplicada no **record** do sync → protege INSERT e UPDATE de `base_guias`/`solicitacoes` para todos os convênios. Pós-fix o mesmo job reprocessa idempotente: 22 updates, 0 violações, 0 duplicações.

### Validações pré-lote + XML + rotas
- **`services/validacoes_pre_faturamento.py`** — checklist V1–V9 (versão vigente, registro ANS, CNES, profissionais/área, cronologia, senha, beneficiário, TUSS numérico, centro de custo 4.03.00). Read-only.
- **`services/xml_tiss_service.py`** — adapter por `config_tiss_convenio`: 3.05.00 reaproveita o gerador provado (`scripts/gerar_xml_tiss_lote.py` via importlib — fonte única) + XSD local; 4.03.00 = erro explicativo até convênio exigir (registrar XSD oficial antes). Registro ANS sai do banco (fallback 424188).
- **`routes/tiss.py`** (registrado no `main.py`): `GET /api/tiss/config` (vigências por convênio do usuário), `PUT /api/tiss/config` (admin; upsert de vigência, histórico nunca sobrescrito), `GET /api/tiss/lote/{n}/validar`, `POST /api/tiss/lote/{n}/xml` (`?forcar` = diagnóstico).
- Conciliação de protocolo verificada com lote real (94651): `conciliar_itens_protocolo` preenche `agendamento_id`; cobertura conv 6 = 13,1% (retroativos = decisão E7/E8).

### QA local (dados reais; reproduzível em `scripts/qa_e6_tiss.py`, fases `analise`/`sync`/`nova-guia`/`rotas`)
- Job real 31718 reprocessado pelo caminho de produção: idempotente (QA_IPASGO_EXT_02), guia com âncoras zeradas religa aos **mesmos ids** (EXT_01/03); XML lote 94651: **7 partes, 649 guias, XSD 7/7 OK**; checklist V1–V8 OK (única reprovação: V3 CNES — input do PO, D2); cadeia conv 6: **0 órfãos** nas duas âncoras; **pytest 332 passed, 1 skipped** (fixture job 19152 existe só em prod → skip explícito; testes de histórico/atualizados para o pipeline `origem=EXTERNA_PORTAL`).
- Worker/OPs: nenhum ajuste necessário (payload OP11 inalterado — QA_017 por construção).

### Próximo gate
**E7** (frontend: badge origem, identificadores de guia, pendências pré-lote, admin config TISS) · detalhes no `status_execucao_plano.md` §3.

## [2026-12-13] — Padronização TISS: stack local completa + documento de continuidade (handoff)

### Entregas desta sessão
- **Stack 100% local verificada** (conexões TCP reais): frontend :5173 (proxy Vite→hub) · backend :8000 · backend_worker :8001 · Local_worker (GUI + dispatcher + 7 workers :9000–9006, herdam `ENV_FILE`) — todos apontando **127.0.0.1:5433** (banco Docker com dados reais) e Redis local; **zero conexões a produção** (`:6543` vazio). Descoberta operacional: a GUI do Local_worker supervisiona as portas 9000–9006 (encerra `server.py` avulso e recria os próprios filhos) — documentado em `ambiente_local.md` §3.
- **`docs/padronizacao_TISS/status_execucao_plano.md`** — documento de handoff para continuidade: entregues (E0–E5 + stack) × pendentes (E6–E9 detalhados) × decisões abertas (inputs do PO: registro ANS, CNES/CBO) × estado git (4 branches, nada commitado) × comandos de referência × guardrails N1–N10.

### Pendências principais (detalhe no status_execucao_plano.md)
- **E6** (próximo gate): `solicitacao_externa_service` (cadeia idempotente para 5.992 guias externas), backfill, validações pré-lote por versão, adapter XML 4.03.00, `protocolo_itens.agendamento_id`, seed CBO, rotas admin config TISS.
- **E7** frontend · **E8** testes + saneamento das 3.260 cronologias + `VALIDATE` dos CHECKs · **E9** release produção (gate próprio).

## [2026-12-13] — Padronização TISS: E5 executada (migrations 0125–0129; desenho final confirmado pelo F0)

### Contexto
- **Gate E5** do plano TISS: migrations aditivas confirmadas pelos números do diagnóstico F0 (P0–P2). Modelo **item-first permanece** como fonte operacional (99,5% com 1 procedimento); o pipeline canônico (§0.2 do plano) entra como **enriquecimento opcional** via headers com FKs nullable.

### Migrations (todas idempotentes; validadas no local com dados reais; re-execução = 135 puladas)
- **0125** — `solicitacoes.origem` (PLATAFORMA/EXTERNA_PORTAL/IMPORTACAO + CHECK + default) com backfill no migration: **EXTERNA_PORTAL 5.179 · PLATAFORMA 2.189**; `config_tiss_convenio` (versão TISS/TUSS, política de guia INDIVIDUAL/PACIENTE_DIA/SENHA_DIA/PROFISSIONAL_DIA, vigência, opcoes JSONB) + seed IPASGO `3.05.00`/SENHA_DIA (o que o portal valida hoje).
- **0126** — Domínios: `tabela38_glosas` (9 códigos com causa/ação, seeds fiéis da skill TISS) + `justificativas_glosa.codigo_tabela38` (FK) + `cbo_ocupacoes` (estrutura; carga via script E6).
- **0127** — `carteirinhas.cns` + `validade_carteirinha` (nullable, captura gradual); 4 CHECKs de cronologia (Solicitação ≤ Autorização ≤ Validade) em `base_guias`/`solicitacoes` **NOT VALID** — linhas novas protegidas sem tocar as 3.260 históricas; saneamento + `VALIDATE` na E8/E9.
- **0128** — Headers do pipeline: `solicitacao_pedidos`, `autorizacoes` (status inclui NEGADA; 1:0..1 por pedido), `guias` (documento TISS; senha única por convênio) + 5 FKs nullable nas linhas (`solicitacoes.pedido_id/autorizacao_id`, `base_guias.autorizacao_id/guia_documento_id`, `faturamento_lotes.guia_documento_id`) + **view `execucoes_por_guia`** (execução derivada: agendamentos válidos × apresentações; `sessoes_realizadas` congelado por decisão E5). View reproduz o F0: 3.724 guias IPASGO com execução.
- **0129** — FKs de `procedimentos` normalizadas à forma de produção (plain) — fecha a decisão pendente P-10 e remove o item da whitelist do diff.

### Decisões de desenho fechadas (plano §5/E5)
Item-first permanece; população dos headers = serviço idempotente E6 (novas guias) + backfill dedicado (E6.2); versão TISS por vigência (nunca sobrescreve; 4.03.00 como vigência nova quando um convênio exigir); `agendamento_itens` fora da E5 (constraints §0.3 respeitadas).

### Correção colateral
- `import_prod_dump.py`: TRUNCATE não apaga mais a `migrations_log` local (o dump a exclui por design e o log era zerado; reconstruído e preservado em futuras re-importações).

### Validação
- `diff_schema_local_prod.py`: **exit 0** — schemas idênticos exceto whitelist (4 itens) + **65 novidades E5 listadas como "pendentes de aplicação na produção (E9)"** (conjuntos `E5_*` no script; esvaziar após a E9).
- **Próximo gate: E6** (backend: `solicitacao_externa_service`, backfill 5.992, validações pré-lote, adapter XML 4.03.00, `protocolo_itens.agendamento_id`).

## [2026-12-13] — Padronização TISS: diagnóstico F0/E4 entregado (Discovery sobre dados reais locais)

### Contexto
- **Gate E4/F0** do plano TISS (rev. 5): Discovery sobre o banco local com dados reais de produção (import E3). Entrega: `docs/padronizacao_TISS/diagnostico_F0_TISS.md` no formato §18 do prompt mestre — 16 seções, fato × hipótese, achados classificados e priorizados.

### Achados principais (todos quantificados; profiling reproduzível em `backend/scripts/local_db/profiling_f0_tiss.py`)
- **Guias externas IPASGO: 5.992 de 7.504 (79,9%)** sem cadeia solicitação→autorização→itens — o gap central (P0).
- **Versão TISS sem parametrização**: IPASGO valida XML **tissV3_05_00** hoje; a versão vigente obrigatória da ANS é **4.03.00** desde 01/07/2026 (P0).
- **Campos obrigatórios do XML ausentes**: `registro_ans` vazio em 100% dos convênios em uso; CNES/CBO/conselho do executante em 2/30 `user_convenios`; `carteirinhas` sem CNS/validade (P1).
- **3.260 guias IPASGO (43%) com cronologia inválida** (autorização < solicitação) — risco de glosa administrativa (P1).
- **Execução sem fonte única de verdade**: `sessoes_realizadas` zerada em 100% das 10.465 guias (execução real = agendamentos vinculados); 934 saldos divergentes; `protocolo_itens.agendamento_id` 0/627 (P2).
- **Multi-procedimento é raro** (33 senhas/40 guias/106 sessões compostas, ~0,5%) → **item-first permanece como fonte operacional; headers do pipeline §0.2 entram como enriquecimento opcional**.
- **DB-001 (FKs sem índice) RESOLVIDO** (0 hoje) — alerta do prompt mestre desatualizado; DB-009 confirmado (72 órfãos de `numero_guia`); glosa sem código Tabela 38 (P2); `users_id_seq` atrasada em prod (P1, corrigir na E9).

### Recomendação E5 (resumo)
1. Cadeia idempotente p/ guias externas (`solicitacoes.origem` + `solicitacao_externa_service`) + backfill das 5.992;
2. `config_tiss_convenio` (versão/vigência/política de guia por convênio; adapters 3.05.00 e 4.03.00);
3. Campos TISS aditivos (CNS/validade/Tabela 38/domínios) + backfills de dados (registro ANS, CNES/CBO);
4. Saneamento de cronologia + CHECKs `NOT VALID`→`VALIDATE`; view derivada de execução; headers opcionais (0125–0128 mapeadas no §13).

### Ops
- Documento: `docs/padronizacao_TISS/diagnostico_F0_TISS.md` · Plano atualizado (§5, registro E4/F0). **Próximo gate: aprovação da E5** (desenho final + migrations 0125+).

## [2026-12-13] — Padronização TISS: bloco E0→E3 executado (ambiente local Docker completo com dados reais de produção)

### Contexto
- **Objetivo** (plano `docs/padronizacao_TISS/plano_implantacao_TISS.md` rev. 5, aprovado pelo PO): banco local Docker espelhando a produção para o diagnóstico F0/E4 da padronização TISS, com produção **somente leitura** em toda a execução.
- **Decisões do PO aplicadas**: escopo E0→E3; `USE_SUPABASE_STORAGE=false` no `.env_local`; jobs pendentes herdados bloqueados no local; senhas importadas mantendo criptografia.

### Entregas
- **E0 — ambiente**: suporte a `ENV_FILE` (default `.env`) em `backend/database.py`, `backend_worker/database.py`, `Local_worker/Worker/database.py`, `Local_worker/gui.py` e nos 4 `settings.py` de convênios do Local_worker; `sslmode=prefer` para hosts locais (Docker não tem SSL; prod segue `require`). `.env_local` gerado por script (`backend/scripts/local_db/gerar_env_local.py`) nos 3 repos (banco `localhost:5433`, `REDIS_URL=` vazia → Redis local, `BACKEND_API_URL` local no Local_worker); `.gitignore` atualizados; branch `feat/padronizacao-tiss` nos 4 repos.
- **E1 — banco**: `docker-compose.db-local.yml` + `Dockerfile.db-local` (PostgreSQL 17.12 + pg_cron PGDG) em `127.0.0.1:5433`; stubs `00_supabase_stubs.sql` (roles anon/authenticated/service_role, schemas auth/storage, pgcrypto/uuid-ossp).
- **E2 — cadeia de migrations 0001→0123 completa** (runner `apply_all_migrations.py`, 130 registradas). **6 lacunas de cadeia fechadas por reconstrução evidenciada**: `0043` (base_guias.status_guia + public.logs legada + base_guias.data_solicitacao), `0073b` (worker.convenios 101 ABA CLMF), `0077b` (users 14/15), `0084b` (convenios 100 Evoluir), `0100b` (relatorios_clinicos) e `0124_reconcilia_drift_producao.sql` (todo o drift do diff: colunas, ~30 índices `ix_*`/`uq_*`, trigger `trg_agendamento_acorda_guia`, 3 funções com corpo byte-exato do catálogo de prod, defaults/nullability/tipos). BOM UTF-8 removido da `0101` (rejeitada pelo parser).
- **E3 — import real** (`import_prod_dump.py`): dump `--data-only` read-only (public+worker, sem `migrations_log`), carga com `session_replication_role=replica`, jobs herdados não-terminais → `cancelled` + status original em `params` (auditoria), `mfa_code` zerado, `cron_configs` desativada; senha de acesso via arquivo base64 no container (nunca em argv/logs).

### Validação (aceites do plano)
- `diff_schema_local_prod.py`: **schemas public+worker idênticos aos de produção**, exceto 4 divergências aceitas e documentadas (N2 proíbe DROP COLUMN; ver `baseline_schema_local.md`).
- `validate_noop_prod_copy.py`: **0043 e 0124 são no-op comprovado** sobre cópia real do schema de produção (pg_dump antes/depois byte-idêntico).
- Import: **66 tabelas × 0 divergências de contagem; 0 FKs violadas; 0 jobs executáveis**; decifragem Fernet por amostra OK sem exibir valor; volumes de referência batem (faturamento_lotes 101.532 · worker.logs 88.614 · agendamentos 20.728 · base_guias 10.465 · solicitacoes 7.368).
- **QA_ENV_01**: produção conferida antes/depois — `migrations_log` (108 registros) e jobs por status idênticos.

### Achados para o F0/E4 (registrados no plano §5)
1. `public.users_id_seq` **atrasada em produção** (last_value=21 < max(id)=99): INSERT sem id colidiria — ajustada apenas no local.
2. 16 migrations em disco nunca registradas na `migrations_log` de prod (0028, 0085–0095, 0101, 0107, 0108, 0112) — aplicadas fora do padrão.
3. Arquivos editados pós-apply divergem do comportamento real de prod (3 funções de trigger, FKs de procedimentos, defaults) — catálogo de prod é a fonte de verdade.

### Ops
- Banco local: `docker compose -f docker-compose.db-local.yml up -d` (rollback: `down -v` + `apply_all_migrations.py`). Uso completo em `docs/padronizacao_TISS/ambiente_local.md`.
- **Próximo gate (E4/F0)**: diagnóstico TISS sobre os dados reais locais (`diagnostico_F0_TISS.md`, formato §18 do prompt mestre).

## [2026-12-05] — Corrigido: erro ao analisar caminho de anexos no Lotes Convênios (pasta do mês sem PDFs no nível)

### Contexto
- **Sintoma**: em Lotes Convênios → modal de anexos (OP19), ao colar o caminho da pasta e clicar "Analisar", o usuário recebia o alerta "Nenhum PDF encontrado nas entradas informadas (pastas são varridas no nível atual)".
- **Causa raiz**: a expansão varria APENAS o nível colado. As pastas que o usuário cola são a pasta do MÊS (ex. `IPASGO-OUTUBRO\IPASGO-10-OUTPUT`, `IPASGO-NOVEMBRO`), cujo nível só tem SUBPASTAS (`LISTAGEM`, `UNIFICADO`, "… - Copia") — 0 PDFs no nível → HTTP 400 → alerta. Os PDFs estão 1 nível abaixo. Reproduzido contra o hub local antes e depois da correção (400 → 200 com 236 PDFs da LISTAGEM).
- **Risco identificado na correção**: pastas do mês reais contêm cópias idênticas em irmãs (`IPASGO-NOVEMBRO\UNIFICADO` e `IPASGO-NOVEMBRO - Copia` = mesmos 251 PDFs). Descer sem deduplicação criaria 2 jobs de upload por guia (cópia + original).

### Corrigido
- **Hub `routes/lotes.py` — `_expandir_caminhos_anexos`** (usado por `analisar` E `criar` de anexos): se o nível da pasta colada não tem nenhum PDF, desce 1 nível por vez (BFS) até a 1ª camada com PDFs — máx. `ANEXO_EXPANSAO_PROFUNDIDADE=3` subníveis. Pasta oculta/sistema (`$RECYCLE.BIN`, `~$…`) não é varrida. Freio de segurança `ANEXO_EXPANSAO_MAX_ARQUIVOS=2000`.
- **Dedup por senha entre PDFs expandidos**: mesma senha (11 dígitos) = mesmo anexo da guia → mantém o 1º, colapsa cópias (251 duplicados ignorados no cenário NOVEMBRO; validado: nenhuma senha repetida no resultado). Avulsos colados explicitamente continuam entrando sempre (dedup só por caminho, como antes).
- **Resumo da expansão** ganha `subnivel` (onde os PDFs foram achados) e `duplicados` (cópias colapsadas); mensagem 400 reescrita para orientar ("a pasta existe, mas não tem PDFs (nem em até 3 subníveis). Cole o caminho da pasta que contém os PDFs.").
- **Frontend `GestaoLotes.jsx`**: texto de ajuda do modal atualizado (pasta com subpastas agora funciona) e rodapé do preview informa "PDFs encontrados em subpasta(s)" e "N cópia(s) duplicada(s) (mesma senha) ignorada(s)".

### Comportamento inalterado (regressão verificada E2E no hub local)
- Pasta FOLHA colada direto (`…\LISTAGEM`): 236 PDFs / 168 válidos no lote 312 — idêntico ao resultado antes da mudança.
- Arquivo avulso, aspas de "Copiar como caminho", lote sem permissão, guia fora do lote (tabela com motivo, sem alerta): inalterados.
- `vite build` OK.

### Testes
- Novo `backend/tests/test_expandir_caminhos_anexos.py` (13 testes): descida de subpastas, colapso de cópias por senha, cap de profundidade, pastas ocultas, avulsos, freio de 2000. Suíte completa: 308 passed (1 falha pré-existente DB-dependente em `test_lote_strategy_periodo`, fora de escopo).

### Ops
- Hub local roda com `uvicorn --reload` → mudança já está ativa em dev (verificado E2E). Deploy (Render) exige novo deploy; worker não usa esta rota (expansão é só do hub).

### Observação (fora do escopo, pré-existente)
- Durante os testes o hub local devolveu intermitentemente 401 "Token inválido ou usuário não encontrado" para tokens válidos, em rajadas — correlaciona com blips de SSL do pooler Supabase (problema já documentado; `_query_user_resiliente` existe por isso). O JWT volta a funcionar sozinho. Vale investigar a resiliência do lookup em `dependencies.py` separadamente.

## [2026-12-04] — Corrigido: PermanentError de guia fora do prazo congelava a fila inteira por 15min (login-breaker) + regra de anexo F-com-A

### Contexto
- **Sintoma**: após o anexo da guia 25473630 falhar (19:11), o worker parou de processar os 33 reenfileirados — nenhum dispatch por 15 min, embora os 7 slots estivessem idle e com heartbeat.
- **Causa raiz**: o `_login_breaker_aberto` do dispatcher (proteção contra metralhadora de logins) retém TODOS os jobs do par (user, convênio) por 15min quando vê erro `PermanentError:` recente. O novo prefixo `PermanentError:` da OP19 para guia fora do prazo — que é falha da **guia**, não da **credencial** — armava o breaker sem querer: 1 anexo recusado congelava os 33 pendentes até 19:26, e cada nova guia expirada renovaria o freeze. Confirmado no banco: dispatch retomou às 19:26:32, exatamente no fim do cooldown; fila drenou 22 anexos nos 8 min seguintes.
- **Regra de anexo F-com-A (refinamento)**: guia com itens 'F' **e** ao menos 1 item 'A' agora PODE criar job de anexo (anterior: qualquer 'F' bloqueava). Testado com o job 29474 re-queuado: o **portal recusou o upload da guia 25473630 mesmo com 2 itens aceitos** — a checagem de prazo do `AnexarArquivoGuia` é no nível da GUIA, não do item. O job terminou como PermanentError (1 tentativa, sem cascata, sem retry), com a mensagem do portal visível na tela.

### Corrigido
- **Worker `dispatcher.py` — `_login_breaker_aberto`**: adiciona NOT LIKE `%prazo de faturamento expirado%`/`%prazo expirado%` (helper `_or_cond_excluir_prazo`) — PermanentError de guia expirada NÃO arma o login-breaker (o login funciona; a falha é da guia). Credencial inválida/LOGIN_REJEITADO continuam armando normalmente.
- **Hub `routes/lotes.py` — `_analisar_caminho_anexo`**: bloqueia anexo apenas de guia 'F' **sem nenhum** item 'A'; `reprocessar_anexos_lote` pula permanentes só no reprocesso em massa (job_ids explícitos reprocessam).

### Ops
- **Reiniciar o dispatcher** (o processo rodando ainda tem o breaker antigo — um novo PermanentError de prazo congelaria a fila por mais 15min) e o hub (regra de anexo). Worker OP19/scraper já recarregam os módulos por job.
- Job 29474: terminal em `error`/attempts=3 com mensagem do portal — anexo da guia 25473630 não é aceito pelo portal (prazo da guia), decisão de negócio concluída pela tentativa real.

## [2026-12-04] — Corrigido: loop de reprocessamento nos anexos (OP19) do lote 106616 — guia fora do prazo re-abortava a fila inteira

### Contexto
- **Sintoma**: no envio de anexos do lote 106616 (protocolo 977959), os jobs eram consumidos por apenas 1 slot por vez (~1-2 min/anexo) e a fila vivia em ciclos de erro → "solicitar reprocessamento" → erro de novo.
- **"1 server só" é by design**: o dispatcher serializa OP19 — máx. **1 anexo em voo na frota toda** + intervalo mínimo de 15s entre dispatches (`dispatcher.py`, pacing `_OP19_PACING_SECONDS`, env `OP19_PACING_SECONDS`), proteção contra throttle do portal. Os 7 slots (9000-9006) existem, mas OP19 nunca roda em paralelo.
- **Loop de reprocessamento (o bug real)**: a guia 25473630 (prazo de faturamento expirado — mesma guia da correção anterior) tinha um job de anexo na fila. O portal recusa com `"prazo de faturamento expirado. Nenhuma ação é permitida."`, mas essa falha era tratada como **transitória**: dispatcher re-tentava (attempts 1→2→3), na exaustão **abortava em cascata os ~163 jobs pendentes do protocolo** ("Abortado em cascata — este anexo não foi tentado"), o hub os re-enfileirava em lote ("[auto-retry N/5]", cooldown 180s), a fila reprocessava ~35 uploads até esbarrar de novo na guia expirada → cascata → auto-recuperação → **loop infinito** (logs: cascata 17:50/17:53/17:56; auto-recuperação de 163-164 jobs a cada ciclo). Gastos: cada ciclo queimava 30-40 min de fila e chamadas ao portal.

### Corrigido
- **Worker `op/_anexos_common.py`**: novo `e_permanente_anexo()` + `FORA_PRAZO_MARKER` — "prazo de faturamento expirado" é erro **permanente e específico da guia**: não conta no `checar_circuit_breaker` (nem como falha, nem como bloqueio).
- **Worker `op/op19_anexar_arquivo_guia.py`**: recusa por prazo expirado → levanta com prefixo **`PermanentError:`** (mecanismo já usado p/ credenciais) — o dispatcher grava `attempts=3` e o `retry_failed_jobs` exclui (`%PermanentError:%`), **sem cascata** (demais guias do protocolo seguem).
- **Worker `core/scraper.py`**: pre-flight `_falha_real` ignora erros permanentes — sem isto, a guia expirada (attempts=3) re-abortaria a fila inteira no início de cada próximo job.
- **Hub `services/worker_service.py`**: `_PERMANENT_MARKERS` += `prazo de faturamento expirado`/`prazo expirado`/`permanenterror` — a auto-recuperação não reenfileira e o sync não usa o erro como evidência de bloqueio.
- **Hub `routes/lotes.py`**: `_analisar_caminho_anexo` rejeita anexo apenas de guia fora do prazo **sem nenhum item aceito** (`'F'` sem `'A'`); guia com ao menos 1 item `'A'` **pode enviar anexo** (regra de negócio — o anexo serve aos itens faturáveis; se o portal recusar, a OP19 falha 1x como PermanentError, sem cascata/loop). `reprocessar_anexos_lote` pula erros permanentes apenas no reprocesso em massa — com `job_ids` explícitos o usuário decide e reprocessa mesmo assim.

### Dados
- **Job 29474** (anexo da guia 25473630, guia com 2 itens 'A' + 4 'F') — cancelado como permanente no primeiro momento e **re-queuado** após o refinamento da regra (guia com item aceito = envio permitido): `pending`/`attempts=0`. Se o portal recusar de novo, falha 1x como PermanentError sem afetar a fila. Estado anterior em `scratch/backup_anexos_fora_prazo_977959.json`; script `scratch/fix_anexos_fora_prazo_977959.py` alinhado à regra (só cancela de guias 'F'-sem-'A'). Demais ~99 pendentes do protocolo são de guias válidas e seguem na fila normalmente.

### Ops
- Sem migration. Reiniciar dispatcher/worker (OP19/scraper recompilam) + hub. Frontend inalterado (modal de anexos passa a exibir o motivo permanente no job).
- As falhas 401/timeout de sessão vistas no mesmo período são transitórias (retry do dispatcher já recupera; cooldown auto-recuperação 180s) — comportamento esperado do circuit breaker.

## [2026-12-04] — Corrigido: itens "Aceito" no hub que o portal recusou (fora do prazo) — lote 106616 / guia 25473630

### Contexto
- **Sintoma**: lote 106616 IPASGO (id_lote 312, protocolo 977959) mostrava os 6 itens da guia 25473630 como **Conferido/Aceito**, mas o portal exibia apenas 2 aceitos e **4 "fora do prazo"** (prazo de faturamento expirado).
- **Diagnóstico no banco**: o worker capturou tudo corretamente — o job OP18 #29397 (Conciliar/Conferir todos com auto_envio, 14:47) registrou em `result_data.itens_erro` a recusa do portal para os idServicos 102043027/29/31/32: `"API Error ConferirItem: Guia 25473630 com prazo de faturamento expirado. Nenhuma ação é permitida."` (e #29408, reenvio às 15:27, mesmo erro). O problema era o **hub**: as rotas gravam o status otimisticamente ('A'/67 + 'Conciliado') **antes** do job rodar (`lotes.py` update item; `conciliacao.py` conciliar/conciliar-manual/editar-item/conciliar-manual-ag/reverter/delete lote-ag), e o consumer da OP18 (`marcar_itens_conferidos`) só processava `itens_sucesso`, **descartando `itens_erro`** — os 4 itens ficaram "Aceito" para sempre e a tela ainda permitia reenvios fúteis.
- O portal **não expõe** "fora do prazo" na importação da OP17 (a letra vem 'P'); o bloqueio só aparece ao tentar conferir.

### Corrigido
- **Novo status `'F'` (Fora do Prazo)** em `status_conferencia` (coluna TEXT já existente — sem migration; espelho legado 78). Mensagem original do portal guardada em `portal_meta.fora_prazo` (tooltip no frontend).
- **`services/faturamento_conferencia_service.py` — `marcar_itens_conferidos`** (consumer OP18): passa a processar `itens_erro` — recusa por prazo expirado → status 'F' + mensagem em `portal_meta`; recusa genérica do ConferirItem → **reverte ao status anterior** ao update otimista (novo campo `statusAnterior` nos params do job); erro apenas em EditarDataRealizacao (`etapa='data'`) → mantém o status (portal aceitou a conferência) e sinaliza `portal_meta.erro_data`. `upsert_itens_conferencia` (OP17) não degrada 'F'→'P' no re-import e limpa `fora_prazo` quando o import traz status definitivo (A/R/I).
- **`routes/lotes.py` (PUT /itens) + `routes/conciliacao.py` (6 blocos OP18)**: jobs OP18 agora carregam `statusAnterior` (letra antes do update otimista) para o consumer reverter; PUT /itens bloqueia auto_envio de item 'F' (400 com a mensagem do portal), como já fazia com Inapto.
- **Worker `op18_conferir_faturamento.py`**: `itens_erro` ganha `etapa` (`'conferencia'` = status NÃO aplicado pelo portal; `'data'` = conferência aplicada, só a data recusada) via `_ErroEtapa` — o consumer não depende de parse de string.
- **Frontend (`GestaoLotes.jsx` + `LoteItens.jsx`)**: badge **"Fora do Prazo"** (âmbar/laranja) com a mensagem do portal no tooltip; ciclo manual de status e botão de envio OP18 bloqueados para 'F' (mesmo tratamento do Inapto); "Conferir todos" ignora 'F'; filtro de status + opção de export CSV + card "Fora do Prazo" no dashboard (e fora da contagem de "Não Conferido").

### Dados
- **Correção pontual aplicada**: os 4 idServicos da guia 25473630 (102043027/29/31/32) atualizados para 'F'/78 + `portal_meta.fora_prazo` — script `scratch/fix_lote_106616_guia_25473630.py`, estado anterior em `scratch/backup_lote106616_guia25473630.json` (auditoria/rollback). Escopo verificado no banco: nenhum outro lote tinha erro de prazo ignorado (apenas os 2 jobs 29397/29408, todos desta guia). Conciliação/agendamento_id dos 4 itens mantidos (decisão do usuário desvincular ou não).

### Ops
- Sem migration (coluna TEXT `status_conferencia` aceita 'F'). Reiniciar hub + worker (OP18 recompila via importlib) e rebuild do frontend.
- Liquidação dos erros de data de #29397 (7 itens "data menor que liberação") já tinha ocorrido via retries bem-sucedidos #29398–#29407 — sem ação.

## [2026-12-01] — Corrigido: ⚠ "Sem Carteirinha Cadastrada" falso + filtro de pacientes que não encontrava (página Guias)

### Contexto
- **Sintoma**: na página Guias (abas Solicitações e Guias), pacientes COM carteirinha cadastrada (ex.: YAN LOURENCO GOMES, carteirinha 667160248) exibiam ⚠ "Sem carteirinha cadastrada"; e o filtro "Paciente / Carteirinha" não os encontrava ao digitar o nome.
- **Diagnóstico no banco**: tenant 1 tem **1697 carteirinhas**, mas a página carregava `GET /carteirinhas/?limit=1000` — o endpoint ordena por **nome** e corta no limite, então tudo a partir de "LEWIS..." (posição 1000+) ficava fora da lista local (YAN = posição **1683**). O número da carteirinha na célula dependia desse lookup local (`carteirinhas.find(c => c.id === g.carteirinha_id)`) → falhava → ⚠ falso; o dropdown (filtro client-side) idem.
- **Agravante**: o backend `/guias/` já devolve `carteirinha_numero` correto (outerjoin por `carteirinha_id` com regra de tenant) nas duas abas, mas o frontend lia `g.carteirinha || g.carteirinha_num` — **nomes de campo inexistentes**; o campo certo nunca era usado.
- Guias com `carteirinha_id NULL` (25 no tenant 1) são de pacientes genuinamente sem carteirinha (código beneficiário IPASGO tipo "276702-3" não casa com número de carteirinha): ⚠ legítimo, sem correção.

### Corrigido
- **`utils/fetchAllCarteirinhas.js` (novo)**: busca paginada do `/carteirinhas/` (blocos de 1000) até alcançar `total` — substitui os GETs únicos com limite fixo.
- **`pages/BaseGuias.jsx`**: célula do paciente usa **`g.carteirinha_numero`** (join do backend) como fonte primária, lookup local só como fallback; lista de pacientes carregada com o helper paginado (todas as 1697); options do filtro passam a exibir `nome (nº carteirinha)` — dá para buscar também pelo número.
- **`components/NovaSolicitacaoModal.jsx`**: mesmo helper paginado por convênio (limit=1000 era latente — convênio 3 já tem 787 carteirinhas e cresceria para o mesmo defeito).
- **`components/SearchableSelect.jsx`**: teto de render do dropdown 1500→3000 (com a lista completa, 1500 ainda escondia o fim do alfabeto sem busca digitada).

### Ops
- Só frontend; backend já devolvia o campo correto — sem migration, sem reiniciar hub. `vite build` OK.
- A página passa a fazer 2 requests de carteirinhas no load (1000+697) em vez de 1 — endpoint tem cache ttl=300 por página; efeito desprezível.

## [2026-12-01] — Corrigido: corrida reconcile × import manual criava 2 jobs op11 quase simultâneos (#29240/#29241)

### Contexto
- **Sintoma** (13:03 de 2026-12-01): usuário criou um import OP11 manual e a lista mostrou **dois** jobs criados "ao mesmo tempo" — `#29240` e `#29241`.
- **Diagnóstico no banco**: `#29240` (13:03:15, `priority=5`, `origem_reconcile=true`, janela 11/11→01/12) foi criado pelo **reconcile automático** (`solicitacao_reconcile_service`, loop de cleanup a cada 10 min); `#29241` (13:03:36, `priority=0`, janela 01/11→30/11) foi o **job manual** do clique. Ou seja: não foi duplicação do clique — foram dois criadores diferentes no mesmo minuto.
- **Causa raiz**: o reconcile tem guard contra job pendente (`NOT EXISTS status IN pending/processing`), mas roda ANTES do clique; o caminho manual (`create_jobs`) não tinha o guarda espelhado — nada impedia que o job automático recém-enfileirado ficasse redundante ao lado do manual, dobrando o hit no portal IPASGO e confundindo a lista.

### Corrigido
- **`supersede_pending_reconcile_jobs`** (`services/solicitacao_reconcile_service.py`): ao criar job manual de rotina de re-checagem (`op11_import_guias_api`, alias `'11'`), apaga jobs de reconcile ainda **`pending`** do mesmo tenant (user+convênio+rotina). DELETE atômico condicionado a `status='pending' AND params->'origem_reconcile'='true'` (row lock serializa contra o claim do worker — job em `processing` nunca é tocado). Nunca lança (supersede não pode falhar a criação manual); o reconcile re-avalia o tenant no próximo ciclo e re-enfileira se sobrar solicitação pendente fora da janela do import manual.
- **`create_jobs`** (`routes/jobs.py`): chama o supersede após o dispatch+commit (job manual já persistido como pending; se o supersede falhar, fica o comportamento antigo) e devolve `superseded_reconcile` no response.
- **Frontend** (`Importacoes.jsx`): alert de sucesso informa "(N job(s) automático(s) de re-checagem substituído(s) por este import)" quando aplicável; jobs com `params.origem_reconcile` ganham badge **"🔄 Re-checagem automática"** na lista (azul, com tooltip explicando que o sistema criou, não o usuário) — resolve também o "de onde veio este job?" dos que aparecem fora de horário de clique.

### Testes
- `tests/test_solicitacao_reconcile.py`: +`TestSupersedeReconcile` (6 casos: aliases da rotina, DELETE condicionado com commit, rotina não-recheck não executa DELETE, zero pendentes não commita, erro não propaga com rollback). Suíte do arquivo: **17 passed**.

### Ops
- Sem migration; só backend + frontend. Reiniciar o hub é suficiente (workers inalterados).
- `#29240`/`#29241` já executaram com `success` — import é idempotente (upsert por guia), nenhuma limpeza necessária.

## [2026-11-30] — Adicionado: códigos AMIL da equipe clínica (seed) + risco de glosa por senha duplicada

### Adicionado (JSONB — um código AMIL por CBO, migration 0122)
- **Contexto**: hoje o portal AMIL devolve um `idEquipeClinicaOperadora` **por CBO** para profissionais multi-CBO (ex.: CRP 5773 com 251545→857475 e 239425→861300). A AMIL normalizará no futuro agregando os CBOs no mesmo profissional (código único) — até lá o mapa completo vive em JSONB.
- **Migration 0122** (`0122_amil_codigo_por_cbo.sql`, só DDL, applier `scripts/apply_migration_0122.py` — aplicada): `corpo_clinico.codigo_amil_por_cbo JSONB` com mapa `{"<CBO>": "<código>"}` (**chaves sempre TEXTO** — CBO tem zero à esquerda). `codigo_amil` (0121) mantém o código do CBO da linha; quando a AMIL normalizar, o mapa colapsa para 1 par **sem quebrar consumidores**.
- **Resolver** (`amil_faturamento_service.resolver_ou_criar_profissional_amil`): nova chave de match por **par exato CBO→código** (`JSONB @>`) entre codigo_amil e CPF — cobre o item chegado pelo contexto de outro CBO; todo match/create mescla o par no mapa (`merge_codigo_por_cbo`, helper puro).
- **Envio OP6** (`routes/lotes.py preparar_envio_amil_lote`): cada item sai com o **código do SEU CBO** (`codigo_amil_para_cbo(prof.codigo_amil, prof.codigo_amil_por_cbo, portal_meta.cbo || prof.CBO)` — fallback `codigo_amil`) e o `cbo` do payload passou a ser o do contexto do item (antes: sempre o CBO da linha). Worker inalterado.
- **Seed atualizado e re-executado**: grava o mapa completo de pares em todas as linhas (38/38 user_id=1; GABRIELA LOPES com `{'251545': '857475', '239425': '861300'}`); idempotente.
- **Testes**: 3 novos de helpers puros (seleção por par do item, fallback pós-normalização, merge sem mutação); suíte backend completa: **269 passed**.

### Adicionado
- **Seed `backend/scripts/seed_amil_equipe_clinica.py`** (ops, gitignored como os demais seeds): popula `corpo_clinico.codigo_amil` (user_id=1) a partir da equipe clínica do portal AMIL (`codigoTsEquipeClinica`), extraída de um HAR capturado no navegador autenticado (endpoint paginado `.../solicitantes?start=N&limit=10`) ou JSON puro. Ordem de match (espelhando o escopo do `resolver_ou_criar_profissional_amil`, user_id=1 OU NULL): **1º conselho+registro** (CRFA≡CREFONO, case-insensitive; `numeroCrm` é o nome do campo de registro no AMIL, vale para qualquer conselho) → **2º nome exato normalizado** (upper + colapso de espaços; backfill só de campos vazios) → **3º insere** nova linha (`tipo_profissional='profissional'` sempre — a lista AMIL é de profissionais; CPF só quando tem 11 dígitos, sem `id_profissional`) + vínculo `corpo_clinico_convenios` id_convenio=9. **CPF nunca é chave**: o portal devolve número com zeros à esquerda suprimidos (payload contém CPFs de 9/10 dígitos irrecuperáveis). `--dry-run` gera só relatório; re-run idempotente.
- **Regra multi-CBO** (profissional com 2 CBOs/códigos no portal, ex.: CRP 5773 com 251545→857475 e 239425→861300): **NÃO cria segunda linha** em corpo_clinico — `codigo_amil` guarda o código do item cujo `codigoCbo` casa com o CBO da linha (senão o 1º) e o **mapa completo** vai para `codigo_amil_por_cbo` (JSONB, ver acima). Motivo: o `resolver_ou_criar_profissional_amil` resolve por `.first()`; uma 2ª linha criaria ambiguidade de match. Duplicidades pré-existentes no banco: pareamento por CBO; par não único → `[DUP?]` sem gravar (revisão manual, sem merge automático).
- **Execução (2026-11-30)**: 45 itens do portal → 38 pessoas (7 multi-CBO): 24 OK (já corretos pela OP5) · 11 UPDATE (NOME-FALLBACK) · 3 NOVO (CREF 8987 VALDEMAR HARUO KUBO, CRP 22099 HAGATA, CRP 7893 LARISSA MARTINS FERREIRA) · 0 DUP · 0 sem-match. Pós-seed: 40 linhas user_id=1 com `codigo_amil` e 40 vínculos ao convênio 9. Re-run: 38 OK, 0 mudanças (idempotente).
- **Risco de glosa por senha duplicada** (`frontend/src/pages/LoteItens.jsx`, lotes AMIL): a senha AMIL é única por guia — senha presente em **mais de uma GUIA distinta** no mesmo lote agora é alerta de glosa. Novo `senhasDuplicadasMap` (`useMemo`) agrupa senha → conjunto de `Guia` distintos (itens da MESMA guia compartilham a senha e NÃO contam como risco); `getRiscosPorColuna` ganha o array `senha` com a mensagem "Senha usada em N guias deste lote (senha deve ser única)"; a célula da senha exibe `AlertTriangle` vermelho com `title="Risco de Glosa: ..."` no mesmo padrão das demais colunas. Badge "Risco(s) de Glosa", card do dashboard e filtro de risco passam a incluir o novo risco automaticamente. `vite build` OK.
- **Risco de glosa — linha duplicada na mesma guia** (caso real lote 309, senha `TR2026011722443`): os 2 itens da senha estavam na MESMA guia (540044789), então a regra "guias distintas" não alertava — o que o operador via era **2 linhas do mesmo procedimento/data/horário** (60102080 2× em 23/11 13:00, com profissionais do portal distintos; idem guia 538250116 com 60102241 2×). Novo `linhasDuplicadasMap` agrupa `(senha||Guia) + procedimento + data + hora início` e conta: 2+ itens = "Linha duplicada: mesmo procedimento/data/horário Nx nesta guia" (alerta na célula da senha, entra no badge/filtro). Guia multi-procedimento (códigos diferentes) e o mesmo procedimento em dias/horas diferentes NÃO contam.

## [2026-11-20] — Adicionado: AMIL OP0 Login + OP1 Consulta Guias (convênio 9)

Ref: `docs/plano_amil_op0_op1.md` · Prompt: `Prompts_implantacoes/amil/prompt_amil.yaml`

### Adicionado
- **OP0 — `op0_login` AMIL** (`Local_worker/Worker/9-amil/`, estrutura nova espelhando caesan/bradesco): Selenium **undetected-chromedriver** (`selenium_manager` roteia convênio 9 para UC — portal com Akamai `_abck/bm_sz`). Fluxo: login → aceitar cookies OneTrust (opcional) → `login-usuario`/`login-senha` → botão Entrar (xpath) → espera URL sair de `/login` + readyState → extração mascarada de sessão/cookies/tokens em runtime (storage → JWT payload; **tokens nunca persistem completos no banco**). Erro visível → `LOGIN_REJEITADO:` (fatal, circuit breaker do dispatcher).
- **OP1 — `op1_consulta_guias`** (`9-amil/op/op1_consulta_guias.py`): fetch via JS no contexto autenticado (padrão Bradesco Fature OP1) contra `/credenciadomedico/pedidos-autorizacao` (accept vendor `...pedidos-autorizacao.v1+json`, `authorization: Bearer`, `x-session`, `x-user`). Paginação por `totalCount` com `start = 1, 11, 21, ...` (sem depender de `links.next`); **precedência de filtros: senha > carteirinha > intervalo de datas** (senha enviada despreza datas). Detalhe por guia (`/{numeroPedido}?numeroAssociado=...`) enriquece: `numeroGuia`, `pedidoConfirmado`, `validadeSenhaAutorizacao`, procedimentos e pacote. Funções puras testáveis (`montar_params_busca`, `calcular_starts`, `mapear_pedido_para_records`).
- **Mapeamento para `base_guias`** (1 record por procedimento): `numeroPedido→guia`, `numeroGuia→guia_prestador`, `numeroAssociado→codigo_beneficiario/carteirinha`, `nomeAssociado→paciente`, `situacao→status_guia` (normalizado: Autorizado/Cancelado/Em análise), `senhaAutorizacao→senha`, datas→`data_solicitacao/data_autorizacao/validade`, `procedimentosMedicos[].codigo/nome→codigo_terapia/nome_terapia`, `quantidadeSolicitada→qtde_solicitada`, `quantidadeAutorizada→sessoes_autorizadas`, `pedidoConfirmado→status_token`.
- **Cadastro de códigos de faturamento**: `pacotesAutorizados[].codigo` (pacote, ex. `91000947`) **não é coluna de base_guias** — o sync faz upsert do vínculo `procedimentos.codigo_procedimento → procedimentos.faturamento` por convênio (`_cadastrar_codigos_faturamento`; existente ganha faturamento/nome se vazio, inexistente cria ativo). Falha no cadastro não impede a gravação das guias.
- **Carteirinha automática**: `_ensure_carteirinha_amil` vincula/cria carteirinha do beneficiário com o nome (`numeroAssociado`/`nomeAssociado`).
- **Migration 0120** (`0120_amil_op0_op1.sql`, só DDL): `base_guias.status_token BOOLEAN NULL` + COMMENT. Aplicador `backend/scripts/apply_migration_0120.py`.
- **Seeds via script (nunca migration)**: `backend/scripts/seed_amil_ops.py` (OPs `op0_login`/`op1_consulta` nos 3 catálogos — `public.convenio_operacoes` com descrições atualizadas, `public/worker.integrador_operacoes`) e `backend/scripts/seed_amil.py` (credenciais user_id=1, id_convenio=9: login `02378954557`, senha Fernet env `AMIL_SENHA`, cod_prestador `67628788`).
- **Backend**: `routes/jobs.py` — AMIL 9 em `is_standalone` (OP0/OP1 com aliases), validação de ≥1 filtro na OP1 (400 senão), `strict_session_affinity=True` (sessão Akamai presa ao mesmo slot Chrome); `guias_sync_service` — ramo AMIL em `_normalize_status`, coluna `status_token` no record/update, cadastro de códigos e carteirinha automática.
- **Frontend** (`Importacoes.jsx`): campos AMIL OP1 (Data Início/Fim ISO, Senha de Autorização com hint "se informada o intervalo de datas é ignorado", Carteirinha), payload só com campos preenchidos, reset ao trocar convênio/rotina, standalone igual Bradesco OP0. `vite build` OK.
- **Docs**: fluxos reais em `Local_worker/docs/fluxos/9-amil/op0_login.md` e `op1_consulta_guias.md`.

### Corrigido
- **QA suíte de testes**: fixture `test_fature_cascata` usava `Base = MagicMock()` no `database` falso — classes ORM do `models.py` do worker quebravam no import (`UserConvenio.user_id`); agora Base declarativa real. Mock de `database/security_utils/server` passou a ser incondicional (na suíte completa os módulos reais já estavam em `sys.modules` e o scraper carregava decrypt real → `AUTORIZE_SEM_CREDENCIAIS`). Fixture `test_amil_op1` restaurava módulos originais apenas pelo diff de chaves (fakes sem `get_db` vazavam e quebravam `routes/guias.py` nos testes seguintes). Suíte completa: 248 passed (1 falha pré-existente DB-dependente em `test_lote_strategy_periodo`, fora de escopo).
- **Segurança de credenciais**: `seed_amil.py` sanitizado — sem login/senha/cod_prestador no código; valores passam a viver APENAS em `backend/.env` (gitignored) ou env (`AMIL_LOGIN/AMIL_SENHA/AMIL_COD_PRESTADOR`), abortando com mensagem se ausentes. Estrutura já protegida: toda a pasta `scripts/` está no `.gitignore` (nada de seed foi commitado).
- **Mismatch ChromeDriver/Chrome no UC** (1º run AMIL: "ChromeDriver only supports Chrome version 158, Current browser version is 157"): `selenium_manager` agora detecta a major do Chrome instalado (Windows: registro BLBeacon; POSIX: `--version`) e fixa `version_main` no `uc.Chrome`; se mesmo assim vier `SessionNotCreated` por versão, expurga o cache do driver patchado (`~/appdata/roaming/undetected_chromedriver`) antes de re-tentar. Validado na máquina do incidente: detecta 157 e cria sessão UC headless com sucesso.

### Ops
- Aplicar migration 0120 e rodar `seed_amil_ops.py` + `seed_amil.py`; reiniciar hub (novas validações de rotas) e frota worker (pasta `9-amil/` nova + `selenium_manager`/`factory`/`models` alterados).
- Credenciais: valores reais ficam no BANCO (`user_convenios`) e chegam aos jobs nos params (injetados pelo hub) — o seed `seed_amil.py` não contém segredos (placeholders "a preencher"; descomentar APENAS na execução e re-comentar após o uso; nunca commitar).

## [2026-11-21] — Corrigido: AMIL OP0/OP1 contra o portal real (diagnóstico Chrome DevTools) — E2E verde 140/140

Diagnóstico no portal real com Chrome DevTools MCP (login manual monitorado + captura de rede/storage) após o 1º job real (28842) falhar com 403 HTML. Contrato revisado e código corrigido; validação E2E do stack real do worker (UC headless) coletou **140/140 pedidos com 140 detalhes** no range 2026-10-31..2026-11-14, records idênticos à captura de referência.

### Corrigido (contrato real do portal)
- **Akamai reprova UA `HeadlessChrome` na edge**: a navegação tomava 403 "Acesso Negado" antes mesmo do form (`server-timing: ak_p`). `selenium_manager` injeta UA real equivalente quando headless (Windows/Linux por `version_main` detectado); **AMIL deve preferir `SGUCARD_HEADLESS=false`** (headful validado no DevTools). Validado: E2E headless com UA real passou por login + ~280 requests sem bloqueio.
- **Tokens NÃO ficavam no storage-scan antigo**: fonte primária é `localStorage['acesso-info']` — `tokenInfo.accessToken` (Bearer), `sessionToken` (x-session JWT), `credenciadoInfo.codigo` (x-user). `core/session_extractor.py` reescrito (acesso-info primeiro, cascata JWT como fallback); **accessToken rotaciona a cada ~30 min** (`expiresIn: 1800`) ⇒ OP1 re-extrai os tokens ANTES DE CADA requisição (`tokens_fn`), sem cache de Bearer/JWT entre calls.
- **Filtro de senha/carteirinha/guia é o query param unificado `identificacao`** (UI: "Identificador — número da carteirinha, senha ou número do pedido"); com identificador a API DESCARTA as datas. A hipótese `senhaAutorizacao` retornava 400 `pedido.nao.encontrado`. D6 revisada; testes atualizados.
- **404 `messageKey: integracao.pedido.autorizacao.nao.encontrado` = resultado VAZIO** (não é erro — sem retry): listagem vazia → job success com 0 records; detalhe vazio → record mínimo.
- **OneTrust intercepta o clique no Entrar** (submit não disparava com o banner aberto): OP0 aceita o banner ANTES de preencher; click Selenium com fallback de click via JS (banner e botão Entrar).
- **Sessão salva: `/login` redireciona direto para `/home` e o form NUNCA aparece** (`temForm=false`): OP0 decide por POLL "form visível OU URL sai de /login" — a checagem instantânea dava falso LOGIN_REJEITADO durante o boot do SPA.
- Diagnóstico do 403-Akamai na OP1: quando o corpo vem em HTML ("Acesso Negado"), o log explicita a causa (UA headless) e o erro segue como `SESSAO_EXPIRADA` para a escada de re-login (renova o sensor `_abck`).

### Docs
- `Local_worker/docs/fluxos/9-amil/op0_login.md` e `op1_consulta_guias.md` reescritos com o contrato real (tokens/acesso-info, rotação 30 min, identificacao, 404-vazio, Akamai/UA, OneTrust, sessão salva).
- `Prompts_implantacoes/amil/prompt_amil.yaml` e `docs/plano_amil_op0_op1.md` (D6 revisada + riscos resolvidos).

### Adicionado (perf — jobs 28845/28846 demoravam ~12 min para 199 guias)
- **Fetch em lote paralelo DENTRO do navegador** (`_LOTE_JS`, Promise pool com AbortController por fetch): um único round-trip Selenium dispara N fetches concorrentes no contexto autenticado e devolve todos — elimina N round-trips Python→chromedriver individuais. Constantes: `LOTE_CONCORRENCIA=6`, `LOTE_TAMANHO_DETALHE=24`, `LOTE_BATCH_TIMEOUT_S=120`.
  - **Paginação em lote**: as páginas restantes (independentes por start fixo) vão em 1 lote (antes 19 chamadas sequenciais).
  - **Detalhes em lotes de 24**: 199 guias ≈ 9 lotes × ~5-10s ≈ **1 min** (antes ~11 min sequenciais). Log de progresso por lote ("Lote k: +24 detalhes (acumulado n/total)").
  - Tokens re-extraídos por lote (rotação 30 min); 401/403 em qualquer item aborta com `SESSAO_EXPIRADA` (escada do core); transientes ganham 1 retry em lote; 404-vazio por item = vazio.
  - Validado E2E no portal real: 199/199 detalhes via 9 lotes sem bloqueio Akamai (burst de 6 concorrentes é comportamento normal do SPA). Job completo de ~12 min → ~2-3 min.

### Corrigido (incidente job 28845 — 199 pedidos, 02:28-02:41)
- **"Job processing após concluir"**: NÃO estava travado — a coleta terminou (199/199 às 02:30) mas a **fase de detalhes** (199 × ~2-3s ≈ 11 min) é silenciosa e mais lenta que a coleta; o operador leu "199/199" como conclusão. O dispatcher estourou o timeout de leitura (600s) às 02:38 e **manteve 'processing' por design** ("worker fará a entrega") — o worker finalizou às 02:41 via `_finalize_job_row` condicional (sobrevive ao timeout HTTP). **Fix de liveness**: log de progresso a cada 25 detalhes + aviso inicial ("Fase de detalhes iniciada: N pedidos — aguarde").
- **`codigo_faturamento` nulo em todos os records**: `pacotesAutorizados` vive **dentro de `sequenciaPrincipal`** (não na raiz) — leitura na raiz deixava o pacote sempre nulo e `procedimentos.faturamento` sem cadastro. Fix no `mapear_pedido_para_records` (sequenciaPrincipal + fallback raiz); testes atualizados.
- Ingestão validada no banco: job 28845 → **180 guias 'Autorizado' em base_guias (status_token 100% preenchido, guia_prestador seq001, carteirinhas vinculadas com paciente) + 13 solicitações** (canceladas/em análise) — hub consumiu via webhook (`result_consumed=true`), provando que o hub roda o código novo.
- Para cadastrar os códigos de faturamento deste range (ficaram nulos no 28845), **re-executar a OP1 para 2026-11-01..2026-11-20**: o upsert é idempotente (mesmas chaves únicas) e agora os pacotes fluem para `procedimentos.faturamento`.

### Corrigido (199 → 193: 6 solicitações perdidas no sync)
- **Causa-raiz (NÃO era zero à esquerda)**: a busca de solicitação existente no braço não-autorizado do `guias_sync_service` filtrava por `job_id + terapia + carteirinha` **sem a guia** — e a AMIL tem múltiplos pedidos (guias distintas) com a mesma terapia e mesma carteirinha. O registro posterior achava a linha do anterior, entrava no ramo de UPDATE e **sobrescrevia a guia** — 6 solicitacoes CANCELADO perdidas por run (SOPHIA ×2, PEDRO, SABRINA, GABRIEL, JOÃO PEDRO — os "pacientes não relacionados" que motivaram a hipótese do zero). **Fix**: `Solicitacao.guia == record["guia"]` incluído no filtro.
- **Zero à esquerda auditado e descartado como causa**: colunas `carteirinhas.carteirinha`/`codigo_beneficiario` são TEXT, 11 carteirinhas AMIL preservam o "0" inicial, 0 guias órfãs, 0 duplicatas por LPAD. Mesmo assim, `mapear_pedido_para_records` agora força `str()` na carteirinha/beneficiário (defesa contra coerção numérica futura — regra PO: carteirinha é texto).
- **Remediação executada**: re-sync do job 28846 com o código corrigido (mesmo caminho do webhook) → 180 base_guias atualizadas (idempotente) + **as 6 solicitacoes restauradas** (cobertura 199/199); 7 vínculos `procedimentos.codigo_procedimento → faturamento` cadastrados no re-sync.
- ⚠️ **Reiniciar o hub** para o fix do sync valer nas próximas ingestões via webhook.

### Testes
- 55 testes AMIL verdes (novos: fonte primária acesso-info, 404-vazio, identificacao/guia, pacote em sequenciaPrincipal, dividir_em_lotes); suíte completa: 253 passed na última execução estável (1 falha pré-existente DB-dependente em `test_lote_strategy_periodo`, fora de escopo).

### Corrigido (startup do hub morria numa janela ruim do pooler)
- `Base.metadata.create_all` rodava **sem retry** no import do `main.py` — com o pooler intermitente (6543 derrubando conexões novas em janelas ruins), uma única falha impedia o backend de iniciar (o `--reload` morria no SpawnProcess). **Fix**: `_create_all_com_retry` (5 tentativas, backoff progressivo 3s×i) — o pool descarta a conexão quebrada entre tentativas. Validado: `import main` OK em 7,6s.
- Diagnóstico de portas no incidente: 6543 (transaction pooler) respondia em 4,1s e caía intermitentemente; 5432 (session pooler) instantâneo. Se o 6543 continuar instável, alternativa operacional: apontar `DATABASE_URL` para a porta 5432 (os scripts de migration forçam 6543 via replace — revisar nesse caso).

### Corrigido (hub: "SSL connection has been closed unexpectedly" no cleanup loop)
- **Causa**: Supavisor/pooler do Supabase mata conexões com transação longa/ociosa (`idle in transaction`) — o purge de retenção (17k+ logs) rodava ~10 DELETEs **numa única transação de minutos**, e o cleanup de anexos mantinha a transação aberta **durante os DELETEs HTTP no Storage**. A conexão morria no meio e a etapa seguinte (reclaim) era pulada (um único `try` para tudo).
- **Fix em 3 camadas** (`retention_service.py`, `cleanup_service.py`, `main.py`):
  1. `_purge_in_lotes` faz **commit a cada lote** — transações curtas; o resumo `[RETENTION]` virou telemetria não-fatal.
  2. `cleanup_expired_attachments`/`delete_expired_patients` **fecham a transação após a leitura**, antes do I/O lento de Storage.
  3. `_run_cleanup_once` executa **cada etapa isolada** (pacientes/anexos/retention/reconcile/reclaim) com rollback entre elas — conexão morta numa etapa não pula as demais (`pool_pre_ping` reabre na checkout seguinte).
- **Nota de infra (2026-11-21 ~03:40)**: o pooler 6543 do Supabase estava derrubando inclusive conexões NOVAS ("SSL connection has been closed unexpectedly" no handshake) — instabilidade ativa do Supabase; suíte completa da vez rodou 10 min com 9 erros de conexão em `test_lote_strategy_periodo` (passa isolado, 2,9s). Os engines já tinham `pool_pre_ping`+`pool_recycle=300`; o fix acima elimina as janelas de transação longa que agravavam as quedas.

## [2026-11-21] — Corrigido: ABA CLMF (101) — login aposentado pelo portal; novo fluxo API+SSO (ref. clmf_hub_basic)

O portal mudou: o login visual Selenium (`emailAba`/`senhaAba`/`btnEntrarAba` em app.) foi **aposentado** pelo painel novo, e o sistema antigo (PHP com os `_ajax/*`) agora vive na **raiz** (`abalarissamartinsferreira.com.br`). Referência: `C:\dev\clmf_hub_basic\worker\Worker\clmf_scraper.py` (op download evoluções).

### Alterado (`Local_worker/Worker/101-aba_clmf/`)
- **`config/constants.py`**: modelo de DOIS domínios — `APP_URL` (painel novo: `/api/auth/login`, `/api/sso/emitir`) e `BASE_URL` = **raiz** (todas as URLs de AJAX/telas das OPs re-apontadas: `_ajax/Schedule.ajax.php`, `pagamentos/home`, `schedule/*`, `_ajax/RelatorioMensalIpasgo.ajax.php`, `prontuarios/*`). `SSO_DESTINO` ajustável por env `CLMF_SSO_DESTINO` (default `/prontuarios/home/status/1` — precisa estar no MENU da conta; API recusa com 422). `AJAX_TIMEOUT=60`.
- **`core/scraper.py`**: login **HTTP puro, sem Selenium** — (1) `POST /api/auth/login` {email, senha} → Bearer; (2) `POST /api/sso/emitir` {destino} → token SSO de uso único + url; (3) POST form do token → PHPSESSID no sistema antigo. Cookies do domínio antigo alimentam `scraper.session` (OPs) e são injetados no driver via CDP (`Network.setCookie`). `is_logged_in()` por **sonda HTTP na tela autenticada** (SSO_DESTINO — o `GET /` redireciona para `/_sso/emitir.php` mesmo autenticado, medido no portal real). Login em sessão temporária separada (cookies do painel não poluem o jar das OPs). Sessão reusada quando a sonda passa. `process_job`: decisão de login pela sonda (não por contagem de cookies) e sync Selenium→session removido (cookies velhos do driver sobrescreviam o PHPSESSID do SSO); purge anti cross-talk de `config` no nível do módulo (o import top-level roda antes do execute_op).
- **`op/op0_login.py`**: wrapper fino — delega a `scraper.login()`; falha levanta `LOGIN_REJEITADO` com diagnóstico (401 credenciais / 422 destino fora do menu).
- **Purga anti-recursão**: removida a definição duplicada de `login()` que roteava via `execute_op` (op0 → scraper.login → loop).

### Validado E2E no portal real (credenciais do banco, user 1)
Sonda sem sessão False → login True (PHPSESSID/gf_login/userView) → sonda pós-login **True** → reuso pula o login → `POST _ajax/Schedule.ajax.php` na raiz com a sessão SSO **HTTP 200**.

## [2026-11-14] — Corrigido: estabilidade da frota worker 11–14/11 (entry retroativa — lock global de carga de OPs, circuit breaker de login, cross-talk de namespace packages)

Entrada retroativa consolidando a janela 2026-11-11..14 que ficou sem registro. Sem git no repo; descrições levantadas do estado atual do código e das docstrings/incidentes referenciados.

### Corrigido (race condition na carga de OPs — incidentes 26219-26224)
- **`Local_worker/Worker/op_load_lock.py` (novo)**: lock global (`threading.Lock`) serializando a região crítica purge de `sys.modules` + `spec_from_file_location` + `exec_module` entre convênios. Com jobs de convênios DIFERENTES carregando OPs concorrentemente no mesmo processo, o header da OP A (`from core.exceptions import ...`) podia resolver `core` a partir do `sys.path[0]` do convênio B → `ModuleNotFoundError: core.exceptions`. Adotado pelos scrapers `1-bradesco` e `9-amil` (`with op_load_lock:` envolvendo o purge+carga em `execute_op`).

### Corrigido (namespace packages sobreviviam à purga anti cross-talk — incidente 2026-11-11, jobs CAESAN 23711/23667)
- Pacotes **namespace** (pastas `config/` sem `__init__.py`, ex.: 102-caesan e 6-ipasgo) têm `__file__=None` e **sobreviviam** à purga de `sys.modules` — o `config` namespace envenenado (com `settings` apontando para o `settings.py` de OUTRO integrador) persistia entre jobs e `from config import settings` no op0 levava o Chrome ao PORTAL ERRADO.
  - `core/scraper.py` de `102-caesan`: a purga agora também examina cada entrada de `__path__` de pacotes sem `__file__` (mesma lógica aplicada em `6-ipasgo/core/scraper.py` em 14/11).
  - `config/__init__.py` criados em `102-caesan` e `6-ipasgo`: novos imports já nascem pacotes regulares (a purga por `__path__` cobre processos vivos que ainda carregam o namespace).
- `1-bradesco/core/scraper.py`: purga top-level de `core`/`config` de `sys.modules` ANTES dos imports do próprio scraper — o job_lock serializa jobs, mas o scraper do convênio anterior (ex.: 6-ipasgo) deixava `sys.modules['core']` apontando para o pacote DELE; o import top-level resolvia o pacote errado ("No module named 'core.exceptions'"). Incidentes 26219-26224 / canário 14/11.

### Adicionado (circuit breaker de login no dispatcher — incidente: conta BLOQUEADA por retries)
- **`Local_worker/Worker/dispatcher.py`**: job com `LOGIN_REJEITADO` (ou `PermanentError:`) arma o breaker para o par `(user_id, id_convenio)` — os demais jobs ficam PENDING (não despachados, nada perdido) pelo cooldown de **15 min**. Após o cooldown, UM job-probe é liberado (half-open); se falhar de novo, o breaker re-arma. Máximo 1 tentativa de login por janela — impossível bloquear a conta por metralhadora de retries. `LOGIN_REJEITADO`/`PermanentError`/`FATURA_SEM_CREDENCIAIS` são fatais (attempts=3 impede o `retry_failed_jobs` de ressuscitar). Login bem-sucedido não toca o breaker (o erro antigo perde efeito quando o probe passa).
- **Contrato `LOGIN_REJEITADO` unificado** nos dois contextos Bradesco: `op_autorize/op0_login.py` adota o mesmo prefixo do contexto fature — dispatcher e breaker (`error_message LIKE 'LOGIN_REJEITADO%'`) reconhecem e NÃO retentam; credenciais ausentes também levantam com o prefixo.
- **`core/exceptions.py` (1-bradesco)**: mensagens estáveis usadas pelo dispatcher para classificar fatais — `MfaError` (base: código OTP expira; retry inútil → fatal), `MfaTimeoutError`/`MfaCancelledError`/`MfaMaxCyclesError`, `SessionExpiredError` (escada de recuperação: 1ª → re-login no mesmo driver; 2ª consecutiva → reciclar driver), `LoginFailedError` (fatal SEM retry — repetir a senha errada multiplica tentativas no portal e pode BLOQUEAR a conta; a mensagem original do portal é incluída para o usuário corrigir no frontend).
- **`op_fature/op0_login.py`**: captura de mensagens de erro VISÍVEIS do login Keycloak/portal (seletores `#input-error`, `.alert-error`, `.pf-m-error`, etc., só elementos visíveis, máx. 300 chars) para compor o `LOGIN_REJEITADO`.

### Corrigido (segregação de credenciais por contexto — canário 14/11: manual OK, automatizado rejeitado)
- **`1-bradesco/core/scraper.py` `_extract_credentials_from_dict`**: portais Autorize (Polimed) e Fature (Orizon/Faturi) têm credenciais DISTINTAS — `autorize → login/senha_criptografada`, `fature → login_fat/senha_fat_criptografada` — **sem fallback silencioso entre os pares** (era o bug raiz: senha do Autorize digitada no Faturi → conta bloqueada). CRIPTOGRAFADA tem prioridade sobre plaintext (params de OP19 carregam `senha` = senha da GUIA, não do portal). Validação local por contexto: só atribui quando o par DO CONTEXTO existe — antes `username/password` podiam ser HERANÇA de um load anterior (`server.reload_credentials` com contexto autorize) → login do Faturi recebia a senha do Autorize.

### Corrigido (OP1 Fature — 401 tratado como lista vazia)
- **`1-bradesco/op_fature/op1_consultar_guias.py`**: evidência da auditoria (jobs 20614-20628) — "Authentication failed" era tratado como lista vazia → falsas "Guia não localizada". Agora 401 é `SessionExpiredError` (re-login pela escada do core). Fetch robusto: timeout por request (AbortController), retry transiente, distinção entre "vazio de verdade" e erro. Cascata reg_ans × status_guia (PO 2026-10-21: REG ANS do job + alternativo 421715, prioriza Status_Guia_Id 5).

## [2026-11-06] — Adicionado: OP21 Anexar Arquivos ao Recurso de Glosa (IPASGO)

Ref: `docs/plano_anexos_recurso_glosa_ipasgo.md`

### Adicionado
- **OP21 — `op21_anexar_recurso_glosa`** (upload de PDF por protocolo de recurso de glosa):
  - Fluxo em 3 etapas com o portal NovoWebPlan:
    1. `GET RecursoGlosa/GetAnexos?chaveCapa={protocolo}`: verifica idempotência (se o arquivo já foi anexado).
    2. `POST Upload/SendFile`: multipart com campo `file` que gera o caminho temporário no servidor IIS (`C:\\inetpub\\wwwroot\\...\\Uploads\\Temp\\...`).
    3. `POST RecursoGlosa/SaveFile`: envia payload `{"param": "<base64>"}` onde o base64 codifica `{"NumeroProtocolo":...,"PathFileName":...,"FileName":...}`.
  - Validação pós-salvamento chamando novamente `GetAnexos` para confirmar a inclusão do anexo.
  - Ao contrário da OP19, o anexo de recurso de glosa não exige padrão de senha/guia no nome do arquivo (aceita qualquer `.pdf` válido ≤ 5MB).
- **Refatoração comum (`Local_worker/Worker/6-ipasgo/op/_anexos_common.py`)**:
  - Extração de lógica reutilizável entre OP19 e OP21: detecção de bloqueio (403/429), instabilidade/sessão (401/500), circuit-breaker em memória (3 falhas consecutivas), keepalive de heartbeat, validação de arquivo local e tratamento de cascata.
- **Backend**:
  - `POST /recurso-glosa/lotes/{id}/anexos/analisar`: expande pastas ou arquivos avulsos e valida integridade.
  - `POST /recurso-glosa/lotes/{id}/anexos`: cria jobs da OP21 (rotina 21) associados ao protocolo do lote.
  - `GET /recurso-glosa/lotes/{id}/anexos/status`: consolida status de jobs da OP21 e executa `sync_and_abort_op21_jobs`.
  - `POST /recurso-glosa/lotes/{id}/anexos/reprocessar` e `POST /recurso-glosa/lotes/{id}/anexos/abortar`.
  - Suporte a rotina 21 e `op21_anexar_recurso_glosa` no `create_job` e `is_standalone` (`routes/jobs.py`) e no consumidor (`guias_sync_service.py`).
  - Migration 0119 (`0119_anexar_recurso_glosa.sql`) aplicada no banco (seeds em `worker.integrador_operacoes`, `public.integrador_operacoes` e `public.convenio_operacoes`).
- **Frontend**:
  - Serviço `frontend/src/services/recursoGlosa.js` com métodos de anexos (analisar, criar, status, reprocessar, abortar).
  - Botão **Anexos** na tabela de lotes em `RecursoGlosa.jsx` e modal completo de gerenciamento com duas abas: Monitor de Envios (com live polling de 4s, contadores de status, banner de bloqueio e reprocessamento individual ou em lote) e Enviar Novos Anexos (com textarea de pastas/arquivos, análise e criação dos jobs).
  - Suporte à rotina 21 nas opções de importações manuais (`Importacoes.jsx`).

## [2026-11-05] — Adicionado: OP19 Anexar Arquivo à Guia (Conferência de Faturamento IPASGO)

Ref: `docs/plano_anexos_ipasgo.md`

### Adicionado
- **OP19 — `op19_anexar_arquivo_guia`** (upload de PDF por guia do lote): valida o arquivo local (`.pdf`, ≤5MB, mesmo limite do fluxo de autorização), bootstrap no `ConferenciaFaturamento/Index?protocolo={p}` (helper da OP17) e `POST AnexarArquivoGuia?capaLoteId={protocolo}&numeroGuiaOperadora={guia}` **multipart** (campo `arquivo`, filename original) — **primeiro multipart do WebPlanClient** (retry ×3, refresh de sessão por HTML, HasError; bytes lidos 1× e re-envolvoltos em BytesIO por tentativa). `op_map` += `"19"`.
- **Nomenclatura dos PDFs**: `...<senha11>.pdf` → regex `(?<!\d)(\d{11})\.pdf$` extrai a senha e a **guia = 8 primeiros dígitos** (ex.: `rhaviluizgoncalvesdacruz24768401331.pdf` → senha `24768401331`, guia `24768401`).
- **Backend**: `POST /lotes/{id}/anexos/analisar` (preview com parse + validações: existe, PDF, ≤5MB, guia pertence ao lote, senha↔`base_guias`) e `POST /lotes/{id}/anexos` (**1 job OP19 por arquivo válido**, exige protocolo no lote); validação OP19 no `create_jobs` + `is_standalone`; rotina 19 em `ROTINAS_NAO_IMPORTAVEIS` (resultado informativo — `TemAnexo` volta na próxima OP17).
- **Frontend**: botão **Anexos** (Paperclip) por lote no GestaoLotes quando `requer_protocolo` + modal (textarea de caminhos → Analisar → preview arquivo/senha/guia/motivo → Criar N jobs); campos OP19 nas Importações (protocolo/guia/senha/caminho). `npm run build` OK.
- Migration 0116 (seeds 3 catálogos) aplicada e idempotente; `graphify update .` executado.

### Ops
- Restart do hub para carregar rotas/validações; OP19 sobe por hot-reload na frota.

## [2026-11-04] — Corrigido: cross-talk de config entre integradores (IPASGO quebrado após jobs CAESAN no mesmo worker)

QA: job IPASGO 23655 (OP11) falhava com `cannot import name 'X_LOGIN_USERNAME' from 'config.constants' (...102-caesan\config\constants.py)`. Causa: o purge anti-cache do scraper do 102-caesan deixa o pacote `config` do CAESAN em `sys.modules`; jobs de outros convênios no mesmo processo resolvem `from config.constants import ...` pelo cache errado (o `reload_stale_modules` do IPASGO só recarrega módulos do próprio pacote — não expulsa o estranho).

### Alterado
- **`core/scraper.py` de TODOS os integradores** (`6-ipasgo`, `1-bradesco`, `100-evoluir`, `101-aba_clmf`; o `102-caesan` já tinha): `execute_op` agora purga de `sys.modules` módulos de **qualquer** `Worker/<id>-*` antes de carregar a OP — cada integrador resolve seu próprio `config`/`core` do disco, independente de quem rodou antes no processo. Módulos da raiz do Worker (base_scraper/models) ficam de fora.
- Validado: 5 scrapers compilam; job 23655 reexecutou o fluxo completo da OP11 (login → Facplan → paginação → históricos) sem ImportError. Nenhuma mudança no fluxo CAESAN.

## [2026-11-04] — Corrigido: CAESAN OP1 — conversão ISO→BR de datas em `ctrSpSadt.js` (`26//2/04/1`), serialização segura de `$scope.alerta`, pausas passo a passo no form e consulta BIOS 544/560

Diagnóstico pós-run real (jobs 23646 e 23652) + inspeção de `ctrSpSadt.js`:
1. Em `ctrSpSadt.js`, `gravarGuia()` converte `objVO0481.dtpedido` e `objVO0481.dtprovproc` fatiando ISO `YYYY-MM-DD` (`substring(8,10) + "/" + substring(5,7) + "/" + substring(0,4)`). Quando o scraper forçava `type='text'` e gravava `'04/11/2026'` (`DD/MM/YYYY`) no scope, o próprio `gravarGuia()` fatiava `'04/11/2026'` gerando `'26//2/04/1'` no payload do `coddao: 483`, fazendo o BIOS retornar `codstatus: 200` sem `conteudo` e sem criar guia.
2. Em `ctrSpSadt.js`, `$scope.alerta` é uma `function(codigo, conteudo)` com propriedades `.titulo`/`.mensagem`/`.complemento`. Chamar `JSON.parse(JSON.stringify(s.alerta))` em `_ler_scope_sadt` lançava `SyntaxError: "undefined" is not valid JSON` no Chrome, desabilitando a espera por `objVO0482.descricao` e o gate pré-Gravar.
3. Sem pausas entre o preenchimento do procedimento (`Tabela` → `TUSS` → `Quantidade`), o clique em `Adicionar Procedimento` (que limpa `objVO0482`), o envio do anexo e o clique em `Gravar`, toda a etapa final executava em ~1s.

### Alterado
- **`op1_autorizacao.py` (`_preencher_data_texto` + wrapper `gravarGuia` + interceptor XHR)**: no portal Angular real (`ctrSpSadt`), opera com `type='date'` e armazena `YYYY-MM-DD` (`'2026-11-04'`) no DOM e em `objVO0481.dtpedido`/`dtprovproc` (exibido como `04/11/2026` na tela), para que `gravarGuia()` produza `'04/11/2026'` no payload `coddao: 483`; além disso, o wrapper de `gravarGuia` e o interceptor de `XMLHttpRequest.prototype.send` blindam `dtpedido`/`dtprovproc` em `DD/MM/YYYY` antes do envio.
- **`op1_autorizacao.py` (`_ler_scope_sadt`)**: serialização segura via helper `clone(x)` em JS (tratando `undefined` e funções) e extração explícita de `s.alerta.titulo`, `s.alerta.mensagem` e `s.alerta.complemento`, eliminando o erro `"undefined" is not valid JSON`.
- **`op1_autorizacao.py` (Preenchimento passo a passo com pausas e validação `[PASSO 1/12]`..`[PASSO 12/12]`)**: aguarda listas iniciais do BIOS (`lstCarSolicitacao`, `lstTipoAtendimento`, `procTuss`, `objVO0306`), valida cada item com pausa (`PAUSA_PASSO_FORM = 0.8s`), aguarda resolução de `buscarProcedimentoTussCodigo()` (`coddao: 526` → `objVO0482.descricao`), mantém `PAUSA_PRE_INCLUIR_ITEM = 2.0s` com os campos de procedimento preenchidos na tela antes de clicar em `Adicionar Procedimento`, `PAUSA_POS_INCLUIR_ITEM = 2.5s` após incluir na tabela, `PAUSA_POS_ANEXO = 2.5s` após converter o PDF em base64 e `PAUSA_PRE_GRAVAR_PADRAO = 2.0s` antes de clicar em `Gravar`.
- **`op1_autorizacao.py` (`_descobrir_numero_na_consulta`)**: consulta determinística ao webservice BIOS (`coddao: 544` Solicitações Pendentes e `coddao: 560` Solicitações Autorizadas) filtrando por `codassociado == carteira` e `dtpedido == data_solicitacao` para recuperar `sequencia` imediatamente caso o modal `#alerta` não exiba o número, além do fallback em nova aba aguardando `#loading`.
- **`config/constants.py`, `op1_autorizacao.md`, `scratch/mock_caesan/simulate_op1.py`**: constantes `REGEX_DATA_ISO`, `PAUSA_PASSO_FORM`, `PAUSA_PRE_INCLUIR_ITEM`, `PAUSA_POS_INCLUIR_ITEM`, `PAUSA_POS_ANEXO`, `PAUSA_PRE_GRAVAR_PADRAO`, `BIOS_WS_CODDAO_PENDENTES`, `BIOS_WS_CODDAO_AUTORIZADAS`.

## [2026-11-04] — Corrigido: CAESAN OP1 — fluxo completo validado em produção (Gravar + webhook OK); captura do nº e robustez Angular

Execução real (job 23647): data digitada, 5 selects por value Angular, beneficiário validado, profissional selecionado (retry), tabela, **documento RC anexado, Gravar acionado, job success + webhook processado**. Ajustes finais pós-run:

### Alterado
- **`_preencher_data_texto`**: neutraliza o **flip de tipo do portal** — `onfocus="(this.type='date')"` converte o campo em date nativo ao focar e o `send_keys` do Selenium bate em `setSelectionRange`; remove o handler/onfocus, garante `type=text`, digita+TAB; fallbacks JS se o teclado for recusado.
- **Validação do beneficiário**: lê a **classe Angular** do campo carteira (`user-success`/`user-error`/valor — a validação real é `ng-blur buscacarencia`, AJAX) em vez do `value` do hidden (Angular não o reflete); sem sinal em 15s → WARN e segue (o `ng-disabled` do Gravar arbitra).
- **Pós-Gravar**: modal de erro `#alertafalha` (visível + com texto) → `PermanentError` com a mensagem do portal; captura do nº espera 30s e varre `#alerta` (p oficial → h4.modal-title → qualquer p → container) + **evidência quando o nº não vem** (estado do portal no momento).
- **`_clicar_com_retry`** + re-localização da linha do profissional: retry contra `stale element` (Angular re-renderiza entre localizar e clicar — derrubou um ciclo inteiro no run real).
- **Evidência em qualquer exceção** inesperada do fluxo do form (wrapper no `run` → `_executar_fluxo_form`).

## [2026-11-03] — Corrigido: CAESAN OP1 — mapeamento oficial por ng-model/values reais (extraído do HTML do portal) + purge de config cacheada no worker

Fechamento do ciclo de QA: a evidência capturada pela própria OP (screenshot/HTML em `debug/`) revelou o portal real — form **AngularJS** (`ng-model`/`ng-click` estáveis), datas em `input[type=text]` (send_keys+TAB), selects com values `string:N` (caráter `string:1`=Eletivo, tipo atendimento `string:03`=Outras Terapias, consulta `string:4`, recém-nato `string:0`, acidente `string:9`, tabela `string:22`/`string:00`), modal de profissional **bootstrap sem iframe** com botão de busca próprio (`buscaProfissionais()`) e seleção confirmável pelo preenchimento de `objVO0406.nome`; validação da carteira visível no hidden `usuario.nombeneficiario`; Incluir/Gravar `ng-disabled` até o form validar. Os erros `setSelectionRange` originais eram os xpaths absolutos resolvendo inputs date de OUTROS pontos da página (banner pós-login desloca os divs).

### Alterado
- **`config/constants.py`**: localizadores `X_*_NG` (ng-model/ng-click de cada campo, candidatos primários) + `VAL_*`/`TABELA_VALUE` com os values reais das options; absolutos históricos mantidos como fallback. Removida a camada de âncoras/templates por texto (suplantada pelo mapeamento exato).
- **`op1_autorizacao.py`** reescrito sobre o mapeamento real: datas via send_keys+TAB (JS apenas se o campo for date nativo), todos os selects **por value Angular** com log do texto escolhido, ordem fiel ao fluxo manual (caráter → carteira → demais selects), validação do beneficiário via `usuario.nombeneficiario` (vazio após 10s = `PermanentError` com evidência), profissional com ENTER + clique no botão `buscaProfissionais()` + clique na linha (fallback: botão interno) + confirmação por `objVO0406.nome`, Incluir/Gravar com espera de habilitação (`ng-disabled`) e erro claro + evidência se o portal rejeitar o item/form.
- **`core/scraper.py`**: `execute_op` agora **purga de `sys.modules`** os módulos do pacote do integrador antes de recarregar a OP — sem isso, `config.constants` cacheado no worker longevo servia versão antiga às OPs recarregadas (causa do `cannot import name 'FORM_ANCHOR_CANDIDATOS'` com o arquivo já correto no disco).
- **`scratch/mock_caesan/`**: mock reescrito espelhando o portal real (attrs Angular, values `string:N`, modal bootstrap com busca por botão, botões habilitando conforme o form valida). **19/19 asserções × 2 variantes (com/sem banner) passam**, incluindo número da guia 892706 no `#alerta`.

## [2026-11-03] — Corrigido: CAESAN OP1 — âncora do form com candidatos em cascata (âncora estrita não casava no portal real)

QA real: job abria o SP-SADT (URL correta) e ficava 45s em silêncio no loop de abertura — a âncora semântica `//form[.//option[normalize-space()='Eletivo']]` não casava no portal. O mapeamento original nunca verificou o TEXTO da option (usava option[2] por índice): NBSP/caixa diferente no portal real derrubam a âncora estrita.

### Alterado
- **`config/constants.py`**: `FORM_ANCHOR_CANDIDATOS` em cascata — (1) option 'Eletivo' exata; (2) select contendo 'eletivo' **case-insensitive via translate()** (tolera `ELETIVO&nbsp;`); (3) form contendo `input[type='date']`. Campos viram **templates** (`TMPL_*` com `%s` = âncora) expandidos por candidato em runtime.
- **`op1_autorizacao.py`**: `_expandir_candidatos()` (template × âncoras + absolutos legados) usado em todos os `_localizar`/seleção por ordem; `_abrir_form_sadt` procura **todas** as âncoras nos frames e grava **screenshot+HTML+estrutura já na 1ª tentativa frustrada** (antes só após as 3 — perdia o ciclo inteiro sem evidência); `_dump_form_estrutura` tenta todas as âncoras; `_switch_para_frame_com_elemento` aceita lista de xpaths.
- **Simulação** (`scratch/mock_caesan/`): 3ª variante do mock com option `ELETIVO&nbsp;` (reproduz a âncora estrita falhando). **14/14 asserções × 3 variantes passam.**

## [2026-11-03] — Corrigido: CAESAN OP1 — localização semântica de campos (fim dos xpaths absolutos) + simulação Selenium com mock do portal

QA real persistia: attempt 1 falhava ~130ms após carregar o form no `setSelectionRange`; attempts 2/3 (mesma sessão) passavam pelas datas e pelo profissional e morriam na 2ª data. Causa raiz: **os xpaths absolutos `/html/body/div[5]/...` resolvem elementos diferentes conforme o estado da página** (banner pós-login/notificações inserem wrappers e deslocam os índices dos divs) — o mesmo xpath apontava ora pro campo certo, ora pra um date errado.

### Alterado
- **`config/constants.py`**: âncora semântica `X_FORM_SP_SADT` (form que contém a option "Eletivo") + localizadores semânticos por campo (1º/2º `input[type=date]`, 1º input de texto, textarea único, `input[type=file]`, selects por texto de option, botões por texto/data-target); absolutos históricos mantidos como fallback.
- **`op1_autorizacao.py`**:
  - `_localizar(candidatos, kind)`: testa candidatos (semântico → absoluto) **validando tag+tipo antes de devolver** — xpath que apontou pro elemento errado é rejeitado na localização, não no `send_keys`; sem match → `PermanentError` + `Estrutura do formulário` no log + **screenshot/HTML em `102-caesan/debug/`** (`_evidencia_falha`);
  - `_selects_por_ordem`: tipo consulta/recém-nato/indicação de acidente pela ordem estável de selects **dentro do form** (3º/4º/5º), não por div absoluto;
  - `_selecionar_tabela`/`_selecionar_profissional`/passos 2–11 do `run()` migram para `_localizar`+`_digitar`;
  - correção da validação de botões: `<button type="button">` tem type DOM "button" (não é type de input) — validação antiga rejeitava botões válidos.
- **`scratch/mock_caesan/`**: mock do portal SP-SADT (banner opcional, profissional em iframe com busca por ENTER, `#alerta` na estrutura do xpath oficial) + `simulate_op1.py` — roda a OP1 real (importlib) com Chrome headless contra 2 variantes: **com banner (reproduz o bug dos absolutos) e sem banner. Resultado: 14/14 asserções × 2 variantes** (datas ISO, selects, carteira, profissional, secretaria, justificativa, tabela por texto, código, qtde, Gravar e captura nº 892706).

## [2026-11-03] — Corrigido: CAESAN OP1 — ENTER na busca do profissional, iframes e carregamento lento do SP-SADT

Feedback da operação (QA real): (a) a **tabela de resultados do profissional fica em iframe** — sem gestão de contexto do driver a linha não é localizada de forma confiável e o frame/modal aberto sobre o formulário quebra as divs seguintes; (b) **faltava ENTER** após digitar o nome — sem ele o portal não lista resultados e todo o fluxo seguinte desaba; (c) job individual ainda falhava após o clique no menu SADT **antes do envio da data** — carregamento lento da página contra wait de 20s só-presença.

### Alterado
- **`op1_autorizacao.py`**:
  - `_abrir_form_sadt`: abre o SP-SADT com retry 3× (readyState + aguarda o campo até 45s **procurando em qualquer iframe** via `_switch_para_frame_com_elemento`; redirect ao login → nova tentativa com relogin);
  - `_selecionar_profissional`: **ENTER após digitar o nome** (nos 2 ciclos de busca); linha procurada no contexto atual **e nos iframes** (`_linhas_profissional_em_frames`); após o clique **volta ao contexto do formulário** (`default_content` + re-localiza o form) antes de seguir e confirma que o modal/frame fechou;
  - `_capturar_numero_solicitacao`: bloco `#alerta` procurado em qualquer iframe antes dos fallbacks.

### Hotfix
- `LONG_TIMEOUT` usado pelo `_abrir_form_sadt` não estava no bloco de imports → `NameError` imediato no primeiro attempt ("falha logo após login, antes do envio da data" nos jobs de 01:56–01:58). Adicionado ao import de `config.constants` + verificação estática de nomes indefinidos no módulo (AST), já que `py_compile` não cobre NameError de runtime.

## [2026-11-03] — Corrigido: CAESAN OP1 — robustez pós-QA (2ª data travando, modal do profissional, selects por posição)

QA real: login OK, formulário carregava e a 1ª data ia; após selecionar o profissional o job falhava ~170ms depois com `setSelectionRange ... type ('date')` — algum xpath da 2ª metade do form (data_atendimento/secretaria, divs 10/11) está apontando para o campo nativo de data errado (mesmo padrão do desalinhamento div[13]→div[16] já documentado). Intermitência adicional no modal do profissional e `invalid session id`/login recusado com 2 jobs em paralelo (portas distintas, mesma conta).

### Alterado
- **`op1_autorizacao.py`**:
  - `_tipo_efetivo`: tipo do input lido da **propriedade DOM** (autoritativa) com fallback ao atributo;
  - `_preencher_campo_texto`: guarda de tipo em carteira/secretaria/justificativa/código/quantidade — se o campo virou date/checkbox/etc., **falha rápido com diagnóstico e dump da estrutura do formulário no log** (novo `_dump_form_estrutura`, enumera div/type/id/name/options de cada campo) em vez de escrever valor em campo errado;
  - `_selecionar_profissional`: retry 3× (reabre modal, redigita — busca pode perder teclas — re-clica linha válida) e confirma que o modal fechou após o clique antes de seguir;
  - `_selecionar_tabela`: opção escolhida por **texto** ("Convencionais"/"Especiais"), índice mapeado só como fallback — imune a deslocamento de divs;
  - data_solicitacao/data_atendimento seguem `_preencher_campo_data` (JS quando type=date), agora com detecção via propriedade.
- Doc do fluxo atualizada (passos 5 e 8 + tabela de erros).

### Operacional
- 2 jobs do mesmo convênio/tenant em servidores genéricos distintos abrem 2 Chrome com a mesma conta no portal (sessão invalida sessão: login recusado/invalid session id). Para testes de carga do CAESAN, afinar o convênio 16 a um único servidor do dispatcher (formato `porta:convenio` no `server_urls`).

## [2026-11-03] — Corrigido: CAESAN OP1 — campos de data `<input type="date">` travavam o preenchimento

QA com upload de teste real: login OK, formulário SP-SADT carregava e o job falhava 3× no passo da data com `element not interactable: setSelectionRange ... type ('date') does not support selection` (Chrome não aceita `clear()`/`send_keys()` em input de data nativo).

### Alterado
- **`op1_autorizacao.py`**: novo helper `_preencher_campo_data` — se `type=date`, seta o valor via setter nativo de `HTMLInputElement` em JS (formato ISO) + eventos `input`/`change` + `blur`; se `type=text` (fluxo antigo), mantém `clear()`/`send_keys` + TAB. Aplicado em data_solicitacao (passo 2) e data_atendimento (passo 6).
- Doc do fluxo atualizada (passos 2 e 6).

## [2026-11-03] — Corrigido: CAESAN OP1 — captura oficial do nº da guia no pós-Gravar

Resolve a pendência do release 2026-08-28 (xpath do frame de confirmação enviado pela operação).

### Alterado
- **`Local_worker/Worker/102-caesan/`**: `constants.py` ganha `X_RESULT_NUMERO_OFICIAL = '//*[@id="alerta"]/div/div/div[2]/p'` (bloco de confirmação do portal: "Guia gravada com sucesso - número da guia: 892706") como primeiro item dos candidatos; `op1_autorizacao.py` espera até 20s pelo elemento oficial antes dos fallbacks (candidatos + alert nativo, que movo para o fim como proteção contra alert bloqueante). `numero_solicitacao: null` passa a ser exceção, não regra — sem captura o job segue com status `submetido` (fallback OP2, inalterado).
- Doc do fluxo (`Local_worker/docs/fluxos/102-caesan/op1_autorizacao.md`) atualizada; pendência removida.

## [2026-11-03] — Adicionado: OPs 17/18 Conferência de Faturamento IPASGO (novo modal do portal) + inativação das OP6/OP7

Ref: `docs/plano_conferencia_faturamento_ipasgo.md`

### Adicionado
- **OP17 — Importar Faturáveis** (`op17_importar_conferencia.py`): bootstrap em `ConferenciaFaturamento/Index?protocolo={p}` + fechamento de notificações (helper OP11) → `GET ObterProcedimentos?protocolo={p}&_={ms}` (cache-buster; tolerante a paginação futura) → normaliza 1 linha por item (guia + senha + beneficiário + `detalheId=IdServico`, `CodigoItem`, `ValorOriginal`, `DataProcedimento` via `/Date()/`, letra A/P/R). **Item sem DataProcedimento → status 'I' (Inapto)**. Confere `Capa.NumeroLote` com o `numero_lote` do job.
- **OP18 — Confirmar Item/Data** (`op18_conferir_faturamento.py`): por item envia `POST ConferirItem` (status Aceito/Recusado/Pendente; aceita também 67/82/78 legados) **e** `POST EditarDataRealizacao` (data dd/MM/yyyy, `codigoPrestador` SEM DV) na mesma operação; unitário ou batch (conciliação); retorno no shape da OP7 (`itens_sucesso/itens_erro`); delay 0.5s/item.
- **WebPlanClient**: `get_conferencia_procedimentos`, `post_conferir_item`, `post_editar_data_realizacao` (retry ×3, sessão expirada por HTML + refresh, HasError). `op_map` += 17/18.
- **Consumo** (`services/faturamento_conferencia_service.py`): OP17 faz upsert por `detalheId` em chunks 900 com letra **+ espelho no Integer legado** (A→67, P→78, R→82, I→NULL), grava `protocolo`/`numero_lote` no lote, desvincula agendamentos em mudança de data/status (mesma regra OP6) e reagenda conciliação; OP18 aplica `itens_sucesso` (letra+int+data).
- **Rewiring**: `rotina_sync="17"` + `requer_protocolo` no form-config do IPASGO; `PUT /lotes/itens/{id}` cria job **18** (bloqueia Inapto e lote sem protocolo com 400 claro); **6 blocos de conciliação** migrados para job 18 (67→Aceito, 82→Recusado, 78→Pendente) com espelho de letra; chain `13_poll` cria job **17** (propaga `Protocolo` se o LoadLotes expuser, senão usa `lotes_convenio.protocolo`); validações no `create_jobs`; `PUT /lotes/{id}/protocolo` novo.
- **Frontend GestaoLotes**: coluna **Protocolo** inline (só quando `requer_protocolo`), Sincronizar exige protocolo e envia `{protocolo, numero_lote, id_lote_interno, codigoPrestador}`; badges priorizam a letra (**A**ceito/**P**endente/**R**ecusado/**I**napto cinza não clicável) com fallback 67/78/82; filtro + CSV com Inapto; ConferirTodos e envio pulam Inaptos; textos OP7→OP18.
- **Frontend Importações — campos de parâmetros das OPs novas**: formulários para **OP17** (Protocolo* + nº lote opcional; lote interno resolvido automaticamente pelo protocolo), **OP18** (Protocolo* + IdServico* + status select Aceito/Recusado/Pendente + data), **OP10** (Protocolo* + resolução do lote) e **OP16** (Protocolo* + JSON de serviços, uso avançado — fluxo padrão segue na tela Recurso de Glosa); `isStandalone` atualizado (10/16/17/18 sem seleção de carteirinha; 6/7 removidas).

### Inativado
- **OP6/OP7** (endpoints `LoadDetalhes`/`ModificarDetalhe` substituídos pelo portal): `ativo=FALSE` nos 2 `integrador_operacoes`, removidas do seletor `convenio_operacoes` e do `is_standalone` do `create_jobs` (jobs novos não podem mais ser criados). Arquivos e branches de consumer legados **mantidos** (retrocompat de leitura).

### Banco de dados
| Migration | Conteúdo |
|---|---|
| 0115 | `faturamento_lotes.status_conferencia TEXT` (A/P/R/I espelhada no Integer) · seeds OP17/OP18 nos 3 catálogos · inativação OP6/OP7. Apply: `backend/scripts/apply_migration_0115.py` (aplicada e idempotente) |

### Ops
- Restart do hub (uvicorn) para carregar rotas/services; OPs novas sobem por hot-reload na frota.

### QA
- OPs carregam via importlib; asserts com dados reais do anexo (IdServico 95681242→'I' sem data, `/Date()/`→date, 67→Aceito, prestador "01889-2"→"01889"); zero `rotina="7"` restante; `npm run build` OK. **Pendente homologação** (lote 100557/protocolo 899116): ver checklist do plano — inclui premissa dos status 'Recusado'/'Pendente' no ConferirItem e comportamento do chain 13_poll sem protocolo no LoadLotes.

## [2026-11-02] — Adicionado: Recurso de Glosa IPASGO (OP10 importação + OP16 envio de justificativas + tela Faturamento)

Ref: `docs/plano_recurso_glosa_ipasgo.md` (plano aprovado, tasks T1–T9 e checklist QA)

### Adicionado
- **OP10 — Importar Recurso de Glosa** (`op10_recurso_glosa.py`, stub implementado): bootstrap em `GuiasTISS/RecursoGlosa` com fechamento de notificações (reuso do helper da OP11, padrão OP15), `GET /RecursoGlosa/Carregar?id={protocolo}` para validar a capa e ler `Servicos.NumeroDePaginas`, loop `GET /RecursoGlosa/PesquisarServicosLote?idCapa={protocolo}&pagina=N&apenasRecursando=false&apenasSemJustificativa=false` (total de páginas re-sincronizado a cada resposta, delay 0.3s), normalização (guia sem zeros à esquerda — `024533543`→`24533543`; `CodigoAmb` sem `.`/`-` — `5.00.01.22-1`→`50001221`) e envelope `{protocolo, id_lote_interno, numero_paginas, itens[]}`.
- **OP16 — Enviar Justificativas** (`op16_enviar_recurso_glosa.py`, nova; `op_map` += `"16"`): `POST /RecursoGlosa/SalvarDigitacaoParcialmente` em chunks de 200 serviços (`{"Capa":N,"Servicos":[{Chave,ChaveUtServ,QuantidadeGlosada,ValorRecurso,Justificativa}],"PesquisarRecursosSalvos":false}`); `valor_recurso` nulo → `valor_unitario_glosado × quantidade_glosada` (130×1=130, inteiro quando redondo); encadeia a OP10 pós-envio (falha não derruba o job, padrão OP15→OP11).
- **WebPlanClient**: métodos `get_recurso_glosa_capa`, `get_recurso_glosa_servicos`, `post_salvar_digitacao_parcialmente` com helper `_recurso_glosa_request` (retry ×3, sessão expirada por Content-Type HTML + refresh de cookies, unwrap de JSON duplo, `HasError`).
- **Consumo no hub** (`services/recurso_glosa_service.py`, hooks no `guias_sync_service._process_single_job`): OP10 faz upsert por `(id_lote, chave)` resolvendo `carteirinha_id` (por `codigo_beneficiario`, fallback sem o dígito verificador), `base_guia_id` (guia+procedimento, fallback guia) e `id_faturamento_lote` (lote+guia+procedimento — dá o filtro por data via `dataRealizacao`); re-importações preservam justificativa/status/data_envio do usuário. OP16 marca `Enviado`+`data_envio` e reaproveita a OP10 encadeada.
- **API `/api/recurso-glosa/*`** (`routes/recurso_glosa.py`, 9 rotas): lotes do IPASGO com agregados, gravação de protocolo, itens com filtros server-side (guia/paciente/data/status, paginação limit/skip), aplicação de justificativa em massa (1 request para N itens ou todos do lote), CRUD de justificativas (padrão `motivos_faltas`) e `POST /lotes/{id}/enviar` que monta os `servicos` do banco e cria o job da OP16 com credenciais injetadas (padrão fluxo standalone do `POST /jobs/`).
- **Jobs**: validações de params OP10 (exige `protocolo`+`id_lote_interno`) e OP16 (exige `protocolo`+`servicos`) no `create_jobs`; rotinas adicionadas à lista `is_standalone` do IPASGO (job sem carteirinha).
- **Frontend**: submenu **"Recurso de Glosa"** ao final de Faturamento (após Protocolo SADT) + rota `/faturamento/recurso-glosa` + página `RecursoGlosa.jsx` (tabela de lotes com protocolo inline e agregados, botão Importar → job OP10, modal de itens com KPIs/filtros/paginação/seleção, submodal de justificativas com cadastro novo e "aplicar aos selecionados / a todos", botão Enviar Recurso → job OP16) + `services/recursoGlosaApi`. Polling de 15s por ~6min após importação/envio.

### Banco de dados
| Migration | Conteúdo |
|---|---|
| 0114 | `lotes_convenio.protocolo` (TEXT) · `justificativas_glosa` (catálogo por tenant) · `recurso_glosa_itens` (itens por lote+chave, FKs p/ carteirinhas/base_guias/faturamento_lotes/justificativas, status Pendente→Justificativa Definida→Enviado) · seeds OP10/OP16 nos 3 catálogos. Apply: `backend/scripts/apply_migration_0114.py` (aplicada e idempotente) |

### Ops
- OPs e `core/` sobem por hot-reload (sem restart dos slots); reiniciar o uvicorn do hub para carregar rotas/models; frontend redeploy normal.

### QA
- Sintaxe/imports validados (py_compile + carga das OPs via importlib como o worker faz; parser JSX nos arquivos frontend). Asserts com dados reais do usuário: guia `024887878`→`24887878`, `0.00.11.19-3`→`00011193`, payload OP16 com ValorRecurso 130. **Pendente: E2E com portal real** (protocolo 895854: 120 págs/2.393 itens) conforme checklist do plano.

### Corrigido (2026-11-02, pós job 23632)
- **Itens não apareciam no lote apesar do job success** (job 23632: OP10 trouxe 2.393 itens, hub inseriu 0): o dispatcher/server envelopa o retorno das OPs como `{status, data, job_id}` e o consumer lia `itens` na raiz. `recurso_glosa_service` ganhou `_desempacotar_resultado` (unwrap de `data` para OP10 e OP16, tolerante ao retorno cru); incrementos de `synced_counts` robustos a dict não inicializado; script `backend/scripts/reprocessar_recurso_glosa.py <job_id>` (idempotente) reprocessou o 23632 — 2.393 itens no lote 193, com 2.240 carteirinhas, 2.393 base_guias e 2.393 faturamentos resolvidos, guias sem zeros à esquerda e códigos AMB normalizados. **Ops: reiniciar o hub para o processo em memória carregar o consumer corrigido.**

## [2026-10-23] — Corrigido: incidente do upload Fature (backend congelado, MFA pendurado, frontend sem dados) — esgotamento das conexões do Postgres

### Incidente (causa-raiz em cadeia)
1. `POST /jobs/import/fature-batch` era `async def` e executava pandas + `requests.post` (timeout até 300s) **direto no event loop** → o hub inteiro congelava durante o lote (polls, MFA e heartbeats pendurados).
2. Com o loop bloqueado, requisições síncronas executavam mas não finalizavam o ciclo de dependência → sessões SQLAlchemy ficavam abertas com transação iniciada.
3. O `POST /api/v1/jobs/batch` da ponte fazia 3–4 SELECTs **por job** no Supabase (validação de catálogo + `id_integrador`) → ~5k round-trips WAN para lotes de 1.4k guias = minutos de processamento.
4. As sessões presas acumularam **16 conexões `idle in transaction`** no Postgres (max_connections=60) → o Supavisor ficou sem slot de servidor → toda conexão nova caía com `SSL connection has been closed unexpectedly` (hub, ponte e frota) → **frontend sem dado algum**; jobs do lote ficaram `pending` (worker logou no portal mas não conseguia claimar/gravar).
5. A rede local até o pooler (endereços NAT64 `64:ff9b::`) mostrou-se instável nos probes; o caminho **direto** `db.<ref>.supabase.co:5432` (IPv6 nativo) estava 6/6 estável.

### Corrigido
- **Hub `routes/jobs.py`**: corpo do `fature-batch` e do `caesan-autorizacoes` extraído para funções síncronas executadas via `run_in_threadpool` — o event loop nunca mais bloqueia durante importações.
- **Ponte `backend_worker/routes/jobs.py`**: batch pré-valida o catálogo 1x por par (convênio, rotina) e resolve `id_integrador` 1x por convênio (de ~5k para ~4 queries por lote; minutos → segundos). `_create_job_db` aceita os resultados pré-resolvidos (endpoint de job único inalterado).
- **Frontend**: axios com `timeout: 30s` default (fim das promises penduradas; uploads de planilha com override 300s); `MfaWatcher` com mensagens amigáveis para timeout/sem conexão e catch no cancelar — o modal de MFA nunca mais trava sem feedback.
- **Hub `routes/workers.py`**: heartbeat com retry único (rollback + reexecução) em `OperationalError` — absorve drops transientes de conexão.
- **Reclaim de jobs órfãos no hub** (`services/cleanup_service.reclaim_orphaned_processing_jobs`, no `run_cleanup_loop` a cada 10min): job `processing` sem update há >30min **E** slot sem heartbeat há >10min → volta para `pending` (ou `error` se esgotou tentativas), lock limpo e Log `WARNING`. Incidente: frota morta deixava jobs "processando" para sempre — o `recover_stuck_jobs` do dispatcher (180min) só roda com a frota viva; o hub, que recebe os heartbeats, é quem detecta o slot morto. Worker vivo → job intocado (jobs longos renovam `updated_at` em chunks). Env: `RECLAIM_STALE_MINUTES`/`RECLAIM_HEARTBEAT_FRESH_MINUTES`.
- **Hub `database.py`**: reescrita de porta 5432→6543 restrita a URLs do pooler (URLs diretas são honradas como estão); `NullPool` → `QueuePool` (5+10, `pre_ping`, `recycle=300`) — acabou o handshake novo por request (~600ms cada na rede local) e conexões mortas são descartadas antes do uso.
- **`.env` locais** (backend, backend_worker, Local_worker): `DATABASE_URL` apontando para a conexão **direta** `db.ourddwzetcbdjnbvamgj.supabase.co:5432` (linha do pooler preservada como fallback comentado). Deploys no Render seguem no pooler — nada muda em produção.
- **Postgres (execução única)**: terminados os 16 backends `idle in transaction` vazados (orçamento liberado na hora); `ALTER ROLE postgres SET idle_in_transaction_session_timeout = '10min'` como guardrail contra novos vazamentos.

### Ops
- **Reiniciar hub + backend_worker + Local_worker** para carregar código e `.env` novos. Os ~1.4k jobs `pending` do Fature drenam normalmente pela frota; os 3 jobs `error` sem mensagem do período da pane podem ser retentados pela UI.
- Validação: 191/191 testes do backend; engine novo 6/6 OK (~140ms por query pooled); zero `idle in transaction` após limpeza; guardrail confirmado em sessão nova.

## [2026-10-21] — Adicionado: MFA interativo Bradesco/Faturi + OP1 Fature com cascata reg_ans×status + recuperação de sessão

Ref: `docs/plano_mfa_bradesco.md` (FASES A/B/C aprovadas nesta onda) · auditoria dos jobs 20614–20628

### Adicionado
- **MFA interativo no login do Faturi** (código com validade de 24h no servidor — 1x/dia/usuário): o `op0_login` fature detecta a tela de código (`#code` + `//*[@id="kc-form-buttons"]/input`, seletores do PO) após o `kc-login`, solicita o código ao **dono do job** via colunas `mfa_*` em `worker.jobs` (o Postgres é o canal — o hub no Render não alcança a frota), e consome a resposta com `UPDATE...RETURNING` atômico (código apagado após o uso, jamais logado/exposto). Timeout de **300s por ciclo**, máx. **2 ciclos** (código rejeitado → novo pedido); `MFA_TIMEOUT`/`MFA_CANCELLED`/`MFA_MAX_CYCLES` são **fatais** no dispatcher e no retry interno do scraper (código OTP não reaproveita).
- **Hub MFA** (`routes/jobs.py`): `POST /jobs/{id}/mfa/required` (worker→hub, best-effort) · `POST /jobs/{id}/mfa` e `/mfa/cancel` (JWT do dono — outro tenant recebe 404) · `GET /jobs/{id}/mfa` (poll do estado, sem código) · `GET /jobs/mfa/pending` (pendências do tenant — base do watcher global).
- **Frontend**: `MfaWatcher` montado no `MainLayout` + `useMfaWatch` (poll 3s) + `MfaCodeModal` (countdown mm:ss até `expires_at`, input 4–8 dígitos, aviso de 2º ciclo, cancelar/confirmar) — abre em **qualquer tela**, cobrindo lotes da Importações e jobs individuais mesmo se o usuário navegar.
- **OP1 Fature com cascata** (PO): para cada **reg_ans** (o do job e o alternativo `421715` — Bradesco Nacional/Saúde), tenta `GetGuiasLote` com cada **Status_Guia_Id** `[5, 101, 102, 103, 4, 3, 403]` (prioriza 5); pré-passo `StatusGuia=199` mantido; log por request `[FATURE] reg_ans=X status_guia=Y → HTTP N → 412ms → N item(ns)`; saída preserva `guia/status_guia/descricao` e acrescenta `reg_ans/status_guia_id/tentativas/duracao_ms`.
- **Timeouts em camadas no fetch JS**: `AbortController` de 20s dentro do navegador (o callback sempre responde com status classificável) + `driver.set_script_timeout(30)` explícito (antes dependia do default do chromedriver); retry de 1 por request em erro transiente (rede/429/5xx) com backoff 2s; throttle de 0,5s entre requests. Constantes em `1-bradesco/config/constants.py` (bloco `FATURE_*`).

### Corrigido
- **Falsas "Guia não localizada" por sessão expirada** (causa-raiz confirmada na auditoria dos jobs 20614–20628: logs `Raw Resposta: Authentication failed` nas 3 chamadas — o corpo de erro era tratado como lista vazia): agora HTTP 401/403 do GetGuiasLote levanta `SessionExpiredError` e **nunca** marca a guia como não localizada.
- **Escada de recuperação de sessão** (`1-bradesco/core/scraper.py`): 1ª queda → re-login no mesmo driver (mecanismo existente do retry); 2ª queda consecutiva → **recicla o driver** (`quit()` SEM logoff — nunca clicamos em "sair" — e novo Chrome pelo pool) e re-login em estado limpo (passando pelo fluxo MFA se devido); esgotada a escada → job `error` com mensagem clara. `core/exceptions.py` novo (`MfaError` base + `SessionExpiredError`).
- **Política de resultado**: "Guia não localizada" só é declarada quando TODAS as respostas da cascata foram HTTP 200 vazias; falha de transporte sem resposta conclusiva → erro re-tentável.
- **Incidente job 20652 — op0_login executado 2x → loop de erro**: com `need_login`, o `process_job` rodava `self.login()` (op0 completo, com MFA) e em seguida `execute_op()` executava **o mesmo op0_login de novo** — a 2ª visita ao portal já autenticado explodia no timeout do `#username` (o form não aparece logado), queimava as 3 tentativas e o dispatcher re-despachava em loop. Corrigido: quando a rotina já é `op0_login`, o scraper não chama `self.login()` (o op é auto-suficiente); rotinas normais seguem login → operação. Bônus: `op0_login` fature agora **tolera sessão já ativa** — se após clicar Faturi o `#username` não aparece e a URL está na área do prestador, registra "sessão já ativa" e conclui com sucesso (equivalente à checagem de `Sair` do Autorize). Fluxo MFA end-to-end validado em produção pelo job 20652 (código recebido → preenchido → validado pelo portal → login concluído).
- **Job de login sem carteirinha** (incidente do PO): a criação de job individual exigia carteirinha (validação do frontend) e o backend não aceitava login do Bradesco como standalone. Agora rotinas `0`/`op0_login`/`0_fature` do convênio 1 criam job sem carteirinha (com credenciais e affinity injetadas) e a tela Importações oferece **"🔐 Login — Faturi (MFA)"** e "Login — Autorize" no select de rotinas.
- **Incidentes 20646/20649 — código MFA consumido mas nunca entregue ao loop**: o consumo fazia `UPDATE ... SET mfa_code = NULL ... RETURNING mfa_code` — no Postgres o `RETURNING` de um UPDATE devolve o valor **pós-update**, ou seja **NULL sempre** (o próprio statement apagou a coluna). O UPDATE aplicava (`mfa_consumed_at` gravado, código já apagado) mas `if row and row[0]` falhava em 100% dos casos → o loop seguia sem código → `MFA_TIMEOUT`. Corrigido: o consumo agora apenas **marca** `mfa_consumed_at` (atômico com `AND mfa_consumed_at IS NULL` — consumidor único; `RETURNING mfa_code` devolve o código íntegro) e o código é apagado depois pelo `limpar_estado` ao concluir o login. Ajuste no hub: `mfa_estado` dá precedência a `done` (consumed) sobre `provided` (código ainda presente durante o trânsito). Validado contra o banco real: código retornado íntegro + 2ª execução sem casar (idempotente).
- **Incidente job 20646 — erro engolido como success vazio**: `scraper.process_job` gravava `execution.status="error"` mas retornava lista vazia, e o `server.py` envelopava qualquer lista como `{"status":"success"}` — `MFA_TIMEOUT` terminou em job success com `data: []` (qualquer OP com erro que retornava `[]` sofria disso). Agora `process_job` levanta `ValueError` quando a execução terminou em erro, o server devolve `status=error` e o dispatcher marca o job (aplicando a regra fatal de `MFA_*`).

### Banco de dados
| Migration | Conteúdo |
|---|---|
| 0113 | `worker.jobs` += `mfa_required_at, mfa_expires_at, mfa_code, mfa_submitted_at, mfa_consumed_at, mfa_cancelled, mfa_attempts` (estado em trânsito do código; sem novo status de job). Apply: `backend/scripts/apply_migration_0113.py` (aplicada e idempotente) |

### QA
- `backend/tests/test_mfa_bradesco.py` (13): estados derivados, validações em ordem (404 outro tenant, 400 expirado/consumido/fora de processing/código inválido), idempotência de reenvio, cancelamento.
- `backend/tests/test_fature_cascata.py` (11): ordem da cascata (5 primeiro, reg_ans do job antes do fallback, dedup, 14 combinações), URL igual ao exemplo real do portal, classificação (401→auth; 0/429/500→transiente), reciclagem do driver (quit sem logoff + ref zerada). Suíte completa: **183 passed**; `npm run build` OK.

### Pendências
- QA manual E2E com o portal real: login com MFA (código correto/errado/timeout/cancel) e reexecução das guias antes "não localizadas".
- FASES restantes do `plano_mfa_bradesco.md`: frota dedicada (9007/9008 `:bradesco`), sessão viva com refresh 60s na janela 07h–21h e badge na GUI (não incluídas nesta onda).

## [2026-10-20] — Adicionado: Plano MFA Bradesco (código interativo) + Frota Dedicada + Sessão Viva 07h–21h

Ref: `docs/plano_mfa_bradesco.md` (plano aprovado pelo PO — nenhuma task executada ainda)

### Adicionado
- **Plano de arquitetura** para o Bradesco (convênio 1) diante do novo código MFA pós-login: **G1** fluxo interativo ponta a ponta (worker detecta tela MFA → job sinaliza no Postgres → modal no frontend do dono da OP → código chega ao worker por polling atômico `UPDATE...RETURNING` → preenche no portal e prossegue login), **G2** timeout 300s por solicitação com máx. 2 ciclos → `error` fatal sem retry (`MFA_TIMEOUT`/`MFA_CANCELLED`/`MFA_MAX_CYCLES` na regra fatal do dispatcher), **G3** frota até 10 servers com 9007/9008 exclusivos Bradesco (roteamento fail-closed replicando o filtro `:agendamento`, affinity por usuário preservada), **G4** sessão viva na janela 07h–21h: refresh 60s na home autenticada mesmo ocioso, driver nunca fechado/logoff dentro da janela, **fim do logoff gracioso** (`selenium_manager.py` clica "Sair" hoje), health-check pós-refresh reciclando sessão morta.
- **Análise de estratégias MFA** (Seção 4): interativo + sessão viva escolhidas; TOTP descartado (código é enviado ao usuário); dispositivo confiável/perfil persistente como onda 2 condicional ao spike.
- Contratos: migration 0113 (colunas `mfa_*` em `worker.jobs`, código apagado após consumo e jamais logado), 4 endpoints no hub (`mfa/required` best-effort, `POST/GET/cancel` com posse multi-tenant do dono do job), 13 tasks DEV em 7 fases (~8d), 16 cenários QA, DAG de PRs, DoD e riscos/rollback (feature desligável por env `BRADESCO_*`).

## [2026-10-07] — Adicionado: Histórico de Observações do regulador IPASGO + OP15 EnviarJustificativa + ajustes da aba Solicitações

### Adicionado
- **Histórico de observações na OP11**: guias **não autorizadas** trazem o histórico do regulador via `GET /LocalizarProcedimentos/GetHistoricoObservacao?param=<base64>` (JSON `{"NumeroGuiaOperadora","NumeroGuiaPrestador"}` em Base64 compacto, validado byte-a-byte contra a requisição real do portal), normalizado em `core/historico_observacoes.py` (`data_hora` `/Date(ms)/` → ISO -03:00, ordenação DESC) e anexado ao item como `historico_observacoes`. Falha por guia não derruba o job (WARN + segue).
- **OP15 `op15_enviar_justificativa`** (IPASGO): envia justificativa/observação da guia ao regulador — login automático pelo scraper, bootstrap em `GuiasTISS/LocalizarProcedimentos`, `POST GetGuiaEstaNaEtapaFinalDoRegulacao` (informativo) e `POST AddHistoricoObservacao` (`LiberaPendenteDoc=true`), descobre `guia_prestador` via OP11 quando ausente e **encadeia a OP11 pós-envio** (padrão da OP1) para atualizar o status da solicitação. Registrada no `op_map` e nos catálogos (`worker.integrador_operacoes`, `public.integrador_operacoes`, `convenio_operacoes`).
- **3 novos métodos no `WebPlanClient`**: `get_historico_observacao`, `post_guia_etapa_final_regulacao`, `post_add_historico_observacao` (mesmo padrão de retry/anti-HTML dos existentes).
- **Aba Solicitações (frontend)**: célula de ações por linha (IPASGO) — frame de **Histórico de Observações** (badge com contagem; cada item mostra DataHora/Login/Usuário/Observação com `<br>` convertido em quebras), botão **+** com textarea para **Enviar Justificativa** (job OP15) e ícone **atualizar** que reimporta a guia (job OP11 com `params={guia}`), com feedback inline.
- **Filtro por intervalo de Data de Solicitação** (`data_solicitacao_start/end`) na listagem e no export da aba Solicitações.

### Corrigido
- **Job #19062 — `AttributeError: 'WebPlanClient' object has no attribute 'get_historico_observacao'`**: OPs são recarregadas do disco a cada job, mas módulos `core/` ficam cacheados em `sys.modules` — o worker de longa vida executou a OP11 nova com a classe `WebPlanClient` antiga em memória. Adicionado **hot-reload de módulos core** (`core/module_reloader.py`, chamado no início de `scraper.execute_op`): recarrega incondicionalmente na primeira passada (sincroniza workers já em execução; módulos core são stateless) e, depois, por diferença de mtime — qualquer mudança futura em `core/` pega no próximo job, sem restart. QA: `test_ipasgo_module_reloader.py` (5 testes, incluindo o cenário do incidente).
- **Data Solicit. vinha da importação**: a listagem sobrescrevia `data_solicitacao` com `created_at`; agora usa a coluna real (OP11, campo `DadosParaDtLiberacaoTela`), com fallback para `created_at` apenas quando o portal não informa (helper extraída `_serialize_solicitacao_row`).
- **Guias autorizadas vazavam para a aba Solicitações**: o `NOT EXISTS` em base_guias exigia `user_id` idêntico; agora aceita `base_guias.user_id IS NULL` (imports de tenant diverso) — guia autorizada é guia, sai da listagem de solicitações.

### Banco de dados
| Migration | Conteúdo |
|---|---|
| 0111 | `solicitacoes.historico_observacoes JSONB` + `solicitacoes.guia_prestador TEXT`; seeds da OP15 nos 3 catálogos. Apply: `backend/scripts/apply_migration_0111.py`; seed worker: `backend_worker/scripts/cadastrar_op15_convenio_operacoes.py` |

### QA
- `backend/tests/test_ipasgo_historico_observacoes.py` (13 testes): Base64 do `param` contra a requisição real, parse `/Date()/`, normalização/ordenação com payload real do portal, persistência no sync (`historico_observacoes`/`guia_prestador` em solicitacoes; autorizada não recebe histórico), serialização da Data Solicit. `test_ipasgo_module_reloader.py` (5 testes): hot-reload de core. Suíte completa: 143 passed.

## [2026-09-30] — Adicionado: Integrador CAESAN (convênio 16 ↔ integrador 102) + unicidade de carteirinha por convênio

Ref: `docs/plano_caesan.md` · `fluxos.md` §14 · guia: `docs/api_integration_guide.md` (seção CAESAN) · OPs: `Local_worker/docs/fluxos/102-caesan/`

### Adicionado
- **Integrador CAESAN**: `id_integrador=102` (sequência própria do espaço W) em `worker.integradores` + `public.integradores`; convênio 16; **relação** `convenios.id_integrador=102` (nunca hardcode). Catálogo 102 em `worker.integrador_operacoes`/`public.integrador_operacoes`/`convenio_operacoes`: `op1_autorizacao` e `op2_consultar_guia`.
- **Envelope de integrador no job**: hub carimba `params["id_integrador"]` (`job_service._stamp_id_integrador`), ponte `backend_worker._create_job_db` garante o carimbo em paths diretos e o Local_worker (`server.py` → `factory.py`) despacha o pacote por integrador (102 → `Worker/102-caesan/`; fallback legado por id_convenio).
- **Pacote `Local_worker/Worker/102-caesan/`**: constants (URLs/xpaths/índices), settings, scraper (op_map, retry c/ re-login), `op0_login` (login-prestador + extração de sessão/cookies/token), `op1_autorizacao` (SP-SADT completo: datas, selects fixos, carteira+TAB, modal profissional, secretaria, justificativa, tabela 00/22, código, quantidade, documento URL→tempfile, gravar, captura best-effort do nº), `op2_consultar_guia` + `core/bios_client.py` (webservice BIOS `{"coddao":490,"parametros":["W8",<guia>,<prestador>]}`; Autorizado→`base_guias`, Pendente/Negado→`solicitacoes`).
- **Strategy de solicitação** (`backend/services/solicitacao_strategy/`): rotina canônica `solicitar_autorizacao` no `POST /jobs/` direciona ao integrador do convênio (102 → `op1_autorizacao`) com validação de credenciais, injeção de params e criação de `Solicitacao` pendente (padrão IPASGO). Convênios sem strategy seguem o fluxo legado.
- **Rota `POST /api/jobs/import/caesan-autorizacoes`**: xlsx (aba `modelo_csv`) ou CSV → 1 job OP1 por linha via a mesma strategy; técnico 'Convencionais'→tabela 22, 'Especiais'→00; **auto-resolução de profissional por área** (corpo clínico × áreas de atuação) quando PROFISSIONAL vazio; linhas inválidas reportadas com candidatos.
- **Habilitação**: `user_convenios` (14,16) e (15,16). **Credenciais user 14 via script** `backend/scripts/seed_caesan.py` (login/cod_prestador `8016249`, senha Fernet; env `CAESAN_*` sobrescreve) — dados sensíveis fora de migrations.
- **Frontend**: `NovaSolicitacaoModal` convênio 16 → `solicitar_autorizacao` (+ campos Data Atendimento e Tabela 22/00); `Importacoes` → bloco "Importar Autorizações CAESAN" (upload planilha). `isStandalone` += 16 (`2`, `op2_consultar_guia`).

### Corrigido
- **Unicidade de carteirinha** (erro de duplicity key na importação CAESAN-EVOLUIR): constraint `uq_carteirinha_user_id (carteirinha, user_id)` → índice único `uq_carteirinha_conv_user (carteirinha, COALESCE(id_convenio,0), user_id)` — o mesmo nº de carteirinha pode existir em convênios distintos (itens sem relação entre si). Ajustados ORM (backend + Local_worker), `bulk_insert_carteirinhas` e `routes/carteirinhas.py` (dedup do upload e POST por convênio).

### Banco de dados
| Migration | Conteúdo |
|---|---|
| 0109 | Integrador CAESAN 102 (worker+public), convênio 16, relação `id_integrador`, catálogo de rotinas 102 (3 tabelas), `user_convenios` 14/15 |
| 0110 | Índice único `uq_carteirinha_conv_user` substituindo `uq_carteirinha_user_id` |

### Pendências
- **XPath do nº da solicitação** (frame pós-Gravar da OP1) — pendente de envio; implementado best-effort com fallback status `submetido` (nº recuperável via OP2).
- QA em produção: OP0/OP1/OP2 contra o portal real (worker local + credenciais válidas).

## [2026-08-28] — Adicionado: Abreviação de área de atuação + coluna no export de guias

### Adicionado
- **Migration 0107** (`0107_add_abrev_areas_atuacao.sql`): coluna `abrev` em `areas_atuacao` com valores PSI, FONO, TO, MUSICO, PED, MOTRIC, FISIO.
- **Export Excel de guias** (`/guias/export`): nova coluna **Área** com a abreviação da área de atuação, resolvida via JOIN `base_guias → procedimentos → areas_atuacao` (match por `codigo_terapia` + `id_convenio`).
- **Model** `AreaAtuacao`: campo `abrev` adicionado.

## [2026-08-27] — Adicionado: Retenção de jobs/logs + visibilidade do lote do cron

### Adicionado
- **Serviço de retenção** (`services/retention_service.py`), executado pelo cleanup loop (10 min): apaga **jobs pending com >24h** sem processar (regra do PO: job do lote diário não processado no dia é stale), **jobs success+consumidos e error >30d** e **logs >30d** — `worker.jobs` e `worker.logs` não crescem mais indefinidamente. Deletes em lotes (2k/ciclo, teto 100k); Log INFO de resumo apenas quando algo é expurgado; envs `PENDING_MAX_AGE_HOURS`/`JOBS_RETENTION_DAYS`/`LOGS_RETENTION_DAYS`/`RETENTION_BATCH`.
- **Cron de carteirinhas — visibilidade operacional**: `GET /api/crons` agora retorna `jobs_pendentes` e `jobs_pendentes_antigos` (>24h) por integrador/rotina; painel Admin → Gestão de Integradores → aba Agendamentos exibe **badge de pendentes** (âmbar/recursivo vermelho ">24h serão apagados") — o ponto-cego que deixou o lote de 21/08 acumular 583 jobs sem tratamento. (O toggle habilitar/desabilitar/horário/run-now já existia desde a release 08-15.)
- **Marcador de origem**: jobs criados pelo lote do cron carregam `params.origem_cron=true` + `cron_id` (rastreabilidade versus jobs de ação do usuário).
- Migration **0105**: índice `worker.logs(created_at)` para o expurgo. QA: 5 testes novos (lotes, resumo, marcador) — suíte total **67 verdes**.

### Operação (2026-08-27/28)
- Auto-deploy do Render confirmado em produção (log `[SYNC] ... quarentena` do novo código às 01:24 UTC); **fila saneada**: 583 pending stale (>24h) apagados, ~2,2k jobs finalizados e ~62k logs antigos expurgados (logs 153k→91k).
- ⚠️ Observação: 1-2 linhas de log exibiram leituras inconsistentes entre queries consecutivas durante o diagnóstico (possível efeito do pooler transacional) — sem impacto identificado; monitorar.

## [2026-08-26] — Corrigido: consumo de egress do Supabase (~30GB/dia → fila saneada)

### Diagnóstico (medido no banco)
- **Causa-raiz**: 1.207 jobs `success` com `result_consumed=false` acumulados (1.183 `op1_consulta` do convenio 3, de 18-20/08) eram **re-transferidos inteiros (params/result_data) a cada ciclo do loop de sync de 5s** do hub (~17.280 ciclos/dia) — principal fonte dos ~30GB/dia. Os jobs ficavam presos porque o consumo era commitado **apenas no fim do lote** e o loop engolia exceções com `pass`: um job com erro rolava back as marcas de consumo de todos, para sempre.
- Evidências: `pg_stat_database` amostrado em 60s → **1,15 bi de tuplas/dia** varridas; índice existente (`idx_wjobs_result`) começa por `user_id` e não atendia a query do loop (seq scan).

### Corrigido
- **`guias_sync_service.sync_completed_worker_jobs` reestruturada**: listagem leve (apenas `id`, sem params/result_data), `ORDER BY updated_at LIMIT SYNC_BATCH_LIMIT` (env, default 100); corpo extraído 1:1 para `_process_single_job`; **isolamento por job** com commit incremental e `_quarantine_job` (falha de um job nunca mais prende o lote — marca consumido + Log ERROR, result_data preservado).
- **`main.py`**: loop de sync 5s → `SYNC_LOOP_INTERVAL` (default **15s**; webhook segue primário) e erros deixam de ser engolidos (`pass` → log).
- **Local_worker/dispatcher**: `get_ranked_pending_jobs` com `defer(params, result_data)` (poll de ranking para de transferir payloads; lazy-load só do job despachado); heartbeat 10s → **30s** (`HEARTBEAT_INTERVAL`).
- **Frontend**: polling do Pipeline 3s → 5s (já condicionado a itens processando).

### Banco de dados
| Migration | Conteúdo |
|---|---|
| 0104 | `idx_wjobs_sync_queue` (partial em `updated_at WHERE status='success' AND result_consumed=false`) — atende a query do loop de sync (aplicada) |

### Operação executada (2026-08-26)
- `scripts/quarantine_stuck_jobs.py` (novo): **1.135 jobs presos (>2 dias) marcados como consumidos** + Log WARN `[EGRESS]`; result_data preservado.
- Re-medição (90s): `tup_returned` **1,15 bi → 698 mi/dia (-40%)** com a fila vazia; após o deploy do novo código (loop 15s + listagem leve) a transferência por poll cai para ~0 (fila normalmente vazia).
- Residual identificado e NÃO crítico: polls de UI (~2,7-5s, aba aberta) geram scans rápidos em `base_guias`/`agendamentos` (~86 mi linhas/dia executor-side, poucos bytes ao cliente). Monitorar painel de egress do Supabase por 48h; usar `pg_stat_activity`/`pg_stat_user_tables` (scripts do diagnóstico) em horário de uso se persistir.

### Pendências
- **Deploy**: backend (Render A), Local_worker (frota) e frontend (Vercel) — a quarentena e o índice já estão aplicados no banco (alívio imediato); o resto entra no deploy.
- Recomendado (próxima onda): retenção de jobs consumidos/logs antigos (tabelas crescem indefinidamente) e revisão do polling de dashboards com aba aberta.

## [2026-08-25] — Implementado: Estratégia de Integradores tipo Agendamento (plano `docs/plano_integradores_agendamento.md`)

### Adicionado
- **Catálogo canônico de operações** (`operacao_canonica` em `worker`/`public.integrador_operacoes`, migration 0103): OPs de domínio cross-integrador — 101 CLMF: `sincronizar_agendamentos`(op1), `consultar_carteirinha`(op2), `confirmar_agendamento`(op3), `registrar_falta`(op4), `remover_falta`(op5), `atualizar_rc`(op6); 100 Evoluir: `importar_pacientes`(op1), `atualizar_data_pts`(op4), `importar_corpo_clinico`(op5), `baixar_faturados`(op6), `consultar_documentos`(op7). Catálogo worker do Evoluir completado com rotinas usadas em produção e ausentes (`op2_obterDetalhes`, `op4_atualizarDataPTS`, `op5_ImportCorpoClinico`, `op6_baixarFaturados`, `op7_consultaDocs` + alias legado `OP_consultaDocs`).
- **Pacote de estratégia** `backend/services/integrador_strategy/` (`base`, `canonico`, `registry`, `clmf`=101, `evoluir`=100, `NullStrategy`): rotas falam OP canônica; a estratégia traduz para a rotina física via catálogo e monta os params (paridade 1:1 com as rotas antigas hardcoded 101).
- **Enforcement do vínculo User↔Integrador** (`dependencies.py`): `get_integradores_agendamento_usuario`, `check_integrador_habilitado` e `require_integrador_agendamento` aplicados nas 4 OPs de portal — sem vínculo → 403; admin bypass; sub-usuário herda vínculos do gestor.
- **Endpoint de capabilities** `GET /api/integradores/meus` (hub) e `GET /api/v1/integradores/operacoes` (backend_worker).
- **Gating de UI**: `PipelineAgendamentos.jsx` esconde botões OP3/OP4/OP5/Sincronizar conforme capabilities do integrador vinculado (toolbar por OP; linhas por `id_convenio`); `Login.jsx` cacheia capabilities em `localStorage` (`services/api.js` com fallback fail-closed).
- **QA**: 30 testes pytest novos (`test_integrador_strategy.py`, `test_enforcement_integrador.py`) — suíte total 62 testes verdes.

### Alterado
- **Rotas de agendamento integrador-agnósticas** (`routes/agendamentos.py`): `sincronizar` (aceita `id_integrador` ou `id_convenio` legado; 1 vínculo → automático; >1 → exige seleção), `confirmar-portal`, `registrar-falta-portal`, `remover-falta-portal` (resolvem o integrador via `convenios.id_integrador`; lotes mistos → 400). Zero literais 100/101 nas rotas.
- **Correção de escopo de tenant (FND-08)**: checagens de posse e consulta de credenciais nas OPs de portal passam a usar `get_effective_user_id` (sub-usuários do gestor não são mais rejeitados em registrar/remover falta e sincronizar).
- **Consumo de resultados via estratégia** (`guias_sync_service`): branches 100/101 extraídos 1:1 para `_consume_evoluir`/`_consume_aba_clmf` e roteados pela estratégia do integrador resolvido por `convenios.id_integrador`.
- **`workflow_trigger` sem hardcode**: fallback de rotina de confirmação resolve a canônica `confirmar_agendamento` no catálogo (para o 101 passa a usar `op3_confirmar_agendamento` — o legado `op5_confirmar` não correspondia a nenhuma rotina existente); mantém `op2_executar` para convênios sem canônica.
- **backend_worker valida catálogo** (camada 2): criação de jobs para integradores tipo agendamento exige rotina ativa no catálogo → 422 sem gravar; convenios tipo convenio inalterados (aliases legados aceitos).
- **Local_worker data-driven** (camada 3): `pick_server` resolve `tipo_operacao` via `convenios.id_integrador → worker.integradores` (cache TTL 5min, fallback legado por um ciclo; convenio 21 roteia corretamente pelo integrador 3) + guarda que marca `error` jobs com rotina fora do catálogo antes de consumir servidor Selenium.
- **`remover-falta-portal` agora retorna envelope** `{status, message, job_id}` (antes retornava `null`).

### Banco de dados (migrations aplicadas em 2026-08-25 via `scripts/run_migrations_0102_0103.py`)
| Migration | Conteúdo |
|---|---|
| 0102 | Realinha `public.integradores.id_integrador` ao espaço W (`= id_convenio`; FKs drop/update/re-add; sequence ajustada) — FK de `user_integradores` torna-se verdadeira |
| 0103 | `operacao_canonica` (worker+public, unique parcial), seeds canônicos 100/101, registro das rotinas do Evoluir ausentes e backfill de `user_integradores` (1→101, 14→100) |

Auditoria prévia (`scripts/audit_integrador_ids.py`) confirmou a divergência dos espaços de ID (SERIAL da 0085 vs legado do worker) e `user_integradores` vazia — realinhamento sem dependentes. Ops `meus-integradores`/capabilities validadas em smoke contra o banco.

### Pendências pós-release
- Deploy: backend (Render A), backend_worker (Render B), frontend (Vercel) e redistribuição do Local_worker à frota (ver `DEPLOY.md`).
- QA manual E2E (QA-04/QA-05/QA-07) com frota local — checklist em `docs/plano_integradores_agendamento.md` §14 e `docs/runbook_integradores_agendamento.md`.
- Onda 2 (backlog): OPs `sincronizar_agendamentos`, `confirmar_agendamento`, `registrar_falta`, `remover_falta` no Evoluir (plano §12.2).

## [2026-08-15] — Release "Ajustes & Correções" (plano `docs/plano_implantacao_ajustes_2026-08.md`)

### Corrigido
- **Edit Worker → página em branco**: ícone `X` do lucide-react era usado 4x em `GestaoIntegradores.jsx` sem estar importado — crash React ao renderizar alerta pós-save. Pós-save agora fecha o modal imediatamente e permanece na aba de listagem de workers.
- **GUI do Local_worker não refletia servers da API**: `register_worker_api` só logava a config; agora aplica quantidade (`max_servers`/`servers`) e tipo por server (`[CONV]`/`[AGD]`) no painel e no START SYSTEM (thread-safe via `root.after`; hardcode das portas 9005/9006 removido).
- **Módulos faltantes em `3-unimed_goiania`**: `op2_captura.py`/`op3_execucao.py` importavam `config.settings` (NavSelectors) e `infra.selenium_helpers` que não existiam na pasta (só em Anápolis) → ModuleNotFoundError em runtime. Módulos recriados (portal SGUCard/CMagnet de Goiânia).

### Adicionado
- **Prazo PEI configurável por convênio** (`convenios.prazo_pei_dias`, select 30–365 no painel Gestão de Convênios; default 180). Substitui hardcoded 180d (validade PEI no hub) e 270d (cutoff de paginação da op1 Goiânia, via `params.prazo_pei_dias`).
- **Guias Multiprestador por convênio** (`convenios.guias_multiprestador`): true = saldo compartilhado entre prestadores com vínculo carteirinha (Unimed Goiânia); false = restrito ao `cod_prestador` de origem (IPASGO e demais). Toggle no painel.
- **Capturada por outro prestador (multiprestador)**: op2 Goiânia não localiza a guia no grid → retorna `status: "Capturada por outro prestador"`; o Hub NÃO grava a guia como capturada e cria JOB de consulta (`consulta_guias`, `depending_id`) para re-sincronizar; badge "⚠ Capturada por outro prestador" no painel Importações.
- **Cron diário de carteirinhas por integrador** (`cron_configs` + `services/cron_service.py` + loop 60s no hub + painel admin "Agendamentos / Cron" com enable/disable, horário, rotina e "Executar agora"). Adaptado do `clmf_hub_basic` com melhorias: `ultimo_run` no banco (idempotente pós-restart), catch-up, timezone explícita (`America/Sao_Paulo`), grupos sem credencial pulados. Rotina default `op1_consulta` (sem relação com CLMF). Seed: integrador 3 habilitado 23:01. **Sem** a limpeza de guias do clmf (multi-tenant).
- **Corpo Clínico — abas Profissionais | Médicos** (tipo fixo por aba na criação; colunas adaptadas com situação CRM para médicos).
- **Corpo Clínico — vínculos N:N**: `corpo_clinico.id_area` (FK `areas_atuacao`; coluna textual `area` mantida por compat) + `corpo_clinico_areas`, `corpo_clinico_convenios`, `corpo_clinico_procedimentos` e `corpo_clinico_users` (profissional em múltiplos tenants). Modal "Vínculos" com multiseleções; procedimentos filtrados por áreas∩convênios. Endpoints `GET /api/agendamentos/areas` e `GET/PUT /api/agendamentos/profissionais/{id}/vinculos` (substituição transacional).
- **QA**: suíte pytest `backend/tests/` (32 testes: enrich de params, cron due/catch-up/idempotência, prazo PEI, split multiprestador) + `test_scripts/validate_migrations_0096_0100.py`.

### Alterado
- **Trigger `func_vincula_guia_a_agendamento` (migration 0100)**: restrição de prestador generalizada pela flag `guias_multiprestador` (antes hardcoded para IPASGO id 6).
- **`job_service._enrich_params_with_procedimentos` → `_enrich_params_with_convenio_config`** (DRY): injeta `prazo_pei_dias`, `guias_multiprestador` e `procedimentos_habilitados` nos params de todos os jobs (idempotente, cache por convênio).
- **`pei_service`**: validade PEI = `data_autorizacao + convenio.prazo_pei_dias` (fallback 180; extraída em `_calcular_validade_pei` pura/testável).

### Removido
- **Views de retrocompatibilidade `worker.convenios` / `worker.convenio_operacoes`** (migration 0099): eram alias da 0086 sobre `worker.integradores`/`worker.integrador_operacoes`, sem nenhum uso no código. Aliases Python `WorkerConvenio`/`WorkerConvenioOperacao` e `getattr` defensivos em `routes/convenios.py` também removidos (contrato de API preservado).

### Banco de dados (migrations aplicadas em 2026-08-15)
| Migration | Conteúdo |
|---|---|
| 0096 | `convenios.prazo_pei_dias` (CHECK 30–365, default 180) + `guias_multiprestador` (seed Goiânia=true) |
| 0097 | `corpo_clinico.id_area` + backfill + N:N áreas/convenios/procedimentos/users + seeds |
| 0098 | `cron_configs` + seed integrador 3 (23:01, op1_consulta) |
| 0099 | Drop das views retrocompat do schema worker |
| 0100 | Trigger de vinculação com regra multiprestador |

Aplicação seletiva via `backend/scripts/run_migrations_0096_0100.py` (o `migrations_log` histórico cobre até 0084; 0085-0095 foram manuais). Validação: todas as verificações OK; backfill de áreas 100% (catálogo ampliado com Assistente Terapêutico, AT/ABA, Avaliação Neuro e Nutrição).

### Pendências pós-release
- Deploy: backend (Render A) + frontend (Vercel) + redistribuição do Local_worker à frota (ver `DEPLOY.md` seção 8).
- QA-03 manual (checklist em `docs/plano_implantacao_ajustes_2026-08.md`).

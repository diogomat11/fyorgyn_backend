# Plano Detalhado — AMIL (Convênio 9): OP2–OP6 via reverse-api-engineer

**Data:** 2026-11-25 · **Épico:** IMPL-AMIL-02 · **Base pronta:** OP0 Login e OP1 Consulta (`Local_worker/Worker/9-amil`).
Princípio: **plano → captura manual assistida por fluxo → contrato → OP → testes → doc**. Só AMIL.

## 0. Contratos de entrada/saída (requisitos do PO)

| OP | Nome canônico | Entrada (job params) | Saída (`result_data`) | Natureza |
|---|---|---|---|---|
| OP2 | `op2_elegibilidade` | `carteirinha` | `elegivel` (bool), `situacao`, `plano`, `validade`, `motivo`, `nome_beneficiario` | Consulta (somente leitura) |
| OP3 | `op3_autorizacao` | `carteirinha`, `medico` (nome/CRM/conselho), `codigo_autorizacao` (procedimento/terapia), `data`, `unidade`, (+ qtd, CID: a confirmar na captura) | `numero_pedido`, `senha`, `situacao`, pendências | Escrita (cria pedido) |
| OP4 | `op4_execucao` | `senha`, `profissional`, `hora_inicio`, `hora_fim` (+ `data`) | `qr_code` entregue via **webhook** ao frontend; depois `executado`/`pedido_confirmado` | Escrita + assíncrona (pai escaneia o QR) |
| OP5 | `op5_faturamento` | `senha`, `codigo_faturamento` | `faturado` (bool), `protocolo/id_item`, erros | Escrita |
| OP6 | `op6_envio_faturamento` | `data_ini`, `data_fim`, `status` (filtro), página ≤ 100 itens | `lote_id/protocolo`, `qtd_itens`, itens rejeitados | Escrita (gera lote) |

Chaves de identificação: carteirinha **sempre texto** (zeros à esquerda); `senha` = `senhaAutorizacao` da OP1; `codigo_faturamento` = `pacotesAutorizados[0].codigo` (já gravado em `procedimentos.faturamento`).

## 1. Etapas globais

| Etapa | Entrega | Critério de pronto |
|---|---|---|
| E0 Ambiente | `uv` + `reverse-api-engineer` instalados; `--dry-run` ok; `chrome-mcp:auto-connect` = ok | preflight sem `error` |
| E1 Captura + OP2 | contrato elegibilidade, OP2, testes, doc | carteirinha válida/ inválida/ inativa classificadas |
| E2 Captura + OP3 | contrato autorização, OP3 | 1 pedido piloto criado (com aprovação explícita do usuário) |
| E3 Captura + OP4 | contrato execução + QR, webhook, OP4 | QR chega ao frontend; escaneado → `pedidoConfirmado=true` |
| E4 Captura + OP5 | contrato faturamento por item | item faturado e visível na OP1 |
| E5 Captura + OP6 | contrato de lote, paginação 100 | lote gerado com ≤100 itens por envio |
| E6 Consolidação | `routes/jobs.py`, frontend, seeds, docs, `graphify update .`, QA | testes verdes + E2E piloto |

Ordem: E0 → E1 → E2 → E3 → E4 → E5 → E6 (E6 incremental a cada etapa).

## 2. Procedimento padrão de captura (por fluxo)

1. `reverse-api-engineer agent -p "<goal>" -u https://credenciado.amil.com.br --dry-run`
2. Execução com `chrome-mcp` (Chrome do usuário, logado; usuário aceita prompt). Para fluxos de escrita, **o usuário conduz os cliques**; eu apenas leio o tráfego. Se não houver HAR, capturar em modo manual/`auto` para permitir `engineer`.
3. Registrar por request: método, URL, query, headers (nomes; `authorization`/`x-session` mascarados), body, status, `messageKey` de erro, ordem/dependência.
4. Reaproveitar da OP1: headers vendor (`application/vnd.amil.credenciado.medico...v1+json`), `x-user`, re-leitura do `acesso-info` antes de cada request, tratamento 401/403 Akamai (`SessionExpiredError`), 404 vazio.
5. Gerar OP: funções puras (`montar_payload`, `validar_entrada`, `mapear_resposta`) + `run()` com fetch JS + testes `backend/tests/test_amil_opN.py` + `docs/fluxos/9-amil/opN_*.md`.
6. Segurança: HAR/token fora do git; logs mascarados.

## 3. Detalhamento por fluxo

### F1 — Elegibilidade (OP2) · consultiva
- **Requisito:** `carteirinha`.
- **Captura:** pesquisar beneficiário no portal (carteirinha aleatória, read-only); capturar também carteirinha inexistente/inativa para mapear erros.
- **A descobrir:** endpoint (provável `/credenciadomedico/...elegibilidade|associados`), campos de situação/plano/validade/carência, formato de erro (`messageKey`).
- **OP:** valida entrada (texto, zeros à esquerda) → fetch → classifica `elegivel`/`inelegivel`/`nao_encontrado`; atualiza `carteirinhas` (ativa/validade). Sem efeitos colaterais no portal.
- **Testes:** classificação por fixtures de resposta (ativa, inativa, inexistente, 401, 403 Akamai).
- **Aceite:** 3 casos reais reproduzidos.

### F2 — Autorização (OP3) · escrita
- **Requisitos:** carteirinha, médico, codigo_autorizacao, data, unidade.
- **Captura:** o usuário cria um pedido real/piloto; verificar se há passos (busca beneficiário → seleção médico/unidade → procedimentos → envio) e endpoints de lookup (médicos, unidades, procedimentos) que viram resolvedores.
- **A descobrir:** POST de criação e payload exato, campos obrigatórios extras (CID, qtd, caráter), anexos, resposta (`numeroPedido`, `senhaAutorizacao`, `situacao`), regras de negação.
- **OP:** validar entrada → resolver ids (médico/unidade) → **idempotência** (consulta prévia por `identificacao=<carteirinha>` + procedimento + data) → POST → reconsultar via OP1 para obter senha. Em análise → retorno `EM_ANALISE` e re-consulta posterior (backoff).
- **Guardas:** `dry_run` (monta payload sem enviar); nunca reenviar em erro ambíguo sem consultar.
- **Aceite:** pedido piloto criado, guia aparece em `base_guias` com senha e sessões.

### F3 — Execução + QR via webhook (OP4) · escrita assíncrona
- **Requisitos:** `senha`, `profissional`, `hora_inicio`, `hora_fim`.
- **Captura:** conduzir execução de uma guia autorizada até a tela do QR; capturar geração do QR (endpoint, payload com profissional/horários, formato do QR: imagem base64, URL ou string) e o mecanismo de confirmação (poll/consulta de `pedidoConfirmado`, validade/expiração do QR).
- **A descobrir:** como o portal valida que o responsável escaneou (polling? status da guia?), tempo de expiração, tratamento de erros (horário inválido, saldo zerado).
- **Fluxo da OP:** localizar guia por `senha` (OP1 `identificacao`) → checar saldo/`pedidoConfirmado` → POST execução (profissional + início/fim) → obter QR → **disparar webhook ao backend** (`WebhookPayload` em `backend/routes/jobs.py`, mesmo padrão do MFA: job fica em estado de espera) → frontend exibe QR (modal tipo `MfaCodeModal`/`useMfaWatch`) → OP continua com poll até confirmação ou expiração → retorna resultado e atualiza `agendamentos.execucao_status`/`status_token`.
- **Contrato do webhook (proposto):** `{job_id, tipo:"qrcode", senha, qr:{formato, conteudo}, expira_em}` → frontend → `confirmado|expirado|erro`.
- **Guardas:** idempotência por senha+data+hora_inicio; QR nunca persistido além da expiração; `dry_run` até antes do POST final.
- **Aceite:** QR exibido no frontend em < 10 s; escaneado confirma; QR expirado trata renovação.

### F4 — Faturamento por item (OP5) · escrita
- **Requisitos:** `senha`, `codigo_faturamento`.
- **Captura:** faturar uma guia executada (tela de faturamento/ cobrança): endpoint de inclusão do item, payload (senha, pacote/código, sessões, datas), resposta/ID do item, validações (guia sem execução, duplicidade).
- **OP:** valida que a guia está executada/confirmada → POST do item → verifica item incluído (reconsulta) → grava no hub (`faturamento_status`).
- **Aceite:** item faturado e consultável; reexecução não duplica.

### F5 — Envio de faturamento / lote (OP6) · escrita
- **Requisitos:** intervalo de datas + status (filtros); **máx. 100 itens por página/lote**.
- **Captura:** listar itens faturáveis com filtros (datas/status), paginação, seleção de itens, ação "gerar lote/enviar": endpoint, payload (lista de ids), resposta (protocolo/lote), limites e erros.
- **OP:** lista paginada (100/página) → particiona em lotes ≤ 100 → envia cada lote (sequencial, throttle) → registra `lote_id`/protocolo e itens rejeitados → consolida resultado. Retomável: reprocessa só itens sem protocolo.
- **Aceite:** lote piloto de poucos itens; >100 itens gera múltiplos lotes corretos.

## 4. Transversal (E6)
- **Backend:** `routes/jobs.py` (AMIL standalone, validação de params por OP, `strict_session_affinity`), seeds por script (`seed_amil_ops.py`; nunca migration), endpoint/evento de webhook QR, `guias_sync_service` para estados novos.
- **Frontend:** `Importacoes.jsx` e `NovaSolicitacaoModal` (rotinas AMIL), modal de QR em tempo real, status de execução/faturamento.
- **Worker:** registrar OPs no `AmilScraper.execute_op` (aliases D5), erros classificados (`LOGIN_REJEITADO`, `SESSAO_EXPIRADA`, novos de validação).
- **Docs/QA:** `docs/fluxos/9-amil/*.md`, CHANGELOG, testes puros por OP, checklist de segurança.

## 5. Riscos
| Risco | Mitigação |
|---|---|
| Akamai/headless | Chrome real do usuário; `SGUCARD_HEADLESS=false` |
| Escritas irreversíveis (autorizar, executar, faturar, enviar) | usuário conduz a captura; `dry_run`; idempotência; piloto controlado |
| QR com expiração/ação humana | webhook + estado de espera; renovação |
| Bearer rotaciona ~30 min | reler `acesso-info` por request |
| Limite 100 itens/lote | paginação e partição determinística |

## 6. Próximo passo imediato
E0 (instalar `uv` + `rae`, preflight) → E1: capturar OP2 com carteirinha escolhida do hub.

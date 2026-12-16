# Plano de Implantação — AMIL (Convênio 9): OP0 Login + OP1 Consulta Guias

**Data:** 2026-11-20 · **Status:** Em execução · **Épico:** IMPL-AMIL-01

## 1. Contexto

AMIL já está cadastrada no banco (`convenios` id_convenio=9, integrador id 9 'Amil', seeds antigos
0028/0064 com `op0_login`/`op1_consulta`), porém **sem implementação**: a pasta
`Local_worker/Worker/9-amil/` está vazia e os docs de fluxo são placeholders.

Portal alvo: `https://credenciado.amil.com.br` — protegido por **Akamai** (`_abck`, `bm_sz`),
exige **undetected-chromedriver**. Após o login o SPA consome API interna
`/credenciadomedico/pedidos-autorizacao` com headers `authorization: Bearer <accessToken>`,
`x-session: <JWT>` (payload contém `accessToken`/`refreshToken`), `x-user: <cod_prestador>`
e content-type vendor `application/vnd.amil.credenciado.medico.pedidos-autorizacao.v1+json`.

## 2. Decisões de Produto (PO)

| # | Decisão | Rationale |
|---|---------|-----------|
| D1 | **Reuso de colunas existentes em `base_guias`** (DRY): `procedimentosMedicos.codigo → codigo_terapia`, `quantidadeSolicitada → qtde_solicitada`, `quantidadeAutorizada → sessoes_autorizadas`, `senhaAutorizacao → senha`, `dataValidade → validade`, `situacao → status_guia` (normalizada), `numeroAssociado → codigo_beneficiario`, `nomeAssociado → paciente` (via carteirinha criada pelo sync) | Semântica idêntica ao padrão IPASGO/Bradesco; índice único `uq_guia_conv_ter_cart` já opera sobre `codigo_terapia`. 1 procedimento = 1 linha (multi-procedimento por guia já suportado). |
| D2 | **`status_token BOOLEAN NULL` em `base_guias`** (`pedidoConfirmado`) — migration `0120`. O pacote de faturamento (`pacotesAutorizados[].codigo`) **NÃO vira coluna**: é o código de faturamento do procedimento e é cadastrado pela sincronização na tabela de códigos existente `public.procedimentos` (vínculo `codigo_procedimento → faturamento` por convênio) | Semântica de código de faturamento já vive em `procedimentos`; revisado pelo PO em 2026-11-21. |
| D3 | **Migration = apenas DDL**; **cadastro de OPs e credenciais = seeds via script** (nunca em migration) | Diretriz explícita da entrega; segue padrão `seed_caesan.py` / `cadastrar_op15_convenio_operacoes.py`. |
| D4 | **Sessão = driver vivo no pool** (padrão do projeto, `(id_convenio, user_id)`), OPs com fallback auto-login; **tokens NÃO persistem completos no banco** — OP0 extrai cookies/sessão/token como evidência (resumo mascarado em `result_data`); OP1 faz `fetch` via JS no contexto autenticado (padrão Bradesco Fature OP1), lendo tokens do storage em runtime | `strict_session_affinity=True` p/ AMIL. Evita vazar bearer/JWT em `worker.jobs`. |
| D5 | **Valores canônicos das rotinas mantidos**: `op0_login` (já existe) e `op1_consulta` (já existe, desc. atualizada para "1 - Consulta Guias"); scraper aceita também `'0'`/`'1'` e alias `op1_consulta_guias` | Compatível com `NovaSolicitacaoModal.rotinaMap[9]='op1_consulta'` e seeds 0064. Lean: zero breaking change. |
| D6 | **OP1 — precedência de filtros (revisada pelo portal real, DevTools 2026-11-20)**: o filtro unificado é `identificacao` ("número da carteirinha, senha ou número do pedido") e, com identificador, a API **descarta as datas**. Precedência implementada: `senha` > `guia` > `carteirinha` → `identificacao` (sem datas); sem identificador → `dataAutorizacaoDe/Ate`. O nome `senhaAutorizacao` NÃO existe (400 `pedido.nao.encontrado`) | Hipótese original refutada e substituída pelo contrato real; validado com 200 e totalCount 140. |
| D7 | **Paginação determinística**: `start = 1, 11, 21, ...` (limit=10) até acumular `totalCount` (safety cap); não dependemos dos `links.next` (hrefs de base distinta) | Comportamento observado no portal: página 1 = `start=1`, `next=11`, `last=130` p/ totalCount=140 → 14 páginas. |
| D8 | **undetected-chromedriver para id_convenio 9** em `selenium_manager._create_new_driver` (junto ao Bradesco) | Akamai bot-manager detecta chromedriver padrão. |
| D9 | Detalhe da guia (2ª requisição) `GET /credenciadomedico/pedidos-autorizacao/{numeroPedido}?numeroAssociado={numeroAssociado}` enriquece cada record (procedimentos, pacote, pedidoConfirmado, numeroGuia `seq001`) | Núcleo do valor de dados da OP1. |

## 3. Mapeamento de campos (JSON AMIL → `base_guias`)

| JSON AMIL (lista / detalhe) | Coluna `base_guias` / destino |
|---|---|
| `numeroPedido` | `guia` |
| `numeroGuia` (detalhe, ex. `538503088seq001`) | `guia_prestador` |
| `dataSolicitacao` / `dataAutorizacao` / `dataValidade`† | `data_solicitacao` / `data_autorizacao` / `validade` |
| `situacao` (`AUTORIZADO`/`CANCELADO`/…) | `status_guia` (normalizado) |
| `senhaAutorizacao` | `senha` |
| `numeroAssociado` | `codigo_beneficiario` (+ `carteirinha` p/ vínculo/criação) |
| `nomeAssociado` | `paciente` da carteirinha (criação automática pelo sync) |
| `procedimentosMedicos[].codigo` / `.nome` | `codigo_terapia` / `nome_terapia` |
| `procedimentosMedicos[].quantidadeSolicitada` | `qtde_solicitada` |
| `procedimentosMedicos[].quantidadeAutorizada` | `sessoes_autorizadas` |
| `pedidoConfirmado` (detalhe) | `status_token` **(nova coluna, migration 0120)** |
| `pacotesAutorizados[0].codigo` (detalhe) | `procedimentos.faturamento` — cadastro do vínculo `procedimentos.codigo_procedimento → faturamento` (tabela de códigos existente, **sem coluna nova em `base_guias`**) |

† fallback `validadeSenhaAutorizacao` do detalhe.

## 4. Tasks (Dev Senior) e execução

| Task | Domínio | Escopo | Agent |
|---|---|---|---|
| T1 | Backend | Migration `0120_amil_op0_op1.sql` (DDL `status_token`, `codigo_faturamento`; idempotente, documentada) + `apply_migration_0120.py` + `models.py` (BaseGuia) | A |
| T2 | Backend | Seed `seed_amil_ops.py` (3 catálogos, idempotente) + `seed_amil.py` (credenciais user_id=1: login, senha Fernet, cod_prestador 67628788) | A |
| T3 | Backend | `routes/jobs.py`: AMIL 9 em `is_standalone` (`op0_login`/`op1_consulta`/aliases), `strict_session_affinity`, validação de ≥1 filtro na OP1 | A |
| T4 | Backend | `guias_sync_service`: mapear colunas novas + normalização de status AMIL + `nome_terapia`/carteirinha c/ paciente | A |
| T5 | Worker | `selenium_manager` UC p/ convênio 9; estrutura `9-amil/{config,core,op}`; espelho `BaseGuia` em `Local_worker/Worker/models.py`; registro no `factory.py` | B |
| T6 | Worker | `op0_login.py` (fluxo: cookies OneTrust → login-usuario/login-senha → botão entrar xpath → espera pós-login → extração sessão/cookies/token mascarado) | B |
| T7 | Worker | `op1_consulta_guias.py` (fetch JS c/ headers vendor+Bearer, paginação por totalCount, detalhe por guia, records p/ o sync) + testes puros `backend/tests/test_amil_op1.py` | B |
| T8 | Frontend | `Importacoes.jsx`: campos AMIL OP1 (data ini/fim, senha, carteirinha) + payload | C |
| T9 | Docs | `Local_worker/docs/fluxos/9-amil/{op0_login,op1_consulta_guias}.md` (B), `Prompts_implantacoes/amil/prompt_amil.yaml` + `CHANGELOG.md` (D) | B/D |
| T10 | QA | Rodar testes, code review cross-task, checklist de aceitação | E |

Execução: **A + B + C em paralelo** → **D** (consolida docs/CHANGELOG) → **E** (QA gate).

## 5. Fora de escopo

- Tabela de carteirinhas AMIL (upload posterior pelo usuário).
- OP2+ (captura/execução/faturamento) — dependem desta base.
- Persistência de tokens em tabela própria (decisão D4).

## 6. Riscos

| Risco | Mitigação |
|---|---|
| ~~Query param de senha~~ **RESOLVIDO**: filtro unificado é `identificacao` (confirmado com 200/totalCount 140) | Implementado em `montar_params_busca` (D6 revisada). |
| Akamai reprova UA headless (`HeadlessChrome` → 403 "Acesso Negado" na edge) | `selenium_manager` injeta UA real quando headless (validado E2E headless 140/140); **preferir `SGUCARD_HEADLESS=false`**. |
| ~~Token em storage com nome desconhecido~~ **RESOLVIDO**: tokens em `localStorage['acesso-info']`; accessToken rotaciona (~30 min) | Fonte primária em `session_extractor.py` + re-leitura ANTES DE CADA requisição; fallback cascata JWT. |
| OneTrust intercepta clique no Entrar (submit não dispara) | Banner aceito ANTES de preencher; click Selenium com fallback JS. |
| Sessão salva carrega direto (form nunca aparece) | Poll "form OU URL sai de /login" na OP0 (sem corrida). |

## 7. Equipe clínica / códigos AMIL dos profissionais (2026-11-30)

O portal expõe a equipe clínica do credenciado em `GET /credenciados/{cod}/pedido-autorizacao/{pedido}/procedimentos/{proc}/solicitantes?nomeCredenciado=undefined&somenteAlocados=false&start=N&limit=10` (contexto autenticado; **paginado** — iterar `start` até cobrir `totalCount`). Campo de interesse: **`codigoTsEquipeClinica`** = código do profissional na AMIL → coluna `public.corpo_clinico.codigo_amil` (migration 0121).

### Seed (`backend/scripts/seed_amil_equipe_clinica.py`, ops/gitignored)
- **Fonte**: HAR capturado no navegador autenticado (env `AMIL_EQUIPE_HAR` ou argv[1]) — o parser coleta os JSONs das responses de URLs com `solicitantes` e deduplica por código; também aceita JSON puro.
- **Campos do portal**: `numeroCrm` = **registro no conselho** (nome do campo, não é só de médico) · `siglaConselho` + `siglaUfConselho` · `codigoCbo` · `numeroInscricaoFiscal` = CPF (numérico, **zeros à esquerda suprimidos**) · `nomeSolicitante`.
- **Ordem de match** (escopo `user_id=1` OU `user_id IS NULL`, como o `resolver_ou_criar_profissional_amil`):
  1. **conselho+registro** — `CRFA ≡ CREFONO` (banco guarda CREFONO para fono), case-insensitive;
  2. **fallback nome exato** normalizado (upper + colapso de espaços) — backfill só de campos vazios;
  3. **insert**: `tipo_profissional='profissional'` sempre (lista AMIL é de profissionais), `conselho` CRFA→CREFONO, CPF só com 11 dígitos, sem `id_profissional` + vínculo `corpo_clinico_convenios` (id_convenio=9).
  **CPF nunca é chave** (portal suprime zeros; payload tem CPFs de 9/10 dígitos irrecuperáveis; pode faltar no banco).
- **Multi-CBO** (mesma pessoa, 2 CBOs ⇒ 2 códigos no portal): **uma linha por pessoa** — `codigo_amil` guarda o código do item cujo `codigoCbo` casa com o CBO da linha (senão o 1º) e o **mapa completo CBO→código** vai para `codigo_amil_por_cbo` (JSONB, migration 0122). Não criar 2ª linha: o resolver casa por `.first()` e ficaria ambíguo.
- **`codigo_amil_por_cbo` (JSONB, migration 0122)** — shape `{"<CBO>": "<idEquipeClinicaOperadora>"}`, **chaves sempre TEXTO** (CBO tem zero à esquerda, ex.: `"223605"`). Hoje o portal devolve um código por CBO; quando a AMIL normalizar agregando os CBOs (código único), o mapa colapsa para 1 par sem quebrar consumidores:
  - **Resolver** (`amil_faturamento_service`): nova chave de match por par exato CBO→código (`JSONB @>`) entre codigo_amil e CPF; todo match/create mescla o par no mapa (`merge_codigo_por_cbo`).
  - **Envio OP6** (`routes/lotes.py preparar_envio_amil_lote`): cada item sai com o código do SEU CBO — `codigo_amil_para_cbo(codigo_amil, codigo_amil_por_cbo, portal_meta.cbo || prof.CBO)` com fallback a `codigo_amil`; o `cbo` do payload é o do contexto do item. Worker inalterado.
- Idempotente; `--dry-run` gera relatório sem gravar. Execução 2026-11-30: 45 itens → 38 pessoas (24 OK · 11 UPDATE por nome · 3 NOVO · 0 DUP).

### Risco de glosa — senha duplicada (lotes AMIL, `LoteItens.jsx`)
A senha de autorização AMIL é **única por guia**: a mesma senha em **mais de uma GUIA distinta** no lote = risco de glosa. Implementado nos alertas existentes: `senhasDuplicadasMap` agrupa senha → conjunto de `Guia` distintas (itens da mesma guia compartilham a senha e **não** contam) e a célula da senha ganha `AlertTriangle` com "Senha usada em N guias deste lote (senha deve ser única)".

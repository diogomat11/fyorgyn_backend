# Documentação de Fluxos de Trabalho e Regras de Negócio - Agenda Hub MultiConv

> **Nota de caminhos:** este documento vive no repo `backend/` (workspace `Agenda_hub_MultiConv` tem 4 repos irmãos). Caminhos como `Local_worker/…` e `frontend/…` são relativos à raiz do workspace, um nível acima do repo.

Este documento consolida a arquitetura, regras de negócio e fluxos de trabalho do sistema Agenda Hub MultiConv.

---

## 0. Ambientes: produção × local (ENV_FILE)

- **Produção (default)**: todos os serviços leem o `.env` do seu repo (comportamento histórico inalterado).
- **Local Docker (padronização TISS)**: qualquer serviço roda contra o banco local
  (`127.0.0.1:5433`, container `fyorgyn_db_local`) ao setar **`ENV_FILE=.env_local`**
  (arquivo gerado por `backend/scripts/local_db/gerar_env_local.py`, gitignored).
  No `.env_local`: Redis local (`REDIS_URL=` vazia → `localhost:6379`), anexos em disco
  (`USE_SUPABASE_STORAGE=false`) e `BACKEND_API_URL=http://localhost:8000/api` no Local_worker
  (webhooks/heartbeats voltam para o hub local, não para o Render).
- **Dados locais = cópia de produção (dump read-only)** com jobs herdados bloqueados
  (`status='cancelled'`, motivo `BLOQUEADO_IMPORT_LOCAL`, status original em `params`),
  `cron_configs` desativada e `mfa_code` zerado — nenhum job de produção executa localmente.
- **Banco de análise estático**: os schedules do pg_cron (0012) são removidos após aplicar
  migrations no local; produção permanece intocada (QA_ENV_01).
- Documentação completa do ambiente: `docs/padronizacao_TISS/ambiente_local.md`.

---

## 1. Arquitetura e Limites de Microserviços (Webhook)

### 1.1 Comunicação Isolada
- **`Local_worker` (Robôs Scraper)**: Executam a automação nos portais de saúde e comunicam-se **exclusivamente com o `backend_worker`**.
- **`backend_worker`**: Recebe os dados brutos extraídos do robô, grava os jobs no schema `worker` e **dispara a requisição HTTP POST Webhook para o Backend Hub**.
- **`Backend Hub`**: Recebe os resultados via Webhook (`/api/jobs/{job_id}/result` ou `/api/jobs/webhook`) e efetua as gravações e atualizações em alta velocidade nas tabelas locais do PostgreSQL (`public.agendamentos`, `public.base_guias`, `public.carteirinhas`).

### 1.2 Normalização de URLs de Webhook
- Para evitar erros 404 causados por duplicidade de prefixos (`/api/api/jobs/...`), o `dispatcher.py` normaliza `BACKEND_API_URL` removendo barras e sufixos `/api` sobressalentes antes de formar o endpoint final do webhook.

---

## 2. Regras de Negócio para Mapeamento de Convênios

### 2.1 Convênios Fixos Pré-Definidos (por ID)
A vinculação direta por `pagamento_id` para `id_convenio` é **estritamente restrita aos convênios fixos já definidos**:
- `ID 3`: **UNIMED GOIANIA**
- `ID 6`: **IPASGO**
- `ID 8`: **SULAMERICA**
- `ID 9`: **AMIL**
- `ID 21`: **UNIMED INTERCAMBIO**
- `ID 31`: **IPASGO - GERAL**

### 2.2 Demais Convênios (por Nome Real)
- Para qualquer outro convênio advindo dos portais (exemplo: **Social/Gratuidade**), o sistema **NUNCA** deve tentar vinculação direta por ID numérico genérico e **NUNCA** deve cair no IPASGO como fallback.
- O sistema realiza a busca obrigatoriamente pelo **nome exato/normalizado do convênio (`convenio_nome`)** na tabela `public.convenios`.
- Se o convênio já existir em `public.convenios`, vincula ao seu `id_convenio` correspondente.
- Se o convênio não existir, o sistema insere um novo registro em `public.convenios` com o nome real e vincula ao novo ID gerado.

---

## 3. Ciclo de Vida do Agendamento e Desvinculação de Guia

### 3.1 Transição de Status
Os agendamentos transitam pelas seguintes etapas da pipeline:
1. **Faltas** (`Status = 'Falta'`)
2. **A Confirmar** (`Status = 'A Confirmar'`)
3. **Confirmados** (`Status = 'Confirmado'`)
4. **Faturados** (`Status = 'Faturado'` / `'Faturamento Solicitado'`)
5. **Pendentes** (`Status = 'Pendente'` ou `'Confirmado'` sem número de guia)

### 3.2 Regra de Desvinculação de Guia (`_unlink_guia_if_eligible`)
- Quando um agendamento passa para o status **`Falta`** ou **`Excluído`**:
  - Se o lote do agendamento **NÃO** estiver com status `Enviado` ou `Fechado`, a guia é desvinculada (`agendamento.numero_guia = None`) e o saldo correspondente é incrementado de volta na tabela `public.base_guias`.
  - Se o lote do agendamento estiver com status `Enviado` ou `Fechado`, a guia permanece vinculada sem alterações.

---

## 4. Estrutura Multi-Tenant de Unidades

### 4.1 Tabela `public.unidades`
- Cada unidade operacional é vinculada estritamente ao `user_id` do usuário/clínica (tenant).
- As consultas via API (`GET /api/unidades/`) filtram os resultados estritamente por `current_user.id`, garantindo isolamento total entre clientes.

### 4.2 Exibição e Filtros no Frontend
- As telas de *Pipeline de Workflow* e *Agendamentos* consomem `/api/unidades/` dinamicamente.
- O filtro de datas (`data_inicio` / `data_fim`) atualiza dinamicamente as opções de convênios exibidas, mostrando apenas convênios com movimentação no período selecionado.

---

## 5. Convênio 101 (ABA_CLMF) — OP6 Atualizar RC

### 5.1 Catálogo de OPs (após adição da OP6)
- `op0_login` — Login no portal ABA CLMF
- `op1_importar_agendamentos` — Importar agendamentos do portal
- `op2_consultar_carteirinha` — Consultar carteirinha do paciente
- `op3_confirmar_agendamento` — Confirmar/remover confirmação no portal
- `op4_registrar_falta` — Registrar falta em bloco
- `op5_remover_falta` — Remover falta no portal
- `op6_atualizar_rc` — **Gravar Relatório Clínico Mensal (RC) + baixar PDF** (replica de `clmf_hub_basic/worker/Worker/clmf_scraper.py`)

### 5.2 Fluxo da OP6
1. Hub recebe `POST /api/jobs/` com `id_convenio=101, rotina='op6_atualizar_rc'` e params `{id_paciente, id_profissional, AbrevEsp, id_especialidade, data_RC (dd/MM/yyyy), caminho_pasta, nome_padrao}`.
2. Job enviado ao `backend_worker` → `worker.jobs` → dispatcher polling → `AbaClmfScraper.process_job` despacha para `op/op6_atualizar_rc.py`.
3. Worker reutiliza sessão/cookies do `op0_login`, extrai dados do prontuário, valida proteção anti-wipeout (aborta se justificativa E evolução ambas vazias), POST gravar RC, POST gerar PDF, baixa PDF.
4. Resultado devolvido via webhook → Hub (`guias_sync_service.py`) braço `id_convenio==101` registra log informativo e marca `result_consumed=True`.

### 5.3 Desambiguação de "OP6"
A string `op6` existe em outros convênios com significados distintos:
- IPASGO (6): `op6_check_baixados`
- Evoluir (100): `op6_baixarFaturados`
- **ABA_CLMF (101): `op6_atualizar_rc`** (novo)

O dispatch é sempre por **dupla `(id_convenio, rotina)`** — nunca por rotina isolada.

---

## 6. Camada Integrador e Scaling de Workers

### 6.1 Mapeamento e Normalização (Convênio → Integrador)
- A tabela `public.integradores` serve como wrapper sobre `public.convenios`.
- O schema `worker` foi renomeado de `worker.convenios` para `worker.integradores` e `worker.convenio_operacoes` para `worker.integrador_operacoes`. As views de retrocompatibilidade com os nomes antigos foram **removidas** na migration `0099` (2026-08-15) — nenhum código as utilizava.
- O tipo de operação categoriza a funcionalidade do integrador:
  - **`convenio`**: Planos de saúde padrão (Bradesco, Unimed, IPASGO, SulAmérica, Amil).
  - **`agendamento`**: Sistemas de agendamento/clínica (ABA_CLMF ID 101, Evoluir ID 100).

### 6.2 Scaling de Workers e Reserva de Agendamento
- A infraestrutura suporta até 7 servidores de worker simultâneos (portas 9000 a 9006).
- **Exclusividade Bidirecional**:
  - Servidores 9005 e 9006 (`:agendamento`) processam **exclusivamente** jobs de integradores tipo `agendamento` (100, 101).
  - Servidores 9000 a 9004 (genéricos) processam **apenas** jobs de convênio e **nunca** aceitam jobs de agendamento.
- **Tipos de Processamento por Worker Key**:
  - `local`: O worker processa apenas jobs pertencentes ao `user_id` da sua chave API.
  - `server`: O worker processa jobs do `user_id` e dos usuários vinculados por convênio/clínica.
  - `remoto`: O worker opera como Admin VPS e processa jobs de todos os usuários.

---

## 7. Validação de Prestador Unimed Goiânia (convênio 3)

### 7.1 Fluxo Híbrido (Hub → Worker → Hub)
- Na criação do Job (`POST /api/jobs/`, convênio 3), the Hub injeta `params.procedimentos_habilitados` consultando `public.procedimentos WHERE id_convenio=3 AND status='ativo'`.
- O worker `3-unimed_goiania/op/op1_consulta.py` consulta `getErrosSapia?cdGuia={cdGuia}` para cada guia e devolve `result_data.valida_prestador` no formato `{tipo_json, guias}`.
- O Hub (`guias_sync_service.py`, braço conv 3) persiste em `public.base_guias.valida_prestador`.

### 6.2 Estrutura do JSON `valida_prestador`
```json
{
  "tipo_json": "All Sucess" | "Thered" | "Null",
  "guias": {
    "<numero_guia>": {
      "codigo_procedimento": "<codigo>",
      "Vinculo_prestador": "Guia Válida" | "<mensagem_erro_unimed>"
    }
  }
}
```
**Regras case-sensitive (Gotchas do YAML):**
- `"All Sucess"` — manter exatamente assim (não corrigir).
- `"Thered"` — manter exatamente assim.
- `Vinculo_prestador` — V maiúsculo, p minúsculo.

### 6.3 Frontend
- `Importacoes.jsx`: coluna "Status Guias" com ícones `ShieldCheck`/`ShieldAlert`/`ShieldOff` (lucide-react); modal de detalhes ao clicar; badge **"⚠ Capturada por outro prestador"** na coluna Rotina para jobs de captura com esse resultado (ver seção 8.3).
- `BaseGuias.jsx`: coluna "Validação" com ícone + tooltip nativo (`title=`).

---

## 8. Guias Multiprestador e Captura por Outro Prestador (2026-08-15)

### 8.1 Configuração por Convênio (`public.convenios.guias_multiprestador`)
Define se o **saldo da guia pode ser compartilhado entre diferentes `cod_prestador`**:
- **`true` (multiprestador)** — ex.: **Unimed Goiânia (3)**: o saldo da guia é compartilhado entre prestadores, dependendo apenas de existir relação carteirinha↔prestador.
- **`false` (restrito)** — ex.: **IPASGO e demais**: a guia é de uso exclusivo do `cod_prestador` de origem. Mesmo que o paciente possua relação carteirinha/`user_id`, **prevalece o `cod_prestador` da guia** — o saldo NÃO é compartilhado com outros prestadores.

A flag impacta: (a) a vinculação guia↔agendamento (trigger, ver `docs/vinculacao_guias_agendamentos.md`); (b) o comportamento da captura (op2) no worker; (c) é injetada nos `params` de todo job pelo Hub (`_enrich_params_with_convenio_config`).

### 8.2 Guia Capturada por Outro Prestador (comportamento do portal)
No portal Unimed, quando uma guia está capturada por **outro** `cod_prestador`, ela simplesmente **não é exibida** para os demais prestadores. O endpoint `getErrosSapia` NÃO detecta captura — apenas a inexistência da guia. Por isso:

### 8.3 Fluxo Captura (op2) × Multiprestador
1. Job de captura (op2) não localiza a guia no grid do portal.
2. Se `params.guias_multiprestador = true`: o worker **não** lança `PermanentError`; retorna item com `status: "Capturada por outro prestador"` (+ `detalhe` e `multiprestador: true`).
3. O Hub, ao consumir o resultado (`guias_sync_service._split_capturadas_por_outro_prestador`):
   - **NÃO** grava a guia como capturada (item removido do upsert);
   - **cria JOB de consulta** (`rotina="consulta_guias"`, `depending_id` = job de origem, reaproveitando credenciais dos params) para re-sincronizar as guias da carteirinha;
   - conta em `capturadas_por_outro_prestador` no resumo de sync.
4. Se `guias_multiprestador = false`: comportamento antigo preservado (`PermanentError` — guia não localizada).
5. Frontend exibe badge **"⚠ Capturada por outro prestador"** na listagem de jobs (Importacoes).

---

## 9. Prazo PEI Configurável (`public.convenios.prazo_pei_dias`) (2026-08-15)

- Prazo em dias da **validade do PEI** (`data_autorizacao + prazo`), configurável por convênio no painel **Gestão de Convênios** (select 30–365, step 30; default histórico 180).
- Afeta **dois pontos** que eram hardcoded:
  1. **Hub** — `pei_service._calcular_validade_pei` (era fixo 180 dias; fallback 180 se prazo nulo/fora de 30–365; PEI só calcula para convênios com `pei_automatico`).
  2. **Scraper Goiânia** — cutoff de paginação da `op1_consulta` (era fixo 270 dias): guias anteriores a `hoje - prazo` param a varredura. O valor chega via `params.prazo_pei_dias` (default do worker: 270).
- Injeção: `job_service._enrich_params_with_convenio_config` adiciona `prazo_pei_dias` e `guias_multiprestador` aos params de todos os jobs (idempotente, com cache por convênio em loops grandes).

---

## 10. Cron Diário de Carteirinhas por Integrador (`public.cron_configs`) (2026-08-15)

Adaptação do cron do `clmf_hub_basic` (criava jobs para todas as carteirinhas do convênio 3 às 23:01), generalizada por integrador e **configurável via painel admin** (aba "Agendamentos / Cron" em Gestão de Integradores).

### 10.1 Regras
- Para cada integrador habilitado, cria jobs da `rotina` configurada (default **`op1_consulta`** — sem relação com CLMF) para **todas as carteirinhas** `status='ativo' AND is_temporary=false` dos convênios com `id_integrador` correspondente.
- Jobs agrupados por `(user_id, id_convenio)` para enriquecimento de credenciais (`user_convenios`); **grupos sem credencial são pulados** (log `[CRON]`).
- **`ultimo_run` guardado no banco** (superior ao global em memória do clmf: idempotente após restart — não duplica jobs no mesmo dia).
- **Catch-up**: se o backend estava fora no horário agendado, executa ao subir (agora ≥ horário E `ultimo_run` < hoje).
- **Timezone explícita** por config (`fuso`, default `America/Sao_Paulo`) — o servidor Render roda em UTC.
- Loop `run_cron_loop` (60s) no startup do Hub; painel permite habilitar/desabilitar, editar horário/rotina e **"Executar agora"**.
- **NÃO** importa a etapa de limpeza de guias do clmf (`DELETE` de `pei_temp`/`patient_pei`/`base_guias`) — o `base_guias` aqui é multi-tenant.
- Seed inicial: integrador **3 (Unimed Goiânia)** habilitado às **23:01** (replica o comportamento do clmf).

---

## 11. Corpo Clínico: Abas e Vínculos N:N (2026-08-15)

### 11.1 Abas (Frontend)
Página Corpo Clínico dividida em **Profissionais | Médicos** (por `tipo_profissional`); a criação em cada aba fixa o tipo; médicos destacam conselho/registro e situação CRM; profissionais destacam área.

### 11.2 Modelo de Vínculos (migration 0097)
- `corpo_clinico.id_area` — FK para `areas_atuacao` (a coluna textual `area` é mantida por compat; **`id_area` é a fonte da verdade**; backfill 100% aplicado — catálogo ampliado com Assistente Terapêutico, AT/ABA, Avaliação Neuro e Nutrição).
- N:N **`corpo_clinico_areas`** — áreas de atuação do profissional (múltiplas).
- N:N **`corpo_clinico_convenios`** — convênios atendidos.
- N:N **`corpo_clinico_procedimentos`** — procedimentos habilitados (refinamento explícito sobre o derivado áreas∩convênios, pois `procedimentos` já possui FK para `areas_atuacao` e `convenios`).
- N:N **`corpo_clinico_users`** — um profissional pode vincular a **mais de um user_id** (multi-tenant).

### 11.3 Endpoints
- `GET /api/agendamentos/areas` — catálogo de áreas ativas.
- `GET/PUT /api/agendamentos/profissionais/{id}/vinculos` — leitura e **substituição transacional** (replace atômico) dos 4 vínculos; ao salvar áreas, sincroniza `id_area`/`area` com a 1ª área.

---

## 12. Corpo Clínico × CRM — Importação de Médicos
- Médicos (`tipo_profissional='medico'`) podem ter `id_profissional=NULL` (importados via consulta CFM/CRM nacional); são globais (visíveis a todos os usuários na listagem).
- Campos CRM: `situacao` (ativo/inativo/cancelado) e `atualizado_crm` (timestamp da última consulta ao CFM).


## 13. Estratégia de Integradores tipo Agendamento (2026-08-25)

Ref: `docs/plano_integradores_agendamento.md` (implementado) e `docs/runbook_integradores_agendamento.md`.

- **Vínculo User↔Integrador com enforcement**: `user_integradores` (ids no espaço W = `worker.integradores`) passa a ser checado em runtime pelas OPs de portal (`/agendamentos/sincronizar`, `confirmar-portal`, `registrar-falta-portal`, `remover-falta-portal`). Sem vínculo → 403. Admin bypass; sub-usuário herda os vínculos do gestor (`get_effective_user_id`).
- **Catálogo canônico**: `worker.integrador_operacoes.operacao_canonica` (espelho em `public`). Canônicas do 101: `sincronizar_agendamentos`(op1), `consultar_carteirinha`(op2), `confirmar_agendamento`(op3), `registrar_falta`(op4), `remover_falta`(op5), `atualizar_rc`(op6). Do 100: `importar_pacientes`(op1), `atualizar_data_pts`(op4), `importar_corpo_clinico`(op5), `baixar_faturados`(op6), `consultar_documentos`(op7), `importar_catalogo`(op_catalogo), `sincronizar_agendamentos`(op9), `confirmar_agendamento`(op10), `registrar_falta`(op11), `remover_falta`(op12). Escrita da agenda ativa por catálogo; falta sem vínculo no de-para → 422 (plano: `docs/plano_evoluir_implantacao_ops.md`).
- **Strategy pattern**: `backend/services/integrador_strategy/` (`base`, `canonico`, `registry`, `clmf`=101, `evoluir`=100, `NullStrategy`). As rotas falam OP canônica; a estratégia traduz para a rotina física via catálogo e monta os params (paridade 1:1 com as rotas antigas hardcoded 101).
- **Consumo de resultados**: `guias_sync_service.sync_completed_worker_jobs` delega à estratégia do integrador resolvido por `convenios.id_integrador` (handlers `_consume_evoluir`/`_consume_aba_clmf` extraídos 1:1; sem hardcode de id no dispatch).
- **Bloqueio em 3 camadas**: hub 403 + UI oculta botão (`GET /api/integradores/meus`); backend_worker 422 na criação de job com rotina não ativa no catálogo (só para integradores tipo agendamento); Local_worker guarda no dispatch (`dispatcher.py`) e marca job `error` sem consumir servidor Selenium.
- **Dispatcher data-driven**: `pick_server` resolve `tipo_operacao` por `job.id_convenio → convenios.id_integrador → worker.integradores` (cache TTL 5min, fallback legado por um ciclo). Fim do hardcode `(100, 101)` — convenio 21 agora roteia pelo integrador 3 corretamente.
- **Espaços de ID unificados (migrations 0102/0103)**: `public.integradores.id_integrador` realinhado ao espaço W (`= id_convenio`), tornando a FK de `user_integradores` verdadeira; backfill de vínculos criou 1→101 e 14→100. Auditoria: `backend/scripts/audit_integrador_ids.py`.


## 14. Integrador CAESAN — Convênio 16 ↔ Integrador 102 (2026-09-30)

Ref: `docs/plano_caesan.md` · fluxos por OP: `Local_worker/docs/fluxos/102-caesan/` · migrations 0109/0110.

### 14.1 Espaços de ID e envelope de integrador
- **Convênio** `id_convenio=16` (public 'CAESAN'): vai no job (`worker.jobs.id_convenio`), credenciais (`user_convenios` 14 e 15 habilitados) e dropdown.
- **Integrador** `id_integrador=102` (worker; sequência própria: 1,2,3,6,8,9,21,31,100,101,**102**) — dono das rotinas, cadastradas em `worker.integrador_operacoes` (102): `op1_autorizacao`, `op2_consultar_guia` (+ `op0_login` interna).
- **Relação 1:N** `convenios.id_integrador=102 WHERE id_convenio=16` — nunca hardcode.
- **Envelope de integrador**: o hub carimba `params["id_integrador"]` em `_send_jobs_to_worker` (`job_service._stamp_id_integrador`); a ponte `backend_worker._create_job_db` completa o carimbo em paths diretos (mesma lookup de `convenios.id_integrador`); o `server.py` do Local_worker extrai o carimbo e o `factory.py` despacha por `id_integrador` (102 → pacote `102-caesan`; fallback legado por id_convenio). Credenciais continuam resolvidas pelo `id_convenio` do job.

### 14.2 Catálogo de OPs (integrador 102)
- `op1_autorizacao` — Solicitação de autorização SP-SADT no portal prestador (`www.caesan.com.br/sp-sadt/`); resultado pendente → `solicitacoes`.
- `op2_consultar_guia` — Consulta de status no webservice BIOS (`ws2.bios.inf.br/wsbios/service/V1`, payload fixo `{"coddao":490,...,"parametros":["W8",<guia>,<prestador>]}`); Autorizado → `base_guias`, Pendente/Negado → `solicitacoes`.
- `op0_login` — interna (não catalogada), executada automaticamente pelo `process_job` quando fora do domínio CAESAN.

### 14.3 Strategy de solicitação (form individual)
- Pacote `backend/services/solicitacao_strategy/` (`base`/`registry`/`caesan`): a rotina canônica **`solicitar_autorizacao`** no `POST /jobs/` é direcionada ao integrador do convênio via `convenios.id_integrador` (102 → rotina física `op1_autorizacao`), com validação de credenciais (400), injeção de `login/senha_criptografada/cod_prestador/webhook_url` e criação da `Solicitacao` pendente vinculada ao job (padrão IPASGO). Convênios sem strategy (IPASGO etc.) seguem o fluxo legado — sem regressão.
- Nova rota `POST /api/jobs/import/caesan-autorizacoes` (xlsx/csv): 1 job OP1 por linha da planilha (aba `modelo_csv`), pelo mesmo caminho da strategy (DRY). Técnica 'Convencionais'→tabela 22; 'Especiais'→tabela 00.
- Frontend: `NovaSolicitacaoModal` envia `solicitar_autorizacao` p/ convênio 16 (caminhos: form individual ou planilha em Importações).

### 14.4 Unicidade de carteirinha por convênio (migration 0110)
- `uq_carteirinha_user_id (carteirinha, user_id)` → índice único `uq_carteirinha_conv_user (carteirinha, COALESCE(id_convenio,0), user_id)` (estilo `uq_guia_conv_ter_cart`/0066): mesmo nº de carteirinha pode existir em convênios distintos (itens sem relação); dentro do mesmo convênio continua único.
- Ajustados: ORM (`backend/models.py`, `Local_worker/Worker/models.py`), `bulk_insert_carteirinhas` (ON CONFLICT por inferência do índice) e `routes/carteirinhas.py` (dedup do upload e checagem do POST por `(carteirinha, convenio)`).

### 14.5 Credenciais (dados sensíveis fora de migrations)
- Migration 0109 cria apenas estrutura/catálogo/habilitações. As credenciais sobem via `backend/scripts/seed_caesan.py` (login `8016249`, cod_prestador `8016249`, senha Fernet; env `CAESAN_*` sobrescreve) — registrado apenas para user 14 (Evoluir).


## 15. Padronização TISS — Cadeia de guias externas e pipeline canônico (2026-12-13, plano E5/E6)

### 15.1 Pipeline canônico (headers opcionais, modelo item-first preservado)
- **Headers 0128**: `solicitacao_pedidos` (1 por guia operadora×convênio) → `autorizacoes` (1:0..1 por pedido, status AUTORIZADA/PARCIAL/NEGADA/CANCELADA) → `guias` (documento TISS, senha única por convênio). FKs nullable nas linhas: `solicitacoes.pedido_id/autorizacao_id`, `base_guias.autorizacao_id/guia_documento_id`, `faturamento_lotes.guia_documento_id`. `base_guias`/`solicitacoes` permanecem nível item (fonte operacional; 99,5% 1 procedimento).
- **Execução = view derivada** `execucoes_por_guia` (agendamentos válidos × apresentações); `sessoes_realizadas` congelado (nunca gravar).
- **Versão TISS por vigência** (`config_tiss_convenio`): nunca sobrescreve histórico; seed IPASGO 3.05.00/SENHA_DIA (o que o portal valida hoje).

### 15.2 Cadeia idempotente de guias externas (`services/solicitacao_externa_service.py`)
- Gatilho: `bulk_upsert_guias_from_json` processa guia **autorizada** sem `autorizacao_id` → `garantir_cadeia_tiss(db, guia, origem="EXTERNA_PORTAL")` (savepoint por guia; erro em uma guia NUNCA derruba o job — padrão de metadados do projeto).
- Idempotência (QA_IPASGO_EXT_01–03): get-or-create por chave de negócio — documento por senha×convênio (fallback nº operadora), pedido por nº operadora×convênio, autorização por pedido (fallback senha), `solicitacoes.origem=EXTERNA_PORTAL` **apenas quando não existe solicitação da plataforma** (neste caso só vincula as âncoras).
- Reprocessar qualquer job/sync não duplica nada (verificado com job real 31718 e re-run do backfill).

### 15.3 Cronologia TISS (CHECKs 0127) e o comportamento do portal IPASGO
- **Fato (D3 fechado)**: o portal/captura IPASGO reporta `data_solicitacao` = dia da CAPTURA, frequentemente **posterior** à autorização (28/42 itens do job 31718). Os 4 CHECKs (`solicitacao ≤ autorização ≤ validade` em base_guias/solicitacoes) protegem linhas novas/updates.
- **Regra de runtime**: `datas_saneadas_val(dsol, daut)` → `sol := min(sol, aut)` aplicada no **record** do sync (`guias_sync_service.py`) antes de qualquer INSERT/UPDATE — vale para todos os convênios. Sem isso, jobs reais são quarentenados (`chk_base_guias_cronologia`).
- Histórico local já saneado (3.260 base_guias + 1.813 solicitacoes) e CHECKs `VALIDATE`d no local; em produção o saneamento/VALIDATE é etapa E9.

### 15.4 Faturamento TISS (checklist → XML → rotas)
- `GET /api/tiss/lote/{n}/validar` → `validacoes_pre_faturamento.validar_lote_tiss` (V1 versão vigente · V2 registro ANS · V3 CNES · V4 profissionais/área · V5 cronologia · V6 senha · V7 beneficiário · V8 TUSS numérico · V9 centro de custo 4.03.00). Read-only.
- `POST /api/tiss/lote/{n}/xml` → `xml_tiss_service.gerar_xml_lote_tiss`: adapter por versão de `config_tiss_convenio`; 3.05.00 usa o gerador provado `scripts/gerar_xml_tiss_lote.py` (ISO-8859-1, MD5, ≤100 guias/mensagem) + validação XSD local; registro ANS do banco (fallback 424188 IPASGO); CNES de `user_convenios.cnes` (V3 sinaliza vazio).
- `GET/PUT /api/tiss/config` — vigências por convênio (PUT admin-only; nova vigência encerra a anterior no dia anterior — histórico nunca sobrescrito).
- `GET /api/tiss/tabela38` e `GET /api/tiss/cbo` — domínios controlados ANS Tabela 38 (motivos de glosa) e CBO de ocupações da saúde.
- **Portabilidade do XSD (`services/xml_tiss_service.py`)**: busca o XSD `3.05.00` em `TISS_XSD_3_05_00` → `backend/resources/xsd/V3_05_00/tissV3_05_00.xsd` → espelho local `FacTiss`; caso o arquivo XSD externo não esteja presente no host (ex.: container Linux/Render), valida que todos os XMLs gerados são bem-formados (`lxml.etree.parse`) com hash MD5 calculado (`xsd_disponivel=false`), sem falhar com HTTP 500.

### 15.5 Frontend TISS e Captura Operacional (E7/E8 + Padronização Master→Itens)
- **Menu `Autorizações` (`BaseGuias.jsx`, `AutorizacaoDetalheModal.jsx`, `AutorizacaoItens.jsx` + `GET /api/guias/` e `GET /api/guias/detalhe`)**:
  1. **`Solicitações`** (`/guias?aba=solicitacoes`, `agrupar=true`): 1 linha por Solicitação + ícone `Eye` para visualizar os **Itens da Solicitação**;
  2. **`Autorizações`** (`/guias?aba=autorizadas`, `agrupar=true`): 1 linha por Guia/Senha autorizada + ícone `Eye` para visualizar os **Itens da Guia** (procedimento, quantidades, saldo, status e sessões executadas);
  3. **`Autorização Itens`** (`/autorizacoes/itens`, `agrupar=false`): página dedicada aos itens individuais das senhas/guias autorizadas, com filtro por código/nome de procedimento, guia, senha e origem TISS.
  - Em todas as visões: `OrigemBadge` (`Portal`, `Plataforma`, `Importação`), identificadores distintos (Operadora, Prestador, Principal e Senha), badge `Parcial` e estados explícitos de loading/vazio/erro.
- **Menu `Faturamento` → `Execuções` (`Execucoes.jsx` + `routes/execucoes.py`, `GET /api/execucoes/` e `/api/execucoes/export`)**: página dedicada à etapa `EXECUCOES` do pipeline TISS, listando itens/sessões executadas com KPIs clicáveis, vínculo à guia/senha autorizada (com modal `Eye` dos itens da guia) e vínculo ao lote de faturamento (`Lote #N`), expondo `itens_procedimento` preparado para a fase futura `agendamento_itens` (§0.3).
- **Faturamento / Lotes (`LoteItens.jsx`, `GestaoLotes.jsx` e `TissChecklistPanel.jsx`)**: badge de versão TISS vigente no cabeçalho do convênio/lote, atalho `TISS / XML` na lista de lotes e painel completo em `LoteItens.jsx` com checklist `V1`–`V9`, pendências de anexo (`pendencias_anexo` + atalho `Filtrar sem anexo`), override opcional de CNES e geração de XML TISS.
- **Administração e cadastros TISS**:
  - `GestaoConvenios.jsx` (aba `Padrão TISS / ANS`): gestão de `Registro ANS` por convênio, vigências TISS/TUSS, política de agrupamento de guia e `opcoes.centro_custo` (`4.03.00`), preservando todo o histórico de vigências;
  - `Credenciais.jsx`: captura de `CNES`, `CBO`, `Conselho`, `Nº Conselho`, `UF` e `Nome Executante` em `user_convenios`;
  - `Carteirinhas.jsx` / `EditCarteirinhaModal.jsx`: captura gradual de `CNS` (15 dígitos) e `Validade da Carteirinha`;
  - `RecursoGlosa.jsx`: vínculo opcional de justificativas ao código ANS **Tabela 38** (`codigo_tabela38`).
- **QA reproduzível**: `ENV_FILE=.env_local python scripts/qa_e6_tiss.py` e `ENV_FILE=.env_local python scripts/qa_e8_tiss.py` (`31/31 PASS`, relatório em `docs/padronizacao_TISS/relatorio_QA_E8_TISS.md`).

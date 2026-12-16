# Plano de Estratégia — Mapeamento Multi-Tenant de Entidades das Integrações de Agendamento

| | |
|---|---|
| **Versão** | 1.1 |
| **Data** | 2026-12-15 |
| **Status** | **Fase 1 implementada (DEV-01..09 ✅) e QA local 7/7 PASS (2026-12-16)** — migrations aplicadas no LOCAL; produção pendente de autorização expressa do PO (D11 etapa 7, runner `apply_migration_f1_mapeamento_prod.py` pronto) |

**Revisões**

| Revisão | Data | Mudanças |
|---|---|---|
| 1 | 2026-12-15 | Versão inicial (D1–D9, modelo de dados, pipeline, roadmap) |
| 2 | 2026-12-15 | **v1.1** — semântica dos schemas worker/public e "integrador tipo agendamento ≠ convenio" (§2.6, D10); política de migrations local-first com produção só após autorização expressa (D11); escala corrigida (6–10 integradores tipo agendamento + o próprio; tipo convenio ilimitado); tasks DEV/QA da Fase 1 no padrão do projeto (§8.1–§8.5) |
| 3 | 2026-12-16 | Fase 1 executada: DEV-01..09 ✅; QA-01..06 e QA-08 PASS no local (`scripts/qa_f1_mapeamento.py` 7/7); QA-07 validado (gate dry-run local SKIP / produção PENDENTE, read-only); ajuste de snapshot QA-04 (`nome_externo` reflete a última visão do portal) |
| 4 | 2026-12-16 | **Fase 2 (parcial)**: DEV-12 ✅ (`0136` procedimentos.user_id, local), DEV-13 ✅ (fim do user_id=14/UF=GO), DEV-10 ✅ (catálogo Evoluir: `0137` + op worker + strategy + consumer, smoke local verde). **DEV-11 bloqueado** — portal Evoluir não expõe endpoints de agenda (sondagem /api/* no backlog E1). Regressão QA-F1 7/7 PASS. Produção intocada |
| 5 | 2026-12-16 | **Fase 3 (passo 1)**: D10 `0135` aplicada no local — vínculo convenio↔integrador opcional (`public.integradores`/`integrador_operacoes.id_convenio` nullable; papéis dos schemas definidos pelo PO registrados); D8 passo 1 `0138` no local — `agendamentos.id` surrogate + `id_integrador` (backfill 101 em 20.728 linhas) + unique composto guard; op1 grava `id_integrador=101`. Regressão QA-F1 7/7 PASS. Pendentes da Fase 3: troca final de PK (D8), jobs.id_convenio nullable (D10 médio prazo), HMAC webhooks. Produção intocada |
| 6 | 2026-12-16 | **Fase 3 (passo 2)**: **HMAC no canal worker→hub** — `webhook_security.py` (9 rotas protegidas: webhook/result/partial/goiania + fallback global), `hub_sign.py` no worker (post_hub assinado), modo compat sem secret (rollout gradual via env `HUB_WEBHOOK_HMAC_SECRET` nos dois lados). Smoke de segurança verde (401 em replay/assinatura errada/ausente; interop worker↔hub OK); regressão QA-F1 7/7. Credenciais-fora-de-params deferido (vault). Produção intocada |
| 7 | 2026-12-16 | **GATE F1→F3 EXECUTADO (autorização expressa do PO)**: 6 migrations aplicadas em **produção** (`migrations_log` 117→123) com snapshot pré-escrita + dry-run + pós-verificação 100% verde (backfill 20.728/20.728=101, seeds de paridade, D10 nullable, D8 surrogate+guard). Incidente 0131 (tabela pré-existente de create_all sem UNIQUE) resolvido com bloco de reparo idempotente + constraint no ORM. Pendências operacionais: deploy do código, ativação HMAC, `HUB_PARAMS_SEM_CREDENCIAIS` após estabilidade |
| **Escopo** | Estratégia e modelo de dados do de-para entre entidades de sistemas de agendamento externos (Evoluir, ABA CLMF e futuros) e as entidades canônicas do HUB, por tenant. Inclui comportamento por tenant e o posicionamento do sistema próprio futuro. |
| **Relacionados** | `docs/plano_integradores_agendamento.md` (estratégia de integradores e espaços de ID), `docs/plano_de_implantacao_arquitetura.md` (isolamento/RLS/segurança), `fluxos.md`, `docs/vinculacao_guias_agendamentos.md`, `docs/api_integration_guide.md` |

---

## 1. Contexto e problema

A HUB é uma plataforma **multi-tenant** que integra sistemas de agendamento de terceiros (Evoluir, ABA CLMF hoje) para automatizar agendamentos, guias (TISS), carteirinhas e faturamento.

**Meta de escala:** **6 a 10 integradores tipo "agendamento"** (sistemas de terceiros) **+ o sistema próprio** (quantidade variável conforme demanda). Para **integradores tipo "convenio" não há limite** — novos portais serão implantados conforme surgirem (D1). O sistema próprio futuro substituiria parte do uso de terceiros, mas os integradores de terceiros permanecem suportados indefinidamente (D7). Cada sistema externo mantém **seus próprios IDs e nomes** para unidades, áreas, convênios, procedimentos e profissionais. Ao ativar uma integração para um tenant, o HUB precisa relacionar cada entidade externa à entidade canônica do tenant — mas os nomes/IDs **não são padronizados** entre sistemas:

- "UNIMED GOIANIA" vs "Unimed Goiânia" vs "Unimed Goiânia Guia"
- "SULAMERICA" vs "Sulamérica" vs "Sul america"
- IDs numéricos em um portal, UUID em outro (`agendamentos.id_paciente` já é TEXT por isso — migration `0061_id_paciente_to_text.sql`)

Perguntas respondidas por este plano:

1. **Onde residem os cadastros?** HUB centraliza e relaciona ao tenant, ou backend por tenant?
2. **Como mapear corretamente** cada convênio/procedimento/área/unidade ao tenant quando não há nome/ID padrão?
3. **Como expressar comportamentos por tenant** — cria job ou não; ações que existem em um integrador e não em outro?
4. **Qual a sequência** de implementação (Evoluir → CLMF → sistema próprio)?

**Decisões já aprovadas (input do gestor, 2026-12-15):**
- Entregável desta etapa: **documentação e análise completa** (sem código ainda).
- De-para: **tabela genérica única** (`integracao_mapeamentos`).
- Convênios: **globais na HUB (registro_ANS como chave universal) + vínculos por tenant**.

---

## 2. Diagnóstico do estado atual (as-is)

### 2.1 Modelo de tenancy atual

- **Tenant = User "gestor"** (`users` com `perfil='gestor'`); sub-usuários via `parent_user_id`. O tenant efetivo é resolvido por `get_effective_user_id` (`backend/dependencies.py:144`).
- **Single database, shared schema, discriminador `user_id`** em todas as tabelas de negócio. Isolamento enforceado **só na aplicação**; RLS ativado mas simbólico (`backend/migrations/0066_indices_unique_rls.sql:83-86` — `USING (true)` para role `postgres`).
- Autenticação: JWT + fallback API key por usuário (`backend/dependencies.py:44-99`).
- O plano de implantação de arquitetura (`docs/plano_de_implantacao_arquitetura.md`) já define o alvo: RLS real, roles dedicadas (`hub_app`/`worker_app`), separação hub/worker, HMAC nos webhooks.

### 2.2 Como o mapeamento de entidades funciona hoje — 4 mecanismos ad-hoc

**Não existe tabela genérica de de-para** (varredura completa dos 130 migrations e dos modelos confirma). O que existe:

1. **Adoção de IDs externos como IDs canônicos** — `convenios.id_convenio`, `unidades.id_unidade`, `agendamentos.id_agendamento` são os IDs do portal externo.
2. **`convenios.id_integrador`** — única coluna de mapeamento real (Convênio → integrador), admin via `GET/PUT /api/convenios/{id}/integrador-mapping` (`backend/routes/convenios.py:328,384`).
3. **Códigos externos por operadora em colunas avulsas** — `corpo_clinico.codigo_ipasgo`, `codigo_amil`, `codigo_amil_por_cbo` (JSONB; `backend/models.py:541-548`).
4. **Tabela de tradução de OPERAÇÕES (não entidades)** — `integrador_operacoes.operacao_canonica` (migrations `0085`, `0103`; `backend/services/integrador_strategy/canonico.py`): traduz rotina física ↔ nome canônico cross-integrador.

Inventário por domínio:

| Entidade | Cadastro atual | ID externo hoje | Matching atual | Evidência |
|---|---|---|---|---|
| **Convênio** | `convenios` global; PK = ID do portal de convênio | `KNOWN_IDS` hardcoded {3,6,8,9,21,31} | KNOWN_IDS → nome normalizado exato → **auto-create silencioso** de convênio novo; duplicado em 2 lugares | `backend/services/guias_sync_service.py:2470-2544` (KNOWN_IDS :2488-2495, auto-create :2541-2544); `_sync_aba_clmf_op1:2549` (resolve_conv_fast :2570) |
| **Procedimento** | `procedimentos` por convenio (`id_convenio` FK), **sem coluna de ID externo e sem user_id** | código externo só como texto livre no agendamento (`cod_procedimento_fat/aut`) | **nenhum** no sync — nunca reconciliado ao catálogo | `backend/models.py:472-484`; `agendamentos.cod_procedimento_fat/aut` (`models.py:653,656`) |
| **Área/Especialidade** | `areas_atuacao` global (`cbo`, `abrev`) | `abrev` ≈ abreviação CLMF (`AbrevEsp`) | `_resolver_profissional_por_area` (nome/abrev normalizado), só no caminho RC | `backend/models.py:502`; `Local_worker/Worker/101-aba_clmf/op/op6_atualizar_rc.py:171`; `backend/routes/jobs.py:1318` |
| **Unidade** | `unidades` por tenant (`user_id`), mas **`id_unidade` = ID externo CLMF** com unique `(id_unidade, user_id)` | `id_unidade` (1, 3, 5) | filtro hardcoded `{1,3,5}` **no scraper E no hub**; desconhecida → placeholder "Unidade #N" | `Local_worker/Worker/101-aba_clmf/config/constants.py:35`; `op1_importar_agendamentos.py:70`; `guias_sync_service.py:2644`; `backend/routes/unidades.py:56`; `backend/models.py:1239-1250` |
| **Profissional** | `corpo_clinico` por tenant (`user_id` nullable); `id_profissional` TEXT (Evoluir); códigos de operadora em colunas | `id_profissional` (Evoluir), `codigo_ipasgo/amil` | match `id_profissional + area` texto na importação Evoluir (**`user_id=14` hardcoded**, :1578/:1602); cascade AMIL código→CBO→CPF→conselho | `backend/models.py:519-557`; `guias_sync_service.py:1504-1605`; `backend/services/amil_faturamento_service.py:103` |
| **Paciente** | `carteirinhas` (não há tabela `pacientes`); `id_paciente` TEXT, `codigo_beneficiario` | `id_paciente`, `codigo_beneficiario` | cascade nome normalizado + convenio + tenant; fila de auditoria manual só para `codigo_beneficiario` | `backend/models.py:60-93,95-114`; `guias_sync_service.py:1290-1309` |
| **Agendamento** | snapshot denormalizado; **PK global `id_agendamento` = `schedule_id` externo** | `schedule_id`, `schedule_pacient_id`, `schedule_local_id` traduzidos no scraper | upsert `ON CONFLICT (id_agendamento)` **global** — colisão latente entre integradores/tenants; sem `user_id` no DDL original | `backend/models.py:632-660` (PK :637, `user_id` :635); `backend/migrations/0029_create_clinical_and_scheduling.sql:54-55`; `op1_importar_agendamentos.py:99-100`; `guias_sync_service.py:2701-2733` |

Matching auxiliar (fora do escopo do de-para, mas correlato): guia↔agendamento por triggers DB (`docs/vinculacao_guias_agendamentos.md`; migrations 0031/0033/0036/0100) e conciliação de faturamento com fila manual (`backend/routes/conciliacao.py`; migration 0052).

**Normalização** espalhada e duplicada (upper + NFD strip accents + trim) em pelo menos 3 pontos (`guias_sync_service.py:2484-2486, 2563-2566, 2579`; `routes/jobs.py`; `amil_faturamento_service`). **Não há fuzzy/similarity em lugar nenhum** — match é sempre exato.

### 2.3 Infraestrutura de comportamento por tenant que JÁ existe (e está correta)

| Mecanismo | O que faz | Evidência |
|---|---|---|
| `user_integradores` | quais tenants têm qual integrador habilitado; gating 403 em toda OP de agendamento. *Nota: a auditoria do plano de integradores registrou a tabela vazia no momento da auditoria — a infraestrutura existe, o rollout de habilitação por tenant é o que falta* | `backend/models.py:1123-1140`; `dependencies.py:182-238`; `routes/agendamentos.py:202,1454,1507,1567`; `docs/plano_integradores_agendamento.md` (l. 8) |
| `worker.integrador_operacoes` (+ espelho `public`) | catálogo canônico de OPs por integrador (`rotina` → `operacao_canonica`, `params_schema`, `ativo`); ausência/inativo = 403 | migrations `0085_integradores_schema.sql`, `0103_catalogo_canonico_operacoes.sql`; `integrador_strategy/canonico.py:47-63` |
| Strategy registry por `id_integrador` (espaço W) | cada integrador implementa criação/consumo de jobs; desconhecido/inativo → `NullStrategy` (403) | `integrador_strategy/registry.py:14-32`; `base.py` |
| `cron_configs` | cron por integrador (`enabled`, `horario`, `fuso`, `rotina`, `ultimo_run` para idempotência/catch-up) | migration `0098_cron_configs.sql`; `backend/services/cron_service.py` |
| `convenios` flags | `operacoes_habilitadas`, `modo_execucao`, `biometria`, `pei_automatico`, `guias_multiprestador`, `lote_periodo_tipo` | `backend/models.py:328-351` |
| `user_convenios` toggles | `auto_confirmar`, `auto_executar`, `auto_faturar` + credenciais Fernet por tenant×convênio | `backend/models.py:9-34` (toggles :25-27) |
| RBAC users | `perfil` + `permissoes` JSONB por sub-usuário | `backend/models.py:36-58` |

**Conclusão:** o gating de **ações** já é data-driven e escalável. Faltam exatamente duas peças: (a) o **de-para de entidades** por tenant×integrador; (b) **config por tenant×integrador** (hoje só existe ligado/desligado, sem granularidade de comportamento).

### 2.4 Dívida técnica correlata (vinculada às decisões D8/D9)

- **PK global de `agendamentos`** = `schedule_id` externo (`0029:55`), sem composição por integrador/tenant → colisão latente assim que 2 integradores sincronizarem agendamentos.
- **`user_id=14` hardcoded** na importação de corpo clínico Evoluir (`guias_sync_service.py:1578,1602`) — quebra a generalização multi-tenant.
- **Filtro de unidades `{1,3,5}` hardcoded** em duas camadas (`constants.py:35` e `guias_sync_service.py:2644`) — deve virar configuração do binding.
- **Webhooks sem autenticação** (`/api/jobs/webhook` `routes/jobs.py:2085`, `/{job_id}/result` :1785) e **credenciais viajam dentro de `job.params`** (`docs/api_integration_guide.md` "payload exaustivo") — endereçados no plano de implantação (HMAC/secrets).
- **Duplo espaço de IDs de integradores** (public serial vs worker canônico) — já alinhado por `0102`/`0103`; toda tabela nova deve seguir a mesma convenção (`UserIntegrador` usa FK `public.integradores.id_integrador` com nota de alinhamento W, `models.py:1123-1126`).

### 2.5 Síntese do gap

| Necessidade | Estado hoje |
|---|---|
| De-para de entidades por tenant×integrador | ❌ não existe (matching em código, exato, duplicado, com auto-create silencioso) |
| Fila de revisão manual de vínculos | ⚠️ só para `codigo_beneficiario` (`carteirinha_codigo_benef_auditoria`) e conciliação |
| Onboarding de integração que importe catálogos | ❌ não existe (unidades/convenios/procedimentos descobertos "no susto" no primeiro sync) |
| Comportamento por tenant além de liga/desliga | ❌ não existe (`user_integradores` sem config) |
| Escala para 6–10 integradores | ⚠️ infra de OPs/crons escala; entidades não |
| Sistema próprio futuro | ❌ sem modelo definido |

### 2.6 Semântica dos schemas — definição oficial (PO, 2026-12-15)

| Schema | Papel | Conteúdo |
|---|---|---|
| `worker` | **Canal de execução** — o que o Local_worker consulta para receber jobs | `worker.jobs` (fila), `worker.integradores` (registro canônico dos integradores, espaço W), `worker.integrador_operacoes` (catálogo executável de OPs: `rotina` ↔ `operacao_canonica`, `params_schema`), workers/heartbeat/prioridades |
| `public` | **Domínio/cadastros do HUB** | `convenios` (operadoras) e o vínculo **"qual integrador o convenio utiliza"** (`convenios.id_integrador`; espelho admin `public.integradores`), usuários/tenants, agendamentos, guias, carteirinhas e (proposto) `integracao_mapeamentos` |

**Integrador tipo agendamento NÃO é convenio.** São entidades distintas por definição de produto. O acoplamento atual é **histórico**, não intencional:

- A tabela do worker era `worker.convenios` (renomeada para `worker.integradores` na migration `0086`) — por isso os IDs do espaço W se alinham a IDs de convênios canônicos (`0102`).
- `public.integradores.id_convenio` é NOT NULL + UNIQUE (`models.py:1092`) — força cada integrador de agendamento a ter um "convênio de fachada" (`0073b_worker_convenio_aba_clmf.sql` criou o par do CLMF; Evoluir idem, `0084b_anchor_convenio_evoluir.sql`).
- `base.py:_id_convenio_canonico()` (`integrador_strategy/base.py:48-59`) exige o vínculo para criar o job — `worker.jobs.id_convenio` é obrigatório.

O desacoplamento é formalizado na decisão **D10**.

---

## 3. Decisões arquiteturais

### D1 — Backend único multi-tenant (não backend por tenant) ✅

**Decisão:** manter **um** backend HUB compartilhado, escalando por adição de strategy + scraper package, não por deploy.

**Justificativa:** a base já é single-database multi-tenant com discriminador `user_id` (§2.1); 6–10 integradores = 6–10 classes de strategy + catálogos, não 6–10 infraestruturas. Backend-por-tenant multiplicaria custo de deploy/monitoramento, fragmentaria versões e quebraria a economia da frota de workers compartilhada (o dispatcher global já faz claim de jobs de qualquer tenant). Isolamento contratual/security já tem resposta própria (RLS real — plano de implantação).

**Regra de exceção:** se algum cliente exigir isolamento infraestrutural, a resposta é **instância dedicada do MESMO deploy** (por ex. projeto Supabase + Render separados rodando o mesmo código), nunca fork de código.

**Consequências:** todo modelo novo nasce com `user_id` desde o DDL (a lição de `agendamentos`, §2.4).

### D2 — De-para genérico único: `integracao_mapeamentos` ✅ (aprovada)

**Decisão:** uma única tabela genérica de bindings, com coluna `entidade` (`convenio|procedimento|area|unidade|profissional|paciente`), chaveada por `(user_id, id_integrador, entidade, id_externo)` apontando para `id_canonico`.

**Justificativa (vs tabelas por entidade):** um único serviço de resolução, uma única fila de revisão, uma única UI, uma única auditoria; entidades e integradores novos não exigem DDL novo. Integridade do `id_canonico` (polimórfico, sem FK físico) é validada na aplicação — padrão já usado na casa (`permissoes` JSONB, `operacoes_habilitadas`, `codigo_amil_por_cbo`). Mitigação da ausência de FK físico em §5.5 e §9.

**Espaço de ID do integrador:** usar o **mesmo espaço do `user_integradores`** — FK `public.integradores.id_integrador` (alinhado ao espaço W desde `0102`/`0103`), mesmo padrão de `UserIntegrador` (`models.py:1123-1135`). O de-para **não depende** do vínculo integrador↔convenio (dívida histórica — §2.6/D10): integradores tipo 'agendamento' são referenciados diretamente pelo seu id.

### D3 — Convênios globais + vínculos por tenant ✅ (aprovada)

**Decisão:** `convenios` permanece **global** como registro de operadoras; `registro_ans` (já existe, `models.py:342`) é a **chave universal** de match; tenants vinculam via `user_convenios` (que continua guardando credenciais); o de-para do sistema de agendamento externo → convênio fica por `(tenant, integrador)`.

**Justificativa:** operadoras são entidades naturalmente compartilhadas ("Unimed Goiânia" deve ser uma só na plataforma); ANS dá match determinístico independente do nome que o portal use; evita migração grande e reescrita dos resolvers legados.

**Consequência:** o auto-create silencioso de convênios (§2.2) é proibido; convênio "novo" só nasce na fila de revisão (humano decide criar ou vincular).

### D4 — Referências globais vs cadastros canônicos por tenant

| Categoria | Entidades | Chave universal | Escopo |
|---|---|---|---|
| **Referência global** | `convenios` (ANS), `areas_atuacao` (CBO / `abrev`) | registro_ans; cbo/abrev | compartilhada entre tenants |
| **Cadastro canônico por tenant** | `unidades` (já por tenant), `corpo_clinico` (já por tenant), `procedimentos` (**ganha `user_id`** — hoje escopado só por convenio) | ver §5.3 | privada do tenant |

`procedimentos.user_id` é pré-requisito da onda Evoluir (Fase 2): hoje o catálogo de procedimentos é por convenio e o preço por convenio em `procedimento_faturamento` (`models.py:487+`); com `user_id`, o tenant passa a ter catálogo próprio sem colisão entre tenants que operam o mesmo convênio.

### D5 — Pipeline de resolução em 4 estágios (o coração do plano)

1. **Import/stage** — nova OP canônica `importar_catalogo`: o scraper do integrador lê unidades, áreas, convênios, procedimentos e profissionais do portal e o serviço importa como linhas `integracao_mapeamentos` com `status='pendente'` (snapshot de `nome_externo` + `payload_externo`). Roda na ativação da integração e em sync periódico (detecta catálogo novo/alterado).
2. **Auto-match determinístico** — para cada pendente, tentar auto-bind **somente** com regras estritas (§5.3): nome normalizado exato **e único** no escopo, preferindo chave universal (ANS, TISS/TUSS, CBO, CNES, conselho+registro+UF). Sucesso → `status='ativo', metodo='auto'/'exato'`. Ambíguo → `status='conflito'`.
3. **Fila de revisão manual** — pendentes/conflitos na UI (precedente de UX: `carteirinha_codigo_benef_auditoria`, `models.py:95`), com **sugestões** por trigram similarity (`pg_trgm`) — sugestão nunca auto-bind. Ações: vincular, criar-e-vincular, ignorar; em lote por entidade.
4. **Enforcement no sync** — o consumo de resultados resolve entidades **somente** pelo serviço de mapeamento. Entidade desconhecida → cria pendente + prossegue com placeholder tolerante (§5.4); **nunca trava o sync**; **nunca auto-create silencioso** (repeal do comportamento atual de `_normalize_and_resolve_convenio_id:2541-2544`).

### D6 — Comportamento por tenant: `user_integradores.config` JSONB

**Decisão:** estender `user_integradores` com `config JSONB` (default `{}`). A janela de capacidades do tenant passa a ser **catálogo ∩ habilitado ∩ config** — o tenant só pode **reduzir**, nunca ampliar (o que não está no catálogo do integrador é 403 para todos).

Chaves sugeridas (sem contrato fechado):

```json
{
  "auto_criar_jobs": true,              // se false, OPs só via botão manual
  "cron_habilitado": true,              // override do cron_configs por tenant
  "cron_horario": "06:00", "cron_fuso": "America/Sao_Paulo",
  "unidades_permitidas": ["1", "3", "5"],  // substitui ALLOWED_UNIT_IDS hardcoded
  "janela_agendamento_dias": 30,
  "acoes_desabilitadas": ["registrar_falta"]
}
```

**Justificativa:** reutiliza o mecanismo de gating existente (403 por catálogo + `user_integradores`) em vez de inventar feature flags; cron por tenant passa a ser possível sem migrar `cron_configs` (que continua sendo o default por integrador). Precedente de config JSONB na casa: `users.permissoes`.

### D7 — Sistema próprio futuro = mais um integrador, do tipo "nativo"

**Decisão:** o agendamento próprio será registrado como **integrador** (ex.: `id_integrador=110`, `tipo_operacao='agendamento'`, `tipo='nativo'`), com as mesmas infraestruturas: catálogo de OPs, `user_integradores`, crons, **e o mesmo de-para**. A diferença: sua strategy **não cria job de scraper** — escreve diretamente nas tabelas canônicas do HUB (é o produto), mantendo a mesma interface de consumo.

**Justificativa:** preserva um único modelo de domínio e uma única fila de revisão de mapeamento; tenants podem ter agendamento próprio E integrações de terceiros simultaneamente (ex.: migração gradual do Evoluir para o próprio); as APIs de terceiros continuam suportadas indefinidamente (D1).

### D8 — Correção do PK global de `agendamentos` (Fase 3)

**Decisão:** adicionar `id` surrogate (BIGSERIAL) como PK do HUB e transformar a identidade externa em unique composto `(user_id, id_integrador, id_agendamento)`, preservando a coluna `id_agendamento` para compatibilidade; consumers migram gradualmente para o surrogate. Backfill em duas migrations (adicionar coluna+índice, depois consolidar upsert por identidade composta).

**Justificativa:** a colisão é latente hoje (CLMF sincroniza; Evoluir sincronizará na onda 2). Alternativa "mudar o upsert para chave composta sem surrogate" também é aceitável de início, mas o surrogate é o estado final correto (referências de outras tabelas — `faturamento_lotes.agendamento_id`, `models.py:681` — ganham estabilidade).

### D9 — Dívida correlata endereçada por outros planos (referências, não re-plant)

- `user_id=14` hardcoded → derivar do `job.user_id` (Fase 2, junto da onda Evoluir).
- Webhook sem auth / credenciais em params → HMAC + secrets vault (`docs/plano_de_implantacao_arquitetura.md`).
- RLS real → já é o alvo do plano de implantação; a tabela nova já nasce compatível (`user_id` NOT NULL, §4.5).
- Duplo espaço P/W de integradores → manter a convenção `0102`/`0103` em toda nova tabela.

### D10 — Desacoplamento integrador↔convenio (dívida formalizada) ⏳

**Papéis dos schemas (definição do PO, 2026-12-16):**
- **`worker`** = **cadastro dos integradores** (`worker.integradores`, espaço W — sem `id_convenio`, já correto);
- **`public`** = as **relações**: `user_integradores` liga tenant (`user_id`) ↔ integrador tipo **agendamento**; e o vínculo **convenio ↔ integrador tipo convenio** (`convenios.id_integrador` + espelho admin `public.integradores`).

O relax do D10 atua apenas na **relação de convenio** no public — nunca cria/remove cadastro no worker.

**Semântica correta:** integradores tipo `'convenio'` representam operadoras/portais de convênio — o vínculo com `convenios` é essencial neles. Integradores tipo `'agendamento'` são sistemas de agendamento e **não são convenios** (§2.6): não devem exigir convênio de fachada.

**Plano:**

1. **Fase 1 (pragmático):** manter os placeholders existentes (`0073b` CLMF, `0084b` Evoluir); o de-para da Fase 1 não depende deles.
2. **Fase 3:** migration `0135_relax_integrador_convenio.sql` — `ALTER TABLE public.integradores ALTER COLUMN id_convenio DROP NOT NULL`, com validação na aplicação de que `tipo_operacao='convenio'` **sempre** tem vínculo (constraint funcional no serviço/admin) e `tipo_operacao='agendamento'` não exige; `base.py:_id_convenio_canonico` tolera NULL no domínio agendamento; a médio prazo `worker.jobs.id_convenio` vira nullable para rotinas de agendamento (ajuste em `base._criar_job`).
3. Rollback documentado (padrão N3): re-add NOT NULL após verificar nenhum NULL residuais.

### D11 — Política de migrations: local primeiro, produção só com autorização expressa ✅

**Regras permanentes** (normas N2–N4 de `docs/padronizacao_TISS/plano_implantacao_TISS.md`):

- **N2** — proibido `DROP TABLE/COLUMN` e `TRUNCATE` em migrations.
- **N3** — migration versionada e **idempotente** (`IF NOT EXISTS` / `ON CONFLICT` / guards), rollback documentado; migration aplicada **nunca é editada**.
- **N4** — aplicação **sempre** por script dedicado `apply_migration_*.py` com registro em `public.migrations_log`; nunca automática. **`backend/scripts/run_migrations.py` (runner full) é PROIBIDO contra produção** (histórico incompleto — 0085–0095 aplicadas manualmente no Supabase; `DEPLOY.md` §7).

**Fluxo obrigatório para toda migration deste plano** (0131, 0133, 0135, 0136, …):

| # | Etapa | Ferramenta/padrão |
|---|---|---|
| 1 | Escrever migration idempotente numerada com banner (objetivo/plano/dependências/rollback) | padrão `0103_catalogo_canonico_operacoes.sql` |
| 2 | **Aplicar NO LOCAL primeiro** | `docker compose -f docker-compose.db-local.yml up -d` (127.0.0.1:5433) + `ENV_FILE=.env_local` + `python backend/scripts/local_db/apply_all_migrations.py` (guard nativo: aborta se `DATABASE_URL` não apontar para localhost) ou runner seletivo local |
| 3 | Validar no local | `python backend/scripts/local_db/diff_schema_local_prod.py` (paridade), scripts QA, `pytest` |
| 4 | **Gate PO + QA** — revisão do diff e dos critérios de aceite; PO autoriza ("libera produção") | tasks §8.2/§8.3 |
| 5 | Snapshot pré-escrita de produção (schema + data + `migrations_log`) | padrão Gate E9 (`CHANGELOG` 2026-12-14) |
| 6 | Runner de produção no padrão de gate | novo `backend/scripts/apply_migration_<gate>_prod.py` moldado em `apply_migration_e9_tiss_prod.py`: **dry-run read-only por default**, grava **só com `--apply`**, transação por arquivo, `statement_timeout`/`lock_timeout` |
| 7 | **`--apply` em produção SOMENTE após autorização expressa do PO** (autorização registrada no `CHANGELOG`) | — |
| 8 | Pós-verificação | contagem `migrations_log` + scripts `validate_*` + QA de fumaça |

---

## 4. Modelo de dados proposto

### 4.1 `public.integracao_mapeamentos` (DDL completo — migration proposta `0131`)

```sql
CREATE TABLE IF NOT EXISTS public.integracao_mapeamentos (
    id              BIGSERIAL PRIMARY KEY,
    user_id         INTEGER NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
    id_integrador   INTEGER NOT NULL REFERENCES public.integradores(id_integrador) ON DELETE CASCADE,
    entidade        TEXT NOT NULL CHECK (entidade IN
                      ('convenio','procedimento','area','unidade','profissional','paciente')),
    id_externo      TEXT NOT NULL,            -- ID no portal externo; SEMPRE TEXT (precedente 0061)
    nome_externo    TEXT,                     -- snapshot do nome vindo do portal (auditoria/re-match)
    payload_externo JSONB,                    -- snapshot bruto opcional do item do catálogo
    id_canonico     BIGINT,                   -- PK da entidade canônica (polimórfico; validado na aplicação)
    metodo          TEXT CHECK (metodo IN ('auto','exato','manual')),  -- como o vínculo foi feito; NULL enquanto pendente
    status          TEXT NOT NULL DEFAULT 'pendente'
                      CHECK (status IN ('pendente','ativo','inativo','conflito')),
    observacao      TEXT,
    vinculado_em    TIMESTAMPTZ,
    criado_em       TIMESTAMPTZ NOT NULL DEFAULT now(),
    atualizado_em   TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_integracao_mapeamento UNIQUE (user_id, id_integrador, entidade, id_externo)
);

CREATE INDEX IF NOT EXISTS ix_mapeamento_pendentes
    ON public.integracao_mapeamentos (user_id, id_integrador, entidade)
    WHERE status IN ('pendente','conflito');

CREATE INDEX IF NOT EXISTS ix_mapeamento_canonico
    ON public.integracao_mapeamentos (entidade, id_canonico)
    WHERE id_canonico IS NOT NULL;

-- Sugestões na fila de revisão (nunca auto-bind)
CREATE EXTENSION IF NOT EXISTS pg_trgm;
CREATE INDEX IF NOT EXISTS ix_mapeamento_nome_externo_trgm
    ON public.integracao_mapeamentos USING gin (nome_externo gin_trgm_ops);
```

Notas:
- `id_externo` TEXT aceita numérico e UUID em uma única convenção (o projeto já pagou o preço disto com `0061`).
- `nome_externo` é snapshot **imutável** de quando o catálogo foi visto — permite re-matching depois de o vínculo ser corrigido, e auditoria de "o que o portal chamava naquela data".

### 4.2 Alterações correlatas

```sql
-- Migration proposta 0133 (Fase 1): comportamento por tenant (D6)
ALTER TABLE public.user_integradores
    ADD COLUMN IF NOT EXISTS config JSONB NOT NULL DEFAULT '{}'::jsonb;

-- Migration proposta 0136 (Fase 2 — Evoluir onda 2, D4):
ALTER TABLE public.procedimentos
    ADD COLUMN IF NOT EXISTS user_id INTEGER REFERENCES public.users(id) ON DELETE CASCADE;
-- Backfill: herdar do(s) tenant(s) ligado(s) ao convenio via user_convenios
-- (decisão de backfill documentada na PR da Fase 2)
```

`unidades` e `corpo_clinico` já são por tenant — nenhum DDL estrutural além do de-para. O filtro `{1,3,5}` migrate para `user_integradores.config.unidades_permitidas` (o scraper passa a receber a lista via `job.params`, resolvida do binding/config no hub).

### 4.3 Seeds iniciais (dentro da migration `0131`)

1. **Bindings `exato` dos KNOWN_IDS** para os tenants já operantes (replicar o de-para hoje hardcoded em `guias_sync_service.py:2488-2495`): para cada tenant com integrador CLMF habilitado, inserir bindings `entidade='convenio'` de `id_externo` (pagamento_id) → `id_convenio` para {3,6,8,9,21,31} com `metodo='exato', status='ativo'`. O resultado é que o comportamento atual fica **idêntico** — apenas muda de código para dados.
2. **Bindings de unidades existentes** de `public.unidades` para o integrador CLMF (`metodo='exato'`).
3. Convênios auto-criados historicamente por nome (os que não estão em KNOWN_IDS): **não** seedear como ativos — listar como pendentes na fila para revisão (o humano confirma; dados legados permanecem funcionando via resolver legado até a revisão — ver §7).

### 4.4 RLS (compatível com o plano de implantação)

A tabela nasce pronta para RLS real (quando roles dedicadas forem ativadas):

```sql
ALTER TABLE public.integracao_mapeamentos ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON public.integracao_mapeamentos
    FOR ALL TO hub_app
    USING (user_id = current_setting('hub.tenant_id', true)::int)
    WITH CHECK (user_id = current_setting('hub.tenant_id', true)::int);
```

(`hub_app` e `hub.tenant_id` são os nomes propostos em `docs/plano_de_implantacao_arquitetura.md`; ajustar lá quando implementar.)

---

## 5. Pipeline de resolução e matching

### 5.1 Serviço único — `backend/services/mapeamento_service.py`

Contrato (esboço, para guiar a implementação):

```python
def resolver(db, user_id, id_integrador, entidade, id_externo, nome_externo=None,
             contexto=None, registrar_pendente=True) -> Mapeamento | None
    # 1. Binding ATIVO por (user_id, id_integrador, entidade, id_externo) → retorna
    # 2. Auto-match determinístico (§5.3) → auto-bind ou conflito
    # 3. Sem match → INSERT pendente (id_externo + nome_externo) e retorna None
def vincular(db, id_mapeamento, id_canonico, metodo="manual", observacao=None) -> Mapeamento
def criar_e_vincular(db, id_mapeamento, dados_entidade) -> Mapeamento  # cria entidade canônica + vincula
def listar_pendentes(db, user_id=None, id_integrador=None, entidade=None) -> list
def sugestoes(db, mapeamento, limite=10) -> list  # trigram + chaves universais (só sugestão)
def reconciliar(db, user_id, id_integrador, entidade=None) -> dict
    # reprocessa entidades com placeholder usando os bindings agora ativos
```

### 5.2 Normalização padrão única

Extrair a função hoje duplicada para `backend/services/normalizacao.py::normalizar_texto` (upper + NFD strip accents + colapso de espaços + trim) e **deletar** as cópias locais em `guias_sync_service.py:2484-2486, 2563-2566`, `routes/jobs.py:1318` e `amil_faturamento_service.py`. Match é sempre sobre texto normalizado.

### 5.3 Regras por entidade (ordem = precedência do match)

| Entidade | 1ª chave (universal — match direto) | 2ª chave (determinística) | Escopo do match por nome | Auto-bind permitido? |
|---|---|---|---|---|
| `convenio` | `registro_ans` igual (se portal enviar ANS) | nome normalizado **exato e único** | convênios globais (D3) | sim, se único |
| `procedimento` | código TISS/TUSS igual | nome normalizado exato e único **dentro do convenio** | procedimentos do tenant (+convenio) | sim, se único |
| `area` | `cbo` igual | `abrev` igual → nome normalizado exato e único | áreas globais | sim, se único |
| `unidade` | (sem universal; CNES quando disponível via `unidade_prestador`) | nome normalizado exato e único | unidades **do tenant** | sim, se único |
| `profissional` | `conselho + registro + UF` iguais; `cpf` normalizado | `id_profissional` (quando o mesmo ID já existe no tenant) → nome normalizado exato e único | corpo clínico **do tenant** | sim, se único |
| `paciente` | `id_paciente` igual (+ convenio quando ambíguo) | cascade atual: nome normalizado + convenio + tenant | carteirinhas **do tenant** | manter política atual de cascade + auditoria |

- **Nome "exato e único"** = um único candidato no escopo com o texto normalizado idêntico; 2+ candidatos → `status='conflito'` (revisão manual).
- `metodo='exato'` quando veio de chave universal; `metodo='auto'` quando veio de nome.

### 5.4 Política de tolerância no sync (placeholders)

Um agendamento pode chegar com convenio/procedimento/profissional ainda sem binding. Regras:

1. O agendamento **sempre é salvo** (regra atual de "100% do JSON na tabela" permanece — `_sync_aba_clmf_op1`).
2. Campos resolvidos ficam com placeholder explícito (ex.: `id_convenio=NULL, nome_convenio=<nome do portal>`) e a pendência é registrada em `integracao_mapeamentos`.
3. Quando o binding fica ativo (auto ou manual), `reconciliar()` re-resolve os placeholders daquele `(tenant, integrador, entidade)` — idempotente, sem re-importar do portal.
4. Operações que **escrevem no portal** (confirmar, falta) exigem binding ativo da entidade — 403/422 orientado se pendente (jamais escrever no portal com entidade não vinculada).

### 5.5 Proibições permanentes ("regras de ouro" do mapeamento)

1. **Nenhuma resolução de entidade externa por nome em runtime sem passar pelo serviço** — match por nome é evento de import/auto-match, nunca um atalho dentro do consumer.
2. **Nunca auto-create silencioso** de convênio/procedimento/unidade no fluxo de sync (revoga o comportamento atual de `:2541-2544` e "Unidade #N" de `routes/unidades.py:56`).
3. **`id_externo` sempre TEXT**, chaves universais têm precedência sobre nome.
4. **Normalização em um único lugar** compartilhado.
5. **Binding manual (`metodo='manual'`) é soberano** — auto-match nunca sobrescreve; mudança exige nova revisão humana.
6. **Toda linha carrega snapshot** (`nome_externo`, `payload_externo`) — auditoria e re-match sempre possíveis.
7. **Sync nunca trava** por pendência de mapeamento; escrita no portal exige binding ativo.
8. **`user_id` NOT NULL** em toda tabela nova de domínio tenant (não repetir o `agendamentos`).

---

## 6. Onboarding de uma nova integração (passo a passo alvo)

1. **Cadastrar o integrador** em `public.integradores` + `worker.integradores` (seguindo a convenção de alinhamento de espaços das migrations `0102`/`0103`) com `tipo_operacao='agendamento'`.
2. **Seed do catálogo de OPs** em `worker.integrador_operacoes`: `importar_catalogo`, `sincronizar_agendamentos` e demais OPs com `operacao_canonica` correta.
3. **Implementar strategy** (`integrador_strategy/<nome>.py`) + registrar em `_STRATEGY_CLASSES` (`registry.py:14`) + scraper package em `Local_worker/Worker/{id}-<slug>/` (padrão atual de fábrica/dispatcher).
4. **Habilitar o tenant:** `INSERT user_integradores (user_id, id_integrador, config)` — aqui já se define `auto_criar_jobs`, `unidades_permitidas`, janelas etc. (D6).
5. **Rodar `importar_catalogo`:** scraper lê unidades/áreas/convênios/procedimentos/profissionais do portal → serviço cria pendentes (estágio 1 de D5).
6. **Revisar a fila:** pendentes agrupados por entidade, com sugestões; ações em lote; após vincular, `reconciliar()`.
7. **Habilitar operações operacionais + cron** para o tenant (`integrador_operacoes` já ativo por integrador; cron por `cron_configs` + override em `config`).
8. **Monitorar:** métrica de pendentes por `(tenant, integrador)` como indicador de onboarding (meta: pendentes → 0 antes de ligar automações).

Custo marginal de integrador novo após a fundação: **passos 1–4 + implementar o scraper/strategy** — sem DDL, sem serviço novo, sem UI nova.

---

## 7. Impacto nos fluxos existentes

| Fluxo | Hoje | Mudança | Fase |
|---|---|---|---|
| `_normalize_and_resolve_convenio_id` (carteirinhas/guias legados) | KNOWN_IDS + nome exato + auto-create | **Inalterado** durante transição (legado global, sem tenant no contexto); quando migrado, delega ao serviço com bindings do tenant efetivo + fallback legado enquanto houver registros sem binding | migração só depois da Fase 2 validada |
| `_sync_aba_clmf_op1` (agendamentos CLMF) | resolve_conv_fast duplicado + `{1,3,5}` (:2644) + "Unidade #N" | **Piloto da Fase 1**: convenio/unidade/procedimento/área resolvidos via `mapeamento_service`; unidades via `config.unidades_permitidas`; placeholder tolerante | 1 |
| `_sync_aba_clmf_op2` | usa `_normalize_and_resolve_convenio_id` (:2806) | idem via serviço | 1 |
| `cron_service` | cria jobs por `(user_id, convenio)` ativos do integrador | respeita também `user_integradores.config` (auto_criar_jobs, cron override) | 1 |
| `_consume_evoluir` (pacientes/PTS/RM) | cascade por nome/id + `user_id=14` no corpo clínico | resolve via serviço; `user_id` do job | 2 |
| Onda 2 Evoluir (agendamentos) | não existe (`EvoluirStrategy` 403 no domínio) | nasce **direto** no modelo de mapeamento (sem dívida) | 2 |
| `procedimentos` | catálogo por convenio | ganha `user_id` (tenant) + bindings TISS/TUSS | 2 |
| Triggers guia↔agendamento | match por `cod_procedimento_aut` + paciente + convenio | inalterado em lógica; ganha qualidade porque `cod_procedimento_aut` passa a vir do de-para | — |
| Webhooks/segurança | sem auth | fora de escopo deste plano → `plano_de_implantacao_arquitetura.md` | 3 |

---

## 8. Roadmap de implementação

### Fase 1 — Fundação + piloto CLMF (sem tocar Evoluir) · *tasks §8.2 · ⏳ validação PO/QA*
Fundação do de-para (migrations 0131/0133, serviço, rotas admin, UI) + piloto CLMF (`importar_catalogo` + consumo via serviço). **Critério de aceite:** agendamentos CLMF chegam com entidades resolvidas via tabela; pendentes revisáveis na UI; zero auto-create silencioso; paridade com os KNOWN_IDS garantida pelos seeds (QA-01).

### Fase 2 — Evoluir onda 2 sobre a fundação · *tasks DEV-10..13 (resumidas; detalhadas no gate da fase)*
Catálogo Evoluir (`importar_catalogo`), domínio agendamentos Evoluir via serviço, migration `0136` (`procedimentos.user_id` + backfill) e remoção do `user_id=14` hardcoded. **Critério de aceite:** tenant com CLMF **e** Evoluir ativos, sem colisão de IDs e com fila de revisão unificada (prova da tese do de-para genérico).

### Fase 3 — Dívida técnica · *tasks DEV-14..17 (resumidas; detalhadas no gate da fase)*
1. `agendamentos`: surrogate `id` + unique `(user_id, id_integrador, id_agendamento)` (D8) — migrations com backfill e migração gradual dos consumers (inclusive `faturamento_lotes.agendamento_id`).
2. D10: migration `0135_relax_integrador_convenio.sql` (desacoplamento integrador↔convenio).
3. HMAC nos webhooks + credenciais fora de `job.params` (com plano de implantação).
4. RLS real para as tabelas de domínio (com plano de implantação).

### Fase 4 — Integrador nativo (sistema próprio) · *task DEV-18 (resumida; detalhada no gate)*
1. Registro como integrador nativo (D7), strategy que escreve direto nas tabelas canônicas.
2. Migração assistida tenant-por-tenant: `importar_catalogo` nativo gera pendentes que o operador vincula (reusa a MESMA fila) — a mudança de fornecedor se torna um exercício de mapeamento, não de projeto.

### 8.1 Escopo por fase (backend × frontend × Local_worker)

| Fase | Backend | Frontend | Local_worker |
|---|---|---|---|
| **1** | migrations `0131`/`0133`; `models.py` (ORM `IntegracaoMapeamento` + `UserIntegrador.config`); `services/normalizacao.py`; `services/mapeamento_service.py`; `routes/mapeamentos.py` + `main.py`; `guias_sync_service.py` (consumo CLMF via serviço); `cron_service.py` | `pages/GestaoMapeamentos.jsx` (novo); `App.jsx` (rota `AdminRoute`); `Sidebar.jsx` (menu Administração) | scraper `101-aba_clmf`: op `importar_catalogo` + `factory.py` |
| **2** | consumo Evoluir via serviço; migration `0136`; remoção `user_id=14` | fila unificada já pronta (ajustes pontuais) | scraper `100-evoluir`: ops catálogo + agendamentos |
| **3** | migrations `0135`/agendamentos-surrogate (D8/D10); HMAC webhook | ajustes pontuais | dispatcher/params (credenciais fora) |
| **4** | integrador nativo próprio (D7) | — | — |

### 8.2 TASKS DEV — Fase 1 (detalhadas)

> **Padrões obrigatórios em todas as tasks:** Pydantic schemas no topo do arquivo de rota; `HTTPException` com `detail` em PT-BR; todo filtro de dados usa `get_effective_user_id`; migrations idempotentes numeradas com banner e registro em `migrations_log` seguindo o fluxo D11 (LOCAL primeiro → gate PO/QA → produção só com `--apply` autorizado); `models.py` atualizado junto do DDL; UI escura Tailwind conforme `GestaoIntegradores.jsx`; `CHANGELOG.md` atualizado na entrega.

**DEV-01 — Migration `0131_integracao_mapeamentos.sql`** · *Backend · 0,5d* · ✅
- Arquivos: `backend/migrations/0131_integracao_mapeamentos.sql` (DDL §4.1 + índices + `pg_trgm` + seeds §4.3 + `COMMENT ON`).
- **Critérios de aceite:** aplicada no LOCAL conforme D11 etapas 1–3 (guard localhost, `migrations_log` registrado); `diff_schema_local_prod.py` sem divergência nova; seeds reproduzem a paridade KNOWN_IDS (`guias_sync_service.py:2488-2495`) e unidades existentes; re-run sem efeito (idempotente).

**DEV-02 — Migration `0133_user_integradores_config.sql` + ORM** · *Backend · 0,5d* · ✅
- Arquivos: `backend/migrations/0133_user_integradores_config.sql`; `backend/models.py` (novo modelo `IntegracaoMapeamento`; coluna `config JSONB` em `UserIntegrador`).
- **Critérios de aceite:** ORM consulta a tabela nova; `config` default `'{}'`; teste de roundtrip JSONB (ler/escrever chaves §D6).

**DEV-03 — `services/normalizacao.py` (dedupe)** · *Backend · 0,5d* · ✅
- Arquivos: novo `backend/services/normalizacao.py::normalizar_texto`; remoção das cópias locais em `guias_sync_service.py:2484-2486,2563-2566` e uso em `routes/jobs.py:1318`, `amil_faturamento_service.py`.
- **Critérios de aceite:** `pytest` verde; saída idêntica às funções substituídas (mesmos casos de teste de normalização).

**DEV-04 — `services/mapeamento_service.py`** · *Backend · 2d* · ✅
- Arquivos: novo serviço com `resolver/vincular/criar_e_vincular/listar_pendentes/sugestoes/reconciliar` (contrato §5.1; regras §5.3/§5.4/§5.5).
- **Critérios de aceite:** auto-bind só determinístico **e único** (2+ candidatos → `conflito`); binding `manual` imutável para auto; pendentes nunca travam o sync; testes unitários por entidade cobrindo match único, conflito e reconciliação.

**DEV-05 — `routes/mapeamentos.py` (admin) + registro** · *Backend · 1d* · ✅
- Arquivos: novo `backend/routes/mapeamentos.py` (padrão `routes/crons.py`: prefix `/mapeamentos`, `_require_admin`, schemas no topo); registro em `backend/main.py` (bloco de includes, ~linha 310).
- **Critérios de aceite:** endpoints GET pendentes/sugestões, POST vincular, POST criar-e-vincular, POST reconciliar; 403 sem admin; gestor vê apenas seus tenants (`get_effective_user_id`); contratos documentados no `CHANGELOG`.

**DEV-06 — UI `GestaoMapeamentos.jsx`** · *Frontend · 2d* · ✅
- Arquivos: novo `frontend/src/pages/GestaoMapeamentos.jsx` (padrão `GestaoIntegradores.jsx`: hooks, `Promise.all`, classes Tailwind escuras); `frontend/src/App.jsx` (import + `<Route path="/gestao-mapeamentos">` com `<AdminRoute>`); `frontend/src/components/Sidebar.jsx` (lista `administracao` + `<Link>`).
- **Critérios de aceite:** fila agrupada por entidade com badge de sugestão (similaridade); ações vincular/criar-e-vincular/ignorar, individuais e em lote; contador de pendentes por integrador; estados loading/erro/sucesso.

**DEV-07 — OP `importar_catalogo` no scraper 101 (CLMF)** · *Local_worker · 2d* · ✅
- Arquivos: novo `Local_worker/Worker/101-aba_clmf/op/op_catalogo.py` (AJAX do portal, padrão `op1_importar_agendamentos.py`); registro da rotina no catálogo `worker.integrador_operacoes` (seed idempotente) + `Local_worker/Worker/factory.py`.
- **Critérios de aceite:** importa unidades/áreas/convênios/procedimentos/profissionais do portal e entrega ao hub, que cria pendentes; idempotente por `(id_externo)`; sem hardcoded de unidades (a lista vem do hub).

**DEV-08 — Consumo CLMF via mapeamento (`_sync_aba_clmf_op1/op2`)** · *Backend · 2d* · ✅
- Arquivos: `backend/services/guias_sync_service.py` — substituir `resolve_conv_fast`/unidades placeholder por `mapeamento_service`; filtro `{1,3,5}` (:2644) → `user_integradores.config.unidades_permitidas` (recebida via `job.params`); placeholder tolerante (§5.4).
- **Critérios de aceite:** QA-01 (paridade KNOWN_IDS); entidades desconhecidas geram pendente + placeholder (QA-02); **nenhum** convênio/unidade criado silenciosamente; `reconciliar()` reprocessa placeholders (QA-04).

**DEV-09 — Cron respeita config por tenant** · *Backend · 0,5d* · ✅
- Arquivos: `backend/services/cron_service.py` (respeitar `auto_criar_jobs`/`cron_habilitado` de `user_integradores.config`).
- **Critérios de aceite:** QA-05 — tenant com config desligado não gera jobs; demais tenants seguem o cron do integrador.

### 8.3 TASKS QA — Fase 1

| ID | Cenário | Pré-condição | Resultado esperado |
|----|---------|--------------|--------------------|
| QA-01 | Paridade KNOWN_IDS | seeds `0131` aplicados no local; sync CLMF op1 com convênios {3,6,8,9,21,31} | mesmos `id_convenio` do resolver legado; nenhum pendente criado para eles |
| QA-02 | Convênio desconhecido | CLMF envia convênio fora do de-para | agendamento salvo com placeholder + pendente na fila; **nenhum** convênio novo criado |
| QA-03 | Auto-bind único vs conflito | dois convênios com nome normalizado idêntico | `status='conflito'` (nada auto-vinculado); sugestões visíveis na UI |
| QA-04 | Binding manual soberano | binding manual ativo; portal muda o nome da entidade | vínculo preservado; novo nome vira snapshot (`nome_externo` atualizado, `metodo` permanece `manual`) |
| QA-05 | Config por tenant (cron/jobs) | `auto_criar_jobs=false` / `cron_habilitado=false` no tenant | OPs manuais funcionam; cron não cria job para esse tenant |
| QA-06 | `unidades_permitidas` | config com `["1","5"]` | agendamentos da unidade 3 ignorados; sem dependência do `{1,3,5}` hardcoded |
| QA-07 | Gate de migrations | aplicar `0131` com `ENV_FILE=.env_local`; rodar runner prod sem `--apply` | local aplicado e registrado; runner prod em dry-run **não grava** nada |
| QA-08 | Isolamento multi-tenant | 2 tenants com o mesmo `id_externo` CLMF | bindings independentes por tenant; nenhuma filtragem cruzada de dados |

> **Execução (2026-12-15/16, LOCAL):** QA-01..06 e QA-08 = **7/7 PASS** (`ENV_FILE=.env_local python scripts/qa_f1_mapeamento.py`, com guard localhost e fixtures temporários); QA-07 = gate `scripts/apply_migration_f1_mapeamento_prod.py` validado — dry-run local (0131/0133 já aplicadas → SKIP) e dry-run produção **read-only** (ambas PENDENTES, nada gravado). **Produção aguarda autorização expressa do PO (D11 etapa 7).** Ajuste decorrente do QA-04: `nome_externo` agora reflete a última visão do portal (vínculo/metodo intocados).

### 8.4 DAG de execução — Fase 1

```
DEV-01 (0131) ──┐
DEV-02 (0133/ORM)├─→ DEV-03 (normalizacao) ─→ DEV-04 (mapeamento_service) ─┬─→ DEV-05 (rotas admin) ─→ DEV-06 (UI)
                 ┘                                                        │
DEV-07 (scraper: op importar_catalogo) ───────────────────────────────────┤ (entrega pendentes via DEV-04/05)
                                                                          │
DEV-08 (consumo CLMF via serviço) ←──────────────────────────────────────┘
DEV-09 (cron + config) ←── DEV-02

Gate: QA-01..QA-08 + validação PO  →  D11 etapas 5–8 (snapshot → dry-run → --apply autorizado → pós-verificação)
```

### 8.5 DoD global — Fase 1

1. Migrations `0131`/`0133` aplicadas **no local**, registradas em `migrations_log`, `diff_schema_local_prod.py` sem divergência nova.
2. Paridade KNOWN_IDS demonstrada (QA-01); zero auto-create silencioso nos fluxos CLMF.
3. Fila de revisão operável na UI com sugestões e ações em lote (QA-03/QA-04).
4. `pytest` verde; `CHANGELOG.md` atualizado; este plano e `runbook` referenciando o novo fluxo.
5. **Produção NÃO alterada nesta fase sem autorização expressa do PO** (D11 etapas 5–8).

---

## 9. Riscos e mitigação

| Risco | Impacto | Mitigação |
|---|---|---|
| Colisão de IDs externos entre integradores/tenants (`agendamentos` hoje) | agendamentos sobrescritos/ cruzados entre clínicas | D8 na Fase 3; até lá, CLMF é o único sincronizador de agendamentos e Evoluir onda 2 só habilita com tenant isolado em teste; monitor de duplicatas de `id_agendamento` por tenant |
| Auto-bind errado (silencioso) | entidade cruzada entre convenios/procedimentos | auto-bind só determinístico **e único**; `metodo` + snapshot em toda linha; filtro por `metodo='auto'` na UI para auditoria periódica |
| FK polimórfica sem físico | binding órfão após delete da entidade canônica | validação no serviço (mapa entidade→tabela); job de consistência semanal marca órfãos como `conflito`; índice parcial `(entidade, id_canonico)` |
| Dados legados auto-criados por nome | convênios duplicados na fila | seeds `exato` só para KNOWN_IDS; demais viram pendentes; resolver legado mantém operação até revisão (§7) |
| Custo de revisão manual por tenant | onboarding lento | `importar_catalogo` traz o cadastro pronto (não descobrir "no susto"); sugestões trgm; ações em lote; meta pendentes→0 antes de ligar automações |
| Divergência P/W de espaços de ID | 403 misteriosos em integração nova | toda migration nova segue convenção `0102`/`0103`; checklist no passo 1 do onboarding (§6) |
| Dupla escrita durante transição (legado + serviço) | comportamento inconsistente | transição por fluxo (CLMF primeiro), com paridade garantida por seeds; resolver legado congelado até desativação formal |
| Migration aplicada direto em produção sem validação | quebra de schema em produção | **D11**: fluxo obrigatório LOCAL → gate PO/QA → snapshot → dry-run → `--apply` só com autorização expressa; runner padrão `apply_migration_e9_tiss_prod.py`; `run_migrations.py` full proibido em prod |

---

## 10. Referências cruzadas

- `docs/plano_integradores_agendamento.md` — espaços de ID (§3), matriz de OPs canônicas (§5), strategy pattern. Este plano **estende** (não substitui) suas decisões D1–D8: adiciona a dimensão de entidades/tenants.
- `docs/plano_de_implantacao_arquitetura.md` — RLS real, roles, HMAC, secrets; separação hub/worker. As fases 3 deste plano engatilham nele.
- `fluxos.md` — regras de convenio (§2), mapping convenio→integrador (§6.1), camadas de enforcement (§13), espaços de ID CAESAN (§14).
- `docs/vinculacao_guias_agendamentos.md` — matching guia↔agendamento por triggers (inalterado; beneficia-se do de-para).
- `docs/api_integration_guide.md` — contrato TaaS ("payload exaustivo"); mudança de credenciais-fora-de-params será registrada lá na Fase 3.
- `docs/padronizacao_TISS/plano_implantacao_TISS.md` — normas N2–N4 de migrations (base da D11); `DEPLOY.md` §7/§9 (runners seletivos, gates) e `backend/scripts/apply_migration_e9_tiss_prod.py` (padrão de gate de produção).

---

## Anexo A — Inventário de evidências (arquivo:linha)

| Fato | Evidência |
|---|---|
| Tenant = gestor; `get_effective_user_id` | `backend/dependencies.py:44,144,182,207` |
| `user_convenios` (credenciais + toggles) | `backend/models.py:9-34` |
| `carteirinha_codigo_benef_auditoria` (precedente de fila manual) | `backend/models.py:95` |
| `Job` (fila worker) | `backend/models.py:115` |
| `convenios` global + `registro_ans` + `id_integrador` | `backend/models.py:328-351` (ANS :342) |
| `procedimentos` sem user_id/id externo | `backend/models.py:472-484` |
| `corpo_clinico` + códigos por operadora | `backend/models.py:519-557` (códigos :541-548) |
| `agendamentos` PK global + user_id nullable | `backend/models.py:632-660`; `migrations/0029:54-55` |
| `Integrador`/`IntegradorOperacao`/`UserIntegrador`/`WorkerIntegrador` | `backend/models.py:1087-1155` |
| `unidades` por tenant + unique `(id_unidade, user_id)`; `UnidadePrestador` | `backend/models.py:1239-1275` |
| Resolvedor de convenio (KNOWN_IDS + auto-create) | `backend/services/guias_sync_service.py:2470-2544` |
| Duplicação do resolvedor no sync CLMF | `guias_sync_service.py:2549,2570` |
| Filtro de unidades hardcoded no hub e no scraper | `guias_sync_service.py:2644`; `Local_worker/Worker/101-aba_clmf/config/constants.py:35`; `op1_importar_agendamentos.py:70` |
| Tradução de campos no scraper | `op1_importar_agendamentos.py:99-100` |
| `user_id=14` hardcoded (corpo clínico Evoluir) | `guias_sync_service.py:1578,1602` |
| Cascade de pacientes Evoluir | `guias_sync_service.py:1290-1309`; `_resolver_id_paciente:1623` |
| Consumidores CLMF/Evoluir | `_consume_evoluir:1229`; `_consume_aba_clmf:1707`; `_sync_aba_clmf_op1:2549`; `_sync_aba_clmf_op2:2779` |
| Cascade AMIL de profissionais | `backend/services/amil_faturamento_service.py:103` |
| Matching de área (RC) | `backend/routes/jobs.py:1318`; `101-aba_clmf/op/op6_atualizar_rc.py:171` |
| Gating por integrador | `backend/routes/agendamentos.py:202,1454,1507,1567` |
| Mapping convênio→integrador (admin) | `backend/routes/convenios.py:328,384` |
| Placeholder "Unidade #N" | `backend/routes/unidades.py:56` |
| Estratégias e catálogo canônico | `backend/services/integrador_strategy/registry.py:14`; `base.py:48-75`; `canonico.py:14-63` |
| Loops de consumo/cron na inicialização | `backend/main.py:153,163,181,210-212` |
| Webhooks sem auth | `backend/routes/jobs.py:1785,2085` |
| RLS simbólico | `backend/migrations/0066_indices_unique_rls.sql:83-86` |
| Migrations-chave | `0029` (agendamentos), `0061` (id_paciente TEXT), `0073/0073b` (CLMF), `0078` (unidades), `0085` (integradores), `0092` (convenio mapping), `0098` (crons), `0102/0103` (alinhamento + catálogo), `0107` (abrev), `0110` (unique carteirinha) |

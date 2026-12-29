# PLANO DE ARQUITETURA — Estratégia de Integradores tipo Agendamento (HUB Multitenant)

> Data: 2026-08-25 · Status: **IMPLEMENTADO (Fases 0-6) — QA manual E2E pendente** · Fonte: análise de código com causas-raiz verificadas (backend, backend_worker, Local_worker, frontend, migrations 0085–0101)
> Decisões validadas com o PO: backfill automático de vínculos · bloqueio de OP não suportada = 403 + UI oculta botão · frontend incluído no escopo · entrega por fases com matriz final de OPs dos integradores 100 e 101.

## STATUS DE EXECUÇÃO (2026-08-25)

- ✅ **DEV-00 executado** (`backend/scripts/audit_integrador_ids.py`, contra o banco): espaços P×W divergentes em 7 integradores; `user_integradores` VAZIA (realinhamento sem dependentes); catálogo worker do Evoluir com apenas 2 rotinas registradas (op1/op3) — as demais em uso em produção foram registradas na 0103.
- ⚠️ **Numeração das migrations invertida em relação à Seção 6** (a auditoria confirmou que o realinhamento é obrigatório e deve vir PRIMEIRO): **0102 = realinhamento do espaço W** (`0102_realinha_integradores_public.sql`), **0103 = catálogo canônico + backfill** (`0103_catalogo_canonico_operacoes.sql`). Ambas **aplicadas** via `backend/scripts/run_migrations_0102_0103.py` e registradas no `migrations_log`; pós-validação OK (11 canônicas nos dois schemas, 0 divergências, backfill 1→101 e 14→100). Nota: a primeira tentativa da 0102 falhou por colisão transiente do `UNIQUE(id_integrador, rotina)` durante o UPDATE — corrigida com duas passadas (negativo temporário) também em `integrador_operacoes`; rollback completo confirmado antes do re-run.
- ✅ **DEV-02..DEV-12 implementados**: dependencies de enforcement + gates nas 4 OPs (+fixes FND-08), pacote `services/integrador_strategy/` (clmf/evoluir/null/registry/canônico), rotas integrador-agnósticas, `guias_sync_service` delegando à estratégia (handlers extraídos 1:1), `workflow_trigger` via catálogo, backend_worker com validação 422 + `GET /api/v1/integradores/operacoes`, dispatcher do Local_worker data-driven (fim do hardcode 100/101) + guarda de catálogo, `GET /api/integradores/meus` + gating no frontend (toolbar por OP, linhas por `id_convenio`), 30 testes novos (suíte 62 verdes), build frontend OK, smoke de apps/rotas OK (205 rotas hub / 24 backend_worker).
- ✅ **Smoke funcional contra o banco**: vínculos user 1→[101] e 14→[100]; capabilities 101 = 6 OPs, 100 = 5 OPs; resolução convenio 21→integrador 3; bloqueio 403 user 14→101; sub-usuário herda vínculos.
- 🔁 **Mudança de comportamento registrada**: `workflow_trigger` para o 101 usa `op3_confirmar_agendamento` (catálogo) no lugar do legado `op5_confirmar` (rotina inexistente no scraper — bug latente); `remover-falta-portal` passou a retornar envelope JSON (antes `null`).
- ⏳ **Pendências**: QA manual E2E com frota local (QA-04/QA-05/QA-07 da Seção 14); deploy (Render A/B, Vercel, frota); onda 2 = OPs 🔴 do Evoluir (Seção 12.2).

---

## 1. ESCOPO E OBJETIVOS

Estruturar o backend, o backend_worker e o Local_worker para que a plataforma HUB multitenant opere **por estratégia de integrador tipo `agendamento`**:

- **G1 — Vínculo User↔Integrador com enforcement**: cada User (gestor) pode estar vinculado ou não a integradores tipo `agendamento`; as OPs desses integradores só ficam habilitadas para usuários vinculados.
- **G2 — Strategy pattern por integrador**: o backend chama a OP correta do integrador correto, sem hardcode de `id_convenio` nas rotas.
- **G3 — Catálogo canônico de OPs**: padronização das operações (ex.: `registrar_falta`) desacoplada da rotina física de cada integrador (ex.: `op4_registrar_falta` no 101).
- **G4 — Bloqueio explícito**: integrador sem a OP (ex.: Evoluir sem `registrar_falta`) responde 403 com mensagem clara; UI oculta o botão; backend_worker e worker validam em camadas.
- **G5 — Capabilities para a UI**: endpoint que informa ao frontend quais integradores/OPs o usuário logado pode usar.
- **G6 — Worker data-driven**: dispatcher deixa de hardcodar `(100, 101)` e passa a resolver `tipo_operacao` pelo mapeamento convênio→integrador.

**Fora de escopo desta onda**: implementação das novas OPs do Evoluir (onda 2 — mapeadas na Seção 12), troca de auth JWT, RLS enforcement, refator do schema `public.integradores` além do realinhamento de IDs da Fase 0.

---

## 2. DIAGNÓSTICO (AS-IS) — causas-raiz verificadas no código

| ID | Item | Causa-raiz / evidência |
|----|------|------------------------|
| FND-01 | Vínculo User↔Integrador inerte | `user_integradores` criada na migration 0088 e gravada pelo CRUD admin (`routes/auth.py:216-220, 274-277`), mas **nunca consultada em runtime** — nenhum gate de rota/UI a usa |
| FND-02 | Endpoints hardcoded no integrador 101 | `routes/agendamentos.py:190-234` (`sincronizar`), `:1418-1488` (`confirmar-portal`), `:1497-1568` (`registrar-falta-portal`), `:1577-1639` (`remover-falta-portal`) — todos gravam `Job(id_convenio=101)` fixo; sem strategy/factory |
| FND-03 | Fallback de workflow hardcoded | `routes/workflow_trigger.py:74`: `rotina = "op5_confirmar" if id_convenio == 101 else "op2_executar"` |
| FND-04 | Consumo de resultados com branches por integrador | `services/guias_sync_service.py:764 (100), :1154 (101), :1260 (6)` — if/elif por id, difícil de estender |
| FND-05 | Dispatcher hardcode agendamento | `Local_worker/Worker/dispatcher.py:645`: `is_agendamento_job = (job.id_convenio in (100, 101))` |
| FND-06 | UI mostra OPs para todos | `PipelineAgendamentos.jsx` renderiza "Registrar Falta (OP4)", "Confirmar", "Remover Falta" para qualquer usuário autenticado; sem endpoint de capabilities |
| FND-07 | **Dois espaços de ID para "integrador"** (ver Seção 3) | Migration 0086 renomeou `worker.convenios→worker.integradores` preservando valores; `public.integradores` (0085) tem SERIAL próprio; FK de `user_integradores` aponta para o serial |
| FND-08 | Bugs de escopo de tenant nas OPs 101 | `agendamentos.py:1519, 1594` comparam `ag.user_id != current_user.id` (sub-usuário do gestor é rejeitado); `:202-204` (`sincronizar`) consulta `UserConvenio.user_id == current_user.id` em vez do effective id |
| FND-09 | Helpers RBAC mortos | `require_perfil()` e `check_module_permission()` (`dependencies.py:97, 119`) sem nenhum uso — não usar como base; criar dependency nova dedicada |
| FND-10 | UI admin envia IDs do espaço worker | `Usuarios.jsx:40` popula checkboxes via `GET /api/integradores/` (que lista `worker.integradores`) e `auth.py:219` grava esses valores em `user_integradores.id_integrador` |

---

## 3. MODELO DE ENTIDADES — esclarecimento dos espaços de ID (crítico)

> Este esclarecimento responde à objeção do PO sobre a D7 original (adicionar `id_convenio` a `worker.integradores`). **A objeção procede: a proposta original foi descartada.**

### 3.1 Entidades

```
Integrador (entidade de integração — portal/sistema externo)
  ├── 1:N Convênios  (ex.: integrador Unimed Goiânia atende convenios 3 e 21)
  ├── N OPs (rotinas físicas, ex.: op4_registrar_falta)
  └── N:N Users (habilitação por tenant, tabela user_integradores)

Convênio (entidade de negócio/planos)
  └── N:1 Integrador (via convenios.id_integrador)

Job (worker.jobs) — carrega id_convenio (convênio real do dado)
```

### 3.2 Os dois espaços de ID existentes hoje

| Espaço | Onde vive | Valores (seed) | Usado por |
|--------|-----------|----------------|-----------|
| **W (worker, canônico de fato)** | `worker.integradores.id_integrador` | Legados de convênio: 1, 2, 3, 6, 100, 101 (0086 renomeou preservando valores) | `convenios.id_integrador` (`models.py:278`: *"ID do integrador associado no schema worker"*), join de `convenios.py:295` (`integrador-mapping`), `cron_configs.id_integrador` (0098), `GET /api/integradores` (`routes/integradores.py:96`), `factory.py`, dispatcher, e **os valores que o admin grava em `user_integradores`** (FND-10) |
| **P (public, serial)** | `public.integradores.id_integrador` | SERIAL do seed 0085 — insere 10 rows na ordem 1,2,3,6,8,9,21,31,100,101 → ids seriam 1,2,3,4,5,6,7,8,9,10 (coincidem apenas em 1,2,3) | Praticamente vestigial; alvo da FK declarada de `user_integradores` (0088:9) e das models `Integrador`/`IntegradorOperacao` |

**Consequência**: a FK real de `user_integradores.id_integrador → public.integradores.id_integrador` só é consistente se o banco de produção tiver `public.integradores` com ids alinhados ao espaço W (ex.: por create_all/seed manual). Coincidências em 1,2,3 mascaram divergências em 6→4, 100→9, 101→10. **A Fase 0 (DEV-00) audita e normaliza — o plano não assume nada.**

### 3.3 Regras que o plano impõe a partir daqui

1. **ID canônico de integrador em runtime = espaço W** (`worker.integradores`). Nenhuma rota nova consulta `public.integradores.id_integrador`.
2. **Nenhuma coluna de convênio será adicionada à entidade integrador** (`worker.integradores` permanece como está — respeita a padronização da 0086). O mapeamento convênio→integrador **já existe e é 1:N**: `public.convenios.id_integrador`.
3. Resolution chain padrão: `agendamento.id_convenio → convenios.id_integrador (W) → worker.integradores / integrador_operacoes`.
4. `user_integradores.id_integrador` passa a ser **documentada e tratada como referência lógica ao espaço W** (padrão já usado por `cron_configs` — "ref lógica, sem FK cross-schema", DB-03 da release 2026-08-15).

---

## 4. DECISÕES DE ARQUITETURA (TO-BE)

| ID | Decisão | Contexto → Escolha |
|----|---------|--------------------|
| **D1** | **Catálogo canônico data-driven** | O catálogo de OPs já é data-driven (`integrador_operacoes`). Nova coluna `operacao_canonica` em `worker.integrador_operacoes` (fonte de verdade de runtime) espelhada em `public.integrador_operacoes` (visão admin) — segue o padrão de espelho duplo existente. OPs internas de chain (op2/op3 do Evoluir) ficam sem canônica e não são expostas. |
| **D2** | **Strategy pattern no hub** | Pacote `backend/services/integrador_strategy/` — rotas finas, lógica de negócio no service (padrão do projeto). Cada integrador tipo agendamento tem sua classe; `NullStrategy` para "não suportado". |
| **D3** | **Enforcement via dependency FastAPI** | `require_integrador_agendamento` em `dependencies.py` (padrão `Depends` do projeto, não middleware). Valida `user_integradores` (espaço W) ↔ `convenios.id_integrador`. Admin bypass (padrão `is_admin`); sub-usuário resolve pelo gestor (`get_effective_user_id`). Sem vínculo → **403**. |
| **D4** | **Bloqueio em 3 camadas** | (1) Hub: 403 *"Operação não suportada pelo integrador X"* + UI oculta botão; (2) backend_worker: 422 na criação de job cuja `(integrador W, rotina)` não exista/ativa no catálogo; (3) Local_worker: guarda antes de despachar ao Selenium. Fail-fast, nunca no-op silencioso. |
| **D5** | **Capabilities p/ UI** | `GET /api/integradores/meus` retorna integradores vinculados (tipo agendamento) + OPs canônicas ativas + `id_convenio` canônico. Frontend gateia botões por esse contrato. |
| **D6** | **Sem quebra de tenants** | Migration 0102 faz backfill de `user_integradores` a partir de `user_convenios` (somente integradores tipo agendamento, via `convenios.id_integrador`), `ON CONFLICT DO NOTHING`. |
| **D7** | **Dispatcher sem coluna nova** | Dispatcher resolve `tipo_operacao` pela cadeia existente `job.id_convenio → public.convenios.id_integrador → worker.integradores.tipo_operacao` (Local_worker já modela tabelas public em `Worker/models.py`). Cache TTL 5 min; fallback = comportamento atual (hardcode) por um ciclo de degradação. Trata corretamente o 1:N (convenio 21 → integrador 3). |
| **D8** | **Unificação dos espaços de ID** | Fase 0 audita o banco (queries na task DEV-00). Se `public.integradores` divergir do espaço W: migration 0103 realinha (`id_integrador = id_convenio`; drop FK → update → re-add FK), tornando a FK de `user_integradores` verdadeira e os vínculos já gravados corretos. Registry da estratégia **keya por espaço W/sigla** (`ABA_CLMF=101`, `EVOLUIR=100`), nunca pelo serial P. |

---

## 5. CATÁLOGO CANÔNICO DE OPs (tipo `agendamento`)

### 5.1 Definição

`operacao_canonica` = nome estável, cross-integrador, do **domínio de negócio**. A rota do hub fala canônico; a estratégia traduz para a `rotina` física do integrador via catálogo. Nível: `usuario` (botão/endpoint) ou `sistema` (disparada automaticamente por chain/sync).

### 5.2 Matriz canônica

| operacao_canonica | Nível | Descrição | 101 ABA_CLMF (rotina) | 100 Evoluir (rotina) |
|---|---|---|---|---|
| `sincronizar_agendamentos` | usuario | Importar agenda do portal para o hub | `op1_importar_agendamentos` ✅ | `op9_sincronizar_agendamentos` ✅ (onda 2 implantada) |
| `consultar_carteirinha` | sistema | Consulta/validação de dados do paciente | `op2_consultar_carteirinha` ✅ | — ⚫ n/a |
| `confirmar_agendamento` | usuario | Confirmar/remover confirmação no portal | `op3_confirmar_agendamento` ✅ | `op10_confirmar_agendamento` ✅ (remover=true desfaz) |
| `registrar_falta` | usuario | Registrar falta no portal | `op4_registrar_falta` ✅ | `op11_registrar_falta` ✅ (motivo via de-para motivo_falta) |
| `remover_falta` | usuario | Remover falta no portal | `op5_remover_falta` ✅ | `op12_remover_falta` ✅ |
| `atualizar_rc` | sistema | Atualizar RC no portal | `op6_atualizar_rc` ✅ | — ⚫ n/a |
| `importar_pacientes` | usuario | Importar pacientes do portal | — ⚫ n/a | `op1_importPacientes` ✅ |
| `atualizar_data_pts` | usuario | Atualizar data do PTS | — ⚫ n/a | `op4_atualizarDataPTS` ✅ |
| `importar_corpo_clinico` | usuario | Importar corpo clínico | — ⚫ n/a | `op5_ImportCorpoClinico` ✅ |
| `baixar_faturados` | usuario | Baixar faturados | — ⚫ n/a | `op6_baixarFaturados` ✅ |
| `consultar_documentos` | usuario | Consultar documentos | — ⚫ n/a | `op7_consultaDocs` ✅ |
| *(internas, sem canônica)* | sistema | chains automáticas | — | `op2_obterDetalhes`, `op3_ListarPTS` (guias_sync_service:865-905) |

Legenda: ✅ existe (registrar canônica no catálogo) · 🔴 bloqueada nesta onda, OP a criar (Seção 12) · ⚫ não aplicável ao domínio do integrador.

### 5.3 Regras do catálogo

- OP canônica exposta = linha em `worker.integrador_operacoes` com `operacao_canonica` preenchida **e** `ativo = true`.
- Estratégia consulta o catálogo em tempo real (com cache de request); admin pode desativar uma OP por integrador desativando a linha (Gestão de Integradores, aba Operações) — sem deploy.
- `unique (id_integrador, operacao_canonica)` garante uma rotina física por OP canônica por integrador.
- OPs 🔴 do Evoluir: **não criar linha** nesta onda (a ausência é o bloqueio). Na onda 2, criar a linha já com `ativo=false` até o scraper ficar pronto.

---

## 6. MODELO DE DADOS — Migrations

### 6.1 Migration `0102_catalogo_canonico_operacoes.sql`

```sql
-- Migration 0102: Catálogo canônico de operações + backfill de vínculos User↔Integrador

-- 1. Coluna operacao_canonica (fonte de verdade de runtime: schema worker)
ALTER TABLE worker.integrador_operacoes
    ADD COLUMN IF NOT EXISTS operacao_canonica TEXT;
CREATE UNIQUE INDEX IF NOT EXISTS uq_integrador_operacao_canonica
    ON worker.integrador_operacoes (id_integrador, operacao_canonica)
    WHERE operacao_canonica IS NOT NULL;

-- 2. Espelho no schema public (visão admin)
ALTER TABLE public.integrador_operacoes
    ADD COLUMN IF NOT EXISTS operacao_canonica TEXT;
CREATE UNIQUE INDEX IF NOT EXISTS uq_pub_integrador_operacao_canonica
    ON public.integrador_operacoes (id_integrador, operacao_canonica)
    WHERE operacao_canonica IS NOT NULL;

-- 3. Seeds canônicos (id_integrador no ESPAÇO W; rotinas conforme catálogo físico)
UPDATE worker.integrador_operacoes SET operacao_canonica = 'sincronizar_agendamentos'  WHERE id_integrador = 101 AND rotina = 'op1_importar_agendamentos';
UPDATE worker.integrador_operacoes SET operacao_canonica = 'consultar_carteirinha'     WHERE id_integrador = 101 AND rotina = 'op2_consultar_carteirinha';
UPDATE worker.integrador_operacoes SET operacao_canonica = 'confirmar_agendamento'    WHERE id_integrador = 101 AND rotina = 'op3_confirmar_agendamento';
UPDATE worker.integrador_operacoes SET operacao_canonica = 'registrar_falta'          WHERE id_integrador = 101 AND rotina = 'op4_registrar_falta';
UPDATE worker.integrador_operacoes SET operacao_canonica = 'remover_falta'            WHERE id_integrador = 101 AND rotina = 'op5_remover_falta';
UPDATE worker.integrador_operacoes SET operacao_canonica = 'atualizar_rc'             WHERE id_integrador = 101 AND rotina = 'op6_atualizar_rc';
UPDATE worker.integrador_operacoes SET operacao_canonica = 'importar_pacientes'       WHERE id_integrador = 100 AND rotina = 'op1_importPacientes';
UPDATE worker.integrador_operacoes SET operacao_canonica = 'atualizar_data_pts'       WHERE id_integrador = 100 AND rotina = 'op4_atualizarDataPTS';
UPDATE worker.integrador_operacoes SET operacao_canonica = 'importar_corpo_clinico'   WHERE id_integrador = 100 AND rotina = 'op5_ImportCorpoClinico';
UPDATE worker.integrador_operacoes SET operacao_canonica = 'baixar_faturados'         WHERE id_integrador = 100 AND rotina = 'op6_baixarFaturados';
UPDATE worker.integrador_operacoes SET operacao_canonica = 'consultar_documentos'     WHERE id_integrador = 100 AND rotina = 'op7_consultaDocs';

-- (espelhar os mesmos UPDATEs em public.integrador_operacoes, id_integrador no ESPAÇO P
--  após o realinhamento da 0103, ou via join por id_convenio — ver DEV-01)

-- 4. Backfill de vínculos: quem já usa integrador de agendamento via user_convenios
--    passa a ter o vínculo user_integradores correspondente (espaço W)
INSERT INTO public.user_integradores (user_id, id_integrador, ativo)
SELECT DISTINCT uc.user_id, c.id_integrador, TRUE
FROM public.user_convenios uc
JOIN public.convenios c        ON c.id_convenio  = uc.id_convenio
JOIN worker.integradores wi    ON wi.id_integrador = c.id_integrador
                             AND wi.tipo_operacao = 'agendamento'
                             AND wi.ativo = TRUE
ON CONFLICT (user_id, id_integrador) DO NOTHING;
```

Notas de implementação (DEV-01): idempotente (`IF NOT EXISTS`/`ON CONFLICT`); registrar no `migrations_log` seguindo o runner da release anterior (`scripts/run_migrations_0096_0100.py` como referência para um `run_migrations_0102.py`).

### 6.2 Migration `0103_realinha_integradores_public.sql` (CONDICIONAL — só se a auditoria DEV-00 divergir)

```sql
-- Migration 0103: Realinha public.integradores ao espaço W (id_integrador = id_convenio)
BEGIN;
ALTER TABLE public.user_integradores DROP CONSTRAINT IF EXISTS user_integradores_id_integrador_fkey;
-- regra: id_integrador (P) ← id_convenio (W); resolver colisões em duas passadas (valor negativo temporário)
UPDATE public.integradores SET id_integrador = -id_convenio WHERE id_integrador <> id_convenio;
UPDATE public.integradores SET id_integrador = -id_integrador WHERE id_integrador < 0;
-- sincronizar dependentes do espaço P (public.integrador_operacoes.id_integrador) ANTES do update,
-- via join por id_convenio (ver task DEV-01 para o SQL completo com mapeamento temporário)
ALTER TABLE public.user_integradores
    ADD CONSTRAINT user_integradores_id_integrador_fkey
    FOREIGN KEY (id_integrador) REFERENCES public.integradores(id_integrador) ON DELETE CASCADE;
COMMIT;
```

Após a 0103, os espaços P e W tornam-se idênticos e toda a semântica da Seção 3 fica consistente sem mudança de código runtime.

### 6.3 Atualização de models (`backend/models.py`)

- `IntegradorOperacao` e `WorkerIntegradorOperacao`: `+ operacao_canonica = Column(Text, nullable=True)`.
- `WorkerIntegrador`: **sem mudança** (D7).
- `UserIntegrador`: comentário da coluna passa a explicitar "referência lógica ao id_integrador do schema worker (espaço W)".

---

## 7. DESIGN — PACOTE STRATEGY (backend hub)

### 7.1 Estrutura

```
backend/services/integrador_strategy/
├── __init__.py        # exporta get_strategy, OPERACOES_CANONICAS
├── canonico.py        # constantes OP_* e helpers de catálogo (query worker.integrador_operacoes)
├── base.py            # IntegradorStrategy (ABC) + NullStrategy
├── registry.py        # get_strategy(db, id_integrador_w) → instância
├── clmf.py            # AbaClmfStrategy (integrador 101)
└── evoluir.py         # EvoluirStrategy (integrador 100)
```

### 7.2 Contrato (`base.py`)

```python
class IntegradorStrategy(ABC):
    id_integrador: int          # ESPAÇO W
    sigla: str                  # 'ABA_CLMF', 'EVOLUIR'

    def __init__(self, db: Session): ...

    @abstractmethod
    def capabilities(self) -> set[str]:
        """OPs canônicas ativas deste integrador (do catálogo, com cache de request)."""

    def suporta(self, operacao_canonica: str) -> bool: ...

    @abstractmethod
    def criar_job(self, operacao_canonica: str, user_id: int, payload: dict) -> Job:
        """Valida capability + credenciais UserConvenio, monta params e grava o Job (rotina física)."""

    @abstractmethod
    def consumir_resultado(self, job: Job) -> None:
        """Pós-processa result_data (status do agendamento, guias, etc.)."""

class NullStrategy(IntegradorStrategy):
    """Integrador sem a OP canônica — toda chamada levanta 403 com mensagem clara."""
```

### 7.3 Registry (`registry.py`)

- `_STRATEGY_CLASSES = {101: AbaClmfStrategy, 100: EvoluirStrategy}` (espaço W).
- `get_strategy(db, id_integrador)`: classe conhecida → instância; desconhecida/inativa → `NullStrategy` genérica (403 *"Integrador não habilitado"*).
- `resolver_integrador_do_agendamento(db, agendamento) -> int | None`: `agendamento.id_convenio → convenios.id_integrador` (valida `tipo_operacao='agendamento'`).

### 7.4 Fluxo canônico (exemplo: OP registrar_falta, hoje hardcoded 101)

```
POST /api/agendamentos/registrar-falta-portal  (rota fina)
  1. Depends(require_integrador_agendamento)          → vínculo User↔Integrador (D3)
  2. resolve agendamentos (posse via get_effective_user_id) e integrador de cada um
       (todos os ids devem pertencer ao MESMO integrador; senão 400)
  3. strategy = get_strategy(db, convenio.id_integrador)
  4. strategy.criar_job('registrar_falta', user_id, payload)
       ├─ capability?  op canônica ativa no catálogo?  → senão 403 "Operação não suportada pelo integrador X"
       ├─ credenciais UserConvenio(id_convenio do integrador) → senão 400
       ├─ mapping de domínio: motivo_falta.id_mapeado → tipo_desagendamento do portal (CLMF)
       └─ Job(id_convenio=101, rotina='op4_registrar_falta', params, user_id=effective)
  5. rota: seta execucao_status='processando', invalida cache tenant, retorna envelope {status, message, job_id}
```

O consumo do resultado (`guias_sync_service`) passa a chamar `strategy.consumir_resultado(job)` em vez do if/elif por id (FND-04); a lógica atual dos handlers `_sync_aba_clmf_op*` migra para `clmf.py` sem alteração de comportamento.

---

## 8. ENFORCEMENT DO VÍNCULO (dependency)

Em `backend/dependencies.py` (novo — não reutilizar os helpers mortos de FND-09):

```python
def get_integradores_agendamento_usuario(db, user) -> list[int]:
    """Ids (espaço W) dos integradores tipo agendamento vinculados ao tenant.
    Admin → todos os ativos. Sub-usuário → vínculos do gestor (get_effective_user_id)."""

def require_integrador_agendamento(...):
    """Dependency factory: 403 se o tenant não tiver NENHUM integrador de agendamento vinculado."""
```

Validação por requisição (na rota ou dentro da estratégia): o integrador do agendamento deve ∈ vínculos do tenant. Semântica de erro em português via `HTTPException` (padrão do projeto):

- Sem vínculo com o integrador → `403 "Integrador ABA_CLMF não habilitado para este usuário."`
- Integrador sem a OP → `403 "Operação não suportada pelo integrador Evoluir."`

Aplicar também a correção dos bugs FND-08 (substituir `current_user.id` por `get_effective_user_id(current_user)` nas checagens de posse e consulta de credenciais).

---

## 9. BACKEND_WORKER — validação na criação (camada 2)

`backend_worker/routes/jobs.py` (POST `/api/v1/jobs` e `/jobs/batch`):

1. Resolver integrador (espaço W): `id_convenio → public.convenios.id_integrador` (adicionar model leve `Convenio` em `backend_worker/models/` ou query SQL — mesmo DB).
2. Se o integrador existir no catálogo: validar `(id_integrador, rotina)` ∈ `worker.integrador_operacoes` com `ativo=true` → senão **422** *"Rotina 'opX' não registrada/ativa para o integrador Y"* (não criar o job).
3. Convenios sem integrador (fluxos legados tipo 'convenio' puro): comportamento inalterado (compatibilidade).

Novo: `GET /api/v1/integradores/operacoes` — espelha o catálogo (id_integrador, rotina, operacao_canonica, ativo) para verificação/diagnóstico.

---

## 10. LOCAL_WORKER — dispatcher e guarda (camada 3)

`Local_worker/Worker/dispatcher.py`:

- **DEV-09a**: em `pick_server` (linha 643-660), substituir `job.id_convenio in (100, 101)` por resolução `job.id_convenio → convenios.id_integrador → worker.integradores.tipo_operacao`, com cache em memória (dict + TTL 300s, recarregado no ciclo de manutenção). Fallback do cache: comportamento atual por 1 ciclo + log WARN em `worker.logs`.
- **DEV-09b**: antes de `call_server`, validar `rotina` ∈ operações ativas do integrador do job (guarda de defesa; job inválido → `status='error'` com `error_message` claro, sem consumir servidor Selenium).

Não há mudança na `factory.py` (case por integrador permanece — é o padrão da frota) nem nas pastas de scrapers.

---

## 11. FRONTEND — capabilities e gating

- **DEV-10**: `GET /api/integradores/meus` (hub, autenticado): `[{id_integrador (W), sigla, nome, id_convenio, operacoes: [operacao_canonica, ...]}]` — apenas integradores vinculados ao tenant com `ativo=true`.
- **DEV-11**: `Login.jsx` persiste a resposta em `localStorage` (junto ao token); `services/api.js` ganha `getMeusIntegradores()`; `PipelineAgendamentos.jsx`/`Agendamentos.jsx`:
  - Botões **Sincronizar / Confirmar (OP3) / Registrar Falta (OP4) / Remover Falta (OP5)** só renderizam se o integrador do agendamento (via `id_convenio` → capabilities) suportar a OP canônica correspondente.
  - Resposta 403 das OPs → toast claro ("Operação não suportada pelo integrador X / Integrador não habilitado"), nunca estado de erro silencioso.
- `Usuarios.jsx` (admin) permanece: o CRUD de vínculos já grava espaço W e continua funcionando (D8/FND-10).

---

## 12. MAPA FINAL — OPs a criar nos integradores 100 e 101

### 12.1 Situação atual (após esta onda)

| Integrador | OPs canônicas ativas | Papel |
|---|---|---|
| **101 ABA_CLMF** | `sincronizar_agendamentos`, `consultar_carteirinha`, `confirmar_agendamento`, `registrar_falta`, `remover_falta`, `atualizar_rc` (todas já existem como rotinas op1–op6; recebem canônica na 0102) | Referência completa do domínio agendamento |
| **100 Evoluir** | `importar_pacientes`, `atualizar_data_pts`, `importar_corpo_clinico`, `baixar_faturados`, `consultar_documentos` (op1/op4/op5/op6/op7; op2/op3 permanecem internas de chain) | Domínio pacientes/faturamento |

### 12.2 OPs a criar no Evoluir (100) — ONDA 2 ✅ IMPLANTADA (ver `plano_evoluir_implantacao_ops.md`)

Backlog original (para histórico); as 4 OPs foram implantadas na onda Evoluir 28–29/12/2026 — numeração física real: OP9 (sync), OP11 (falta), OP12 (remover falta), OP10 (confirmar); ordem de valor seguiu D-E6 (falta → remover → confirmar):

| # | OP canônica a criar no 100 | Roteiro |
|---|---|---|
| E1 | `sincronizar_agendamentos` | Análise do portal sistemaevoluir.com.br (endpoints de agenda) → `100-evoluir/op/op8_sincronizar_agendamentos.py` → registro no catálogo (`ativo=false` até homologar) → strategy `evoluir.py` ganha o método → UI libera botão Sincronizar |
| E2 | `confirmar_agendamento` | Idem (confirmação de sessão/atendimento no portal) |
| E3 | `registrar_falta` | Idem + mapeamento `motivos_faltas` → código de motivo do Evoluir (hoje `id_mapeado` é específico do CLMF; se divergir, criar mapa por integrador na estratégia) |
| E4 | `remover_falta` | Idem (par de E3) |

> Regras da onda 2: seguir `Local_worker/PADROES_ROTINAS.md` (pasta `op/`, op0_login existente, fallback auto-login); cada OP nova = arquivo + linha no catálogo (public+worker) + método na estratégia + consumer + gating UI já automático via capabilities. Nada de hardcode novo.

### 12.3 OPs a criar no ABA_CLMF (101) — nenhuma nesta onda

O 101 já cobre todo o domínio canônico de agendamento definido. Extensões futuras (novas canônicas) seguem o mesmo rito da onda 2: proposta → catálogo → estratégia → UI.

---

## 13. TASKS DEV (detalhadas)

> Padrões obrigatórios em todas: Pydantic schemas no topo do arquivo de rota; `HTTPException` com `detail` em português; erros 400/403/404/422/502 conforme convenção; queries sempre com filtro `user_id == get_effective_user_id(current_user)` quando aplicável; log persistido em `worker.logs` nos pontos de dispatch; nomenclatura snake_case; migration SQL numerada e idempotente; atualizar `CHANGELOG.md` na entrega.

### FASE 0 — Fundação de dados

**DEV-00 — Auditoria dos espaços de ID (W×P)** · *Backend/DB · 0,5d*
- Rodar no Supabase (script `backend/scripts/audit_integrador_ids.py`, seguindo o estilo de `test_scripts/validate_migrations_0096_0100.py`):
  1. `SELECT id_integrador, id_convenio, sigla FROM public.integradores ORDER BY id_integrador;`
  2. `SELECT id_integrador, sigla, tipo_operacao FROM worker.integradores ORDER BY id_integrador;`
  3. `SELECT ui.id_integrador, COUNT(*) FROM public.user_integradores ui GROUP BY 1;` vs join com `convenios.id_integrador`
  4. Vínculos órfãos: `user_integradores.id_integrador` sem par em `public.integradores` e/ou `worker.integradores`.
- **Critério de aceite**: relatório no PR indicando W≡P ou divergências; decisão go/no-go da migration 0103 registrada.

**DEV-01 — Migration 0102 (+0103 condicional) e models** · *Backend/DB · 1d*
- Arquivos: `backend/migrations/0102_catalogo_canonico_operacoes.sql` (+ `0103_realinha_integradores_public.sql` se DEV-00 divergir), `backend/models.py`, `backend/scripts/run_migrations_0102.py`.
- Conteúdo: Seção 6 (colunas + unique partial + seeds + backfill + espelho public); models com `operacao_canonica`.
- **Critérios de aceite**: migration idempotente (re-run sem erro); seeds retornam exatamente 6 canônicas no 101 e 5 no 100 (`SELECT id_integrador, operacao_canonica FROM worker.integrador_operacoes WHERE operacao_canonica IS NOT NULL`); backfill cria ≥0 vínculos sem conflito; `pytest` existente (40+ testes) verde.

### FASE 1 — Enforcement

**DEV-02 — Dependencies de vínculo + correção de escopo** · *Backend · 1,5d*
- Arquivos: `backend/dependencies.py` (novos `get_integradores_agendamento_usuario` e `require_integrador_agendamento`), `backend/routes/agendamentos.py` (aplicar nos 4 endpoints + corrigir FND-08 nas linhas 1519, 1594, 202-204).
- **Critérios de aceite**: gestor sem vínculo → 403 nas 4 rotas; gestor com vínculo CLMF → passa; sub-usuário do gestor herda vínculos; admin bypass; `pytest` com testes desses casos.

### FASE 2 — Strategy no hub

**DEV-03 — Pacote base/registry/canônico** · *Backend · 1d*
- Arquivos: `backend/services/integrador_strategy/{__init__,base,canonico,registry}.py`.
- **Critérios de aceite**: `get_strategy(101)→AbaClmfStrategy`, `(100)→EvoluirStrategy`, `(999)→NullStrategy`; `capabilities()` lê catálogo (mockado em teste) e respeita `ativo`; zero import circular.

**DEV-04 — Estratégia CLMF (101)** · *Backend · 1,5d*
- Arquivos: `backend/services/integrador_strategy/clmf.py`.
- Migrar de `routes/agendamentos.py` (linhas 190-234, 1418-1488, 1497-1568, 1577-1639): montagem de params, credenciais `UserConvenio(101)`, mapeamento `motivo_falta.id_mapeado → tipo_desagendamento`, criação de Job, atualização de `execucao_status`.
- **Critérios de aceite**: paridade funcional 1:1 com as rotas atuais (payloads e Jobs idênticos); métodos `criar_job` por OP canônica + `consumir_resultado` (migra handlers `_sync_aba_clmf_op1/op2` e blocos de status Confirmado/Falta/A Confirmar de `guias_sync_service.py:1154-1216`).

**DEV-05 — Estratégia Evoluir (100) + NullStrategy** · *Backend · 1d*
- Arquivos: `backend/services/integrador_strategy/evoluir.py`, `base.py` (NullStrategy).
- Evoluir: OPs canônicas do domínio pacientes/faturamento criam jobs standalone (hoje em `routes/jobs.py:451-454`); OPs 🔴 (falta/confirmar/sincronizar) → 403 pela ausência no catálogo.
- **Critérios de aceite**: `registrar_falta` no Evoluir → 403 *"Operação não suportada pelo integrador Evoluir."*; ops existentes continuam funcionando; consumer atual do 100 (`guias_sync_service.py:764, 865-905`) migrado para a estratégia.

**DEV-06 — Rotas integrador-agnósticas** · *Backend · 1,5d*
- Arquivos: `backend/routes/agendamentos.py` (4 endpoints viram fachadas finas da estratégia).
- Regras: integrador resolvido via `agendamento.id_convenio → convenios.id_integrador`; agendamentos mistos (integradores diferentes no mesmo lote) → 400 *"Selecione agendamentos de um mesmo integrador."*; `POST /sincronizar`: sem `id_integrador` no body e 1 vínculo → usa-o; >1 vínculo → exige `id_integrador` (400 se ausente).
- **Critérios de aceite**: nenhum literal `101`/`100` remanescente nas rotas de agendamento (grep); contrato de resposta preservado (`{status, message, job_id}`) — frontend sem breaking change.

**DEV-07 — Consumo de resultados e workflow via estratégia** · *Backend · 1d*
- Arquivos: `backend/services/guias_sync_service.py`, `backend/routes/workflow_trigger.py`.
- `sync_completed_worker_jobs`: branch por integrador → `get_strategy(...).consumir_resultado(job)` (mantém handlers legados para integradores tipo convenio: 6, Goiânia etc. — fora do escopo agendamento). `workflow_trigger.py:74`: fallback `op5_confirmar/op2_executar` → resolução via catálogo/estratégia.
- **Critérios de aceite**: resultado de job op4 do 101 processado pela estratégia com `result_consumed=true`; workflow do 101 sem literal hardcoded; loop de sync 5s e webhook fallback inalterados.

### FASE 3 — backend_worker

**DEV-08 — Validação de catálogo + endpoint de operações** · *backend_worker · 1d*
- Arquivos: `backend_worker/routes/jobs.py`, `backend_worker/models/` (model leve de `Convenio` public ou query SQL), `backend_worker/routes/` (novo `GET /api/v1/integradores/operacoes`).
- **Critérios de aceite**: POST job com `(integrador 101, rotina 'op9_inexistente')` → 422 sem gravar; rotina válida → 201 (fluxo atual); rotinas de integradores tipo convenio sem cadastro → aceitas (compat); `X-API-Token`/Bearer preservados.

### FASE 4 — Local_worker

**DEV-09 — Dispatcher data-driven + guarda de rotina** · *Local_worker · 1,5d*
- Arquivos: `Local_worker/Worker/dispatcher.py` (pick_server 643-660 + pré-validação), `Local_worker/Worker/models.py` (model `Convenio` public se necessário).
- **Critérios de aceite**: job convenio 21 → roteado por `tipo_operacao` do integrador 3; servers `:agendamento` (9005/9006) recebem jobs dos integradores tipo agendamento sem hardcode; cache TTL 300s com invalidação no ciclo; guarda rejeita rotina não ativa com `status='error'` + mensagem em `worker.logs`; smoke test dos 7 servers subindo.

### FASE 5 — Frontend

**DEV-10 — Endpoint /api/integradores/meus** · *Backend · 0,5d*
- Arquivos: `backend/routes/integradores.py`.
- **Critérios de aceite**: retorna apenas integradores vinculados ativos do tenant com `operacoes` canônicas ativas; sub-usuário vê os do gestor; admin vê todos; resposta cacheável no cliente.

**DEV-11 — Gating de UI por capabilities** · *Frontend · 1,5d*
- Arquivos: `frontend/src/services/api.js`, `src/pages/Login.jsx`, `src/pages/PipelineAgendamentos.jsx`, `src/pages/Agendamentos.jsx`.
- **Critérios de aceite**: usuário só-CLMF vê OP3/OP4/OP5/Sincronizar; usuário só-Evoluir não vê botões de falta/confirmação e não recebe 403 ao navegar; 403 de race (vínculo revogado durante sessão) → toast claro; `npm run build` + lint OK.

### FASE 6 — Testes e documentação

**DEV-12 — Suíte pytest** · *Backend/backend_worker · 1,5d*
- Arquivos: `backend/tests/test_integrador_strategy.py`, `test_enforcement_integrador.py` (+ worker validation se aplicável em lógica pura).
- Padrão da suíte: lógica pura, `MagicMock`/`SimpleNamespace`, sem banco real, docstrings referenciando QA-XX.
- **Critérios de aceite**: ≥15 testes novos cobrindo registry/capabilities/403/bloqueio/backfill (função pura de vínculos)/mapeamento motivo→portal; suíte integral verde.

**DEV-13 — Documentação** · *Todos · 0,5d*
- Arquivos: `fluxos.md` (seção estratégia de integradores), `docs/api_integration_guide.md` (capabilities + validação 422), `CHANGELOG.md`, `docs/runbook_integradores_agendamento.md` (novo — como vincular cliente, ativar/desativar OP, diagnóstico de 403/422), `graphify update .` (regra `.agents/rules/graphify.md`).
- **Critérios de aceite**: revisão do PO; runbook com os 3 cenários de erro mais prováveis.

**Total estimado: ~13,5 dias-DEV + QA (abaixo).**

---

## 14. TASKS QA (validação de entregas e consonância com escopo/padrões)

> Cobertura dupla: automação (pytest/scripts, rodada por DEV-12) + checklist manual E2E registrado em `Local_worker/docs/Testes_QA.md` (padrão da casa). Cada cenário: pré-condição → passos → resultado esperado. QA assina a Seção 15 (DoD).

| ID | Cenário | Pré-condição | Resultado esperado |
|----|---------|--------------|--------------------|
| QA-01 | Enforcement gestor sem vínculo | Gestor sem `user_integradores` para 101, com `user_convenios(101)` e agendamentos CLMF | `POST /registrar-falta-portal`, `/confirmar-portal`, `/remover-falta-portal`, `/sincronizar` → **403** "Integrador ABA_CLMF não habilitado"; nenhum Job criado |
| QA-02 | Enforcement gestor com vínculo | Gestor com vínculo 101 (via backfill da 0102 ou admin) | As 4 rotas criam Job normalmente; comportamento igual ao pré-refactor (payload diff vazio) |
| QA-03 | Sub-usuário herda vínculo | Sub-usuário (`parent_user_id`) do gestor do QA-02, dono não é o `current_user.id` | Operações aceitas (bug FND-08 corrigido); dados gravados no tenant do gestor |
| QA-04 | OP não suportada (Evoluir) | Gestor vinculado apenas ao 100 com agendamentos Evoluir | `registrar/confirmar/remover-falta` → **403** "Operação não suportada pelo integrador Evoluir."; botões correspondentes **ocultos** na UI |
| QA-05 | OP4 CLMF end-to-end | Vínculo 101 + worker 9005/9006 ativo | Job `op4_registrar_falta` → Selenium → webhook/sync loop → `Agendamento` status "Falta" + `result_consumed=true`; log `worker.logs` completo |
| QA-06 | Validação backend_worker (camada 2) | — | `POST /api/v1/jobs` com rotina inexistente no catálogo do integrador → **422**, job não criado; rotina válida → 201 |
| QA-07 | Roteamento data-driven (camada 3) | Jobs de convenios 21 (integrador 3, tipo convenio) e 101 (agendamento) na fila | 21 → servers `:convenio` (9000-9004); 101 → servers `:agendamento` (9005/9006); **sem** hardcode no `pick_server` (grep limpo) |
| QA-08 | Backfill sem quebra | Snapshot pré-0102 | Após 0102: todos os tenants com `user_convenios` em 100/101 possuem vínculo correspondente; contagem confere com script de auditoria; zero órfãos |
| QA-09 | Regressão geral | Suíte completa | pytest 40+ novos/antigos verdes; cron integrador 3 dispara `op1_consulta` normal; workflows (`/workflow/trigger`) funcionais para 101 e convenios; webhook fallback (`main.py:203-233`) consumindo jobs órfãos; `npm run build`/lint OK; smoke imports das OPs 100/101 no Local_worker |
| QA-10 | Consonância com padrões (code review) | PRs das DEV-00..13 | Checklist: sem literals 100/101 nas rotas do hub; Pydantic no topo; erros PT-BR; migrations idempotentes; `CHANGELOG` atualizado; runbook publicado |

---

## 15. DAG DE EXECUÇÃO

```
Fase 0 (paralelo):  DEV-00 (auditoria)
                    └→ DEV-01 (0102 [+0103]) ─────────────┐
Fase 1:             DEV-02 (pós DEV-01)                    ├─ QA-08
Fase 2:             DEV-03 (pós DEV-01)                    │
                    ├→ DEV-04, DEV-05 (paralelo, pós DEV-03)
                    └→ DEV-06 (pós DEV-02+04+05) → DEV-07 (pós DEV-06)
Fase 3 (paralelo c/ F2): DEV-08 (pós DEV-01)
Fase 4 (paralelo c/ F2): DEV-09 (pós DEV-01)
Fase 5:             DEV-10 (pós DEV-03) → DEV-11 (pós DEV-10+DEV-06)
Fase 6:             DEV-12 (contínuo, assinado por fase) → DEV-13
QA completo (QA-01..QA-10) após F5; QA-05/QA-07 exigem frota local de homologação.
```

## 16. DoD GLOBAL

1. Migrations 0102(+0103) aplicadas e registradas (`migrations_log`/runner), idempotentes, com script de validação;
2. Nenhum literal de integrador (100/101) nas rotas do hub nem no `pick_server` do dispatcher;
3. Enforcement ativo: sem vínculo → 403 nas 4 rotas; OP ausente → 403 + botão oculto; backend_worker 422;
4. Paridade funcional CLMF (payloads/Jobs/status) com o comportamento pré-refactor (QA-02/QA-05 assinados);
5. Suíte pytest verde (40+ existentes + ≥15 novos); build/lint frontend OK; smoke worker OK;
6. Docs atualizadas (`fluxos.md`, `api_integration_guide.md`, runbook novo, `CHANGELOG.md`, graphify).

## 17. RISCOS & ROLLBACK

| Risco | Mitigação / Rollback |
|---|---|
| `public.integradores` divergente do espaço W (FK mentirosa) | DEV-00 audita ANTES de tudo; 0103 transacional com drop/re-add de FK; se inviável em janela, D8 fallback: tratar FK como referência lógica (remover constraint) e documentar |
| Backfill habilitar integrador para tenant que não deve tê-lo | Backfill copia apenas o que o tenant JÁ opera via `user_convenios` (semântica conservadora); admin pode desvincular pela tela Clientes |
| Regressão no fluxo CLMF (maior risco de negócio) | DEV-04 exige paridade 1:1; QA-02 com diff de payloads; feature de rollout: manter handlers antigos de `guias_sync_service` por 1 release como fallback morto (flag env `STRATEGY_LEGACY_FALLBACK`) |
| Dispatcher com cache stale de `tipo_operacao` | TTL 300s + refresh no ciclo de manutenção + fallback ao comportamento atual por 1 ciclo + WARN em `worker.logs` |
| Jobs legados sem integrador (rotinas tipo convenio puro) rejeitados pela camada 2 | Validação só aplicada quando `convenios.id_integrador` existe E integrador está no catálogo; senão aceita (compat) |
| UI sem capabilities (token antigo sem dados no localStorage) | Frontend busca `/integradores/meus` no boot se ausente; falha de rede → esconde botões (fail-closed) com aviso |
| Rollback geral | 0102/0103 aditivas (coluna/índice/inserts) — rollback = drop column + delete vínculos de backfill (script reverso anexo ao runner); código: revert de PRs por fase (fases independentes) |

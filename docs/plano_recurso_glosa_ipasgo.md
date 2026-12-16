# Plano — Recurso de Glosa IPASGO (Importação OP10 + Envio OP16)

> Status: **implementado** (2026-11-02). Ref CHANGELOG `[2026-11-02]`.
> Fluxo: protocolo do lote → job **OP10** importa itens glosados → justificativas vinculadas na tela → job **OP16** envia ao portal (`SalvarDigitacaoParcialmente`).

## Decisões de produto

| Decisão | Racional |
|---|---|
| OP10 = importação (stub existente implementado) | Slot já reservado no `op_map` e no catálogo `convenio_operacoes` (0064) |
| OP16 = envio (`op16_enviar_recurso_glosa.py`, nova) | OP15 já existe e trata de observação de guia no regulador (outro domínio) |
| Tabela de itens: `recurso_glosa_itens` (UNIQUE `id_lote+chave`) | `lotes_convenio` guarda cabeçalhos; nome deixa claro que são itens |
| `justificativas_glosa` por tenant | Mesmo padrão de `motivos_faltas` (CRUD simples, status Ativo/Inativo) |
| `valor_recurso` nulo → `unitário × qtde` no envio | Bate com o exemplo real (130×1=130); mantido intacto no banco |
| Envio = 1 job por lote, POSTs em chunks de 200 | Endpoint é de digitação parcial; payload grande não depende de N jobs |
| OP10 encadeada após OP16 | Padrão OP15→OP11: atualiza o estado no hub sem custo extra |
| Filtro por data = `faturamento_lotes.dataRealizacao` | Item de glosa não tem data própria; fatura é resolvida por lote+guia+procedimento |

## Arquitetura entregue

```
Frontend (RecursoGlosa.jsx)
  └─ POST /jobs/ rotina op10_recurso_glosa {protocolo, id_lote_interno}
  └─ POST /api/recurso-glosa/lotes/{id}/enviar {item_ids?}
        └─ monta servicos do DB + credenciais → _send_jobs_to_worker (OP16)
Worker (6-ipasgo)
  ├─ op10: bootstrap RecursoGlosa → Carregar → PesquisarServicosLote (1..N) → itens normalizados
  └─ op16: SalvarDigitacaoParcialmente (chunks) → encadeia op10
Hub (guias_sync_service → recurso_glosa_service)
  ├─ OP10: upsert (id_lote, chave) + resolução carteirinha/base_guia/faturamento
  └─ OP16: status Enviado + data_envio (+ refresh via OP10 encadeada)
```

## Arquivos

| Camada | Arquivo |
|---|---|
| Migration | `backend/migrations/0114_recurso_glosa.sql` + `backend/scripts/apply_migration_0114.py` |
| Models | `backend/models.py` (`LoteConvenio.protocolo`, `JustificativaGlosa`, `RecursoGlosaItem`) |
| Worker | `Local_worker/Worker/6-ipasgo/op/op10_recurso_glosa.py` · `op/op16_enviar_recurso_glosa.py` · `core/webplan_client.py` (+3 métodos) · `core/scraper.py` (op_map +`"16"`) |
| Hub | `backend/services/recurso_glosa_service.py` · `services/guias_sync_service.py` (hooks OP10/OP16) · `routes/recurso_glosa.py` · `routes/jobs.py` (validações + is_standalone) · `main.py` (router) |
| Frontend | `frontend/src/pages/RecursoGlosa.jsx` · `services/recursoGlosa.js` · `components/Sidebar.jsx` · `App.jsx` |

## Endpoints

| Método | Rota | Função |
|---|---|---|
| GET | `/api/recurso-glosa/lotes` | Lotes IPASGO + agregados (itens, c/ justificativa, enviados, valores) |
| PUT | `/api/recurso-glosa/lotes/{id}/protocolo` | Grava protocolo (capa) do lote |
| GET | `/api/recurso-glosa/itens` | Itens com filtros `id_lote, guia, paciente, data_inicio, data_fim, status, limit, skip` |
| POST | `/api/recurso-glosa/itens/justificativa` | `{id_lote, item_ids\|todos, justificativa_id}` — aplicação em massa |
| GET/POST/PUT/DELETE | `/api/recurso-glosa/justificativas[...]` | CRUD do catálogo (soft delete) |
| POST | `/api/recurso-glosa/lotes/{id}/enviar` | `{item_ids?}` → job OP16 (ausente = todos prontos) |

## Parâmetros dos jobs

- **OP10**: `protocolo` (obrigatório), `id_lote_interno` (obrigatório), `cod_prestador`/credenciais (injetados pelo backend).
- **OP16**: `protocolo`, `id_lote_interno`, `servicos[] = {chave, chave_ut_serv, quantidade_glosada, valor_unitario_glosado, valor_recurso, justificativa}`.

## Checklist QA

### Banco / Migration
- [x] `apply_migration_0114.py` aplicada (2026-11-02) e idempotente (reaplicada sem erro/duplicidade)
- [x] `lotes_convenio.protocolo` visível; tabelas `justificativas_glosa` e `recurso_glosa_itens` criadas
- [x] Catálogos com op10 (descrição nova) e op16 ativos nos 3 esquemas (`worker.integrador_operacoes`, `public.integrador_operacoes`, `public.convenio_operacoes`)

### OP10 (validação local feita; E2E pendente)
- [x] Helpers: guia `024887878`→`24887878`; `0.00.11.19-3`→`00011193`; `ValorRecurso` nulo preservado; `NumeroDePaginas` lido da raiz e de dentro de `Servicos` (Carregar)
- [x] Portal real (job 23632, protocolo 895854): login OP0 + bootstrap OK; **120 páginas / 2.393 itens** nos logs; extração completa sem erros
- [x] Persistência dos 2.393 itens no lote 193 (pós fix do envelope, reprocessado via `scripts/reprocessar_recurso_glosa.py`): 2.240/2.393 com carteirinha resolvida, 2.393/2.393 com base_guia e faturamento (filtro por data OK), guias sem zeros à esquerda, códigos AMB normalizados
- [x] Bug do envelope corrigido: worker envelopa como `{status, data, job_id}` → `_desempacotar_resultado` no consumer (OP10 e OP16)
- [ ] Protocolo inexistente → erro claro com o código do protocolo
- [ ] Sessão expirada → HTML detectado, refresh de cookies e retry (×3)
- [ ] Re-execução não duplica itens (UNIQUE `id_lote+chave`) e preserva justificativa/status/data_envio — idempotência já comprovada no reprocess do 23632 (0 inseridos, 2.393 atualizados); falta validar com justificativas aplicadas

### Sync (hub)
- [ ] Itens com `carteirinha_id`/`base_guia_id`/`id_faturamento_lote` resolvidos quando existem (fallbacks: sem DV, guia isolada)
- [ ] Beneficiário inexistente não quebra (campos NULL + `nome_segurado` na tela)
- [ ] `result_consumed=True` após consumo; lote sem `protocolo` é preenchido

### OP16
- [x] Payload idêntico ao exemplo real (`Capa` int; `ValorRecurso` 130 para item nulo 130×1; `PesquisarRecursosSalvos:false`)
- [ ] Chunking em >200 serviços com log por chunk; itens marcam `Enviado`+`data_envio`; OP10 encadeada atualiza `justificativa_portal` sem derrubar o status
- [ ] Serviço sem justificativa → erro com as chaves (bloqueio antes do POST)

### API
- [ ] Filtros guia/paciente/data/status server-side com paginação; data usa `faturamento_lotes.dataRealizacao`
- [ ] "Aplicar a todos" = 1 request; envio sem itens prontos → 400 com mensagem
- [ ] Isolamento multi-tenant (lote de outro usuário → 404)

### Frontend
- [ ] Submenu "Recurso de Glosa" após Protocolo SADT; accordion abre na rota
- [ ] Importar desabilitado sem protocolo salvo; polling 15s após acionar (banner "atualizando automaticamente")
- [ ] Fluxo E2E: importar → filtrar → justificar (individual e em massa, com cadastro de nova justificativa) → enviar → itens "Enviado" → re-importação mantém Enviado

## Metodologia
Lean (OP10+import já entrega valor isolada; épicos independentes), clean code/DRY (reuso de `_close_notification_robust` e `_normalizar_codigo` da OP11 via importlib — padrão da OP15; router/serviço dedicados), modularidade (`guias_sync_service` apenas delega ao `recurso_glosa_service`).

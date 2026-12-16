# Plano — OP19: Anexar Arquivo à Guia (Conferência de Faturamento IPASGO)

> Status: **implementado** (2026-11-05). Ref CHANGELOG `[2026-11-05]`. Graphify atualizado.
> Fluxo (atualizado): no modal **Anexos** do lote o usuário informa **uma PASTA** (somente o nível da pasta, sem subpastas) → backend lista todos os `.pdf`, para cada um extrai senha (11 dígitos) e **guia = 8 primeiros dígitos**, valida e cria **1 job OP19 por arquivo válido** → worker faz upload multipart ao portal. Arquivos avulsos continuam aceitos; jobs pendentes duplicados são ignorados.

## Endpoint do portal

```
POST https://novowebplanipasgo.facilinformatica.com.br/ConferenciaFaturamento/AnexarArquivoGuia
  ?capaLoteId={protocolo}&numeroGuiaOperadora={guia}
multipart/form-data:
  arquivo: filename="rhaviluizgoncalvesdacruz24768401331.pdf", Content-Type: application/pdf
```

Exemplo real: senha `24768401331` → guia `24768401`, capa `903505` (lote 101671).

## Decisões de produto

| Decisão | Racional |
|---|---|
| **OP19 = `op19_anexar_arquivo_guia`** | 17/18 ocupadas (conferência); OP9 permanece stub (fluxo antigo) |
| Entrada por **caminhos locais** (textarea, 1 por linha) no modal Anexos do GestaoLotes | Frota local roda na mesma máquina dos arquivos; como o PO especificou |
| Parse do filename: regex `(?<!\d)(\d{11})\.pdf$` → senha; guia = `senha[:8]` | Non-digit antes evita ambiguidade (12+ dígitos); formato guia 8/senha 11 confirmado no schema (`gemini_client.py:87-95`) |
| Validações antes de criar job: arquivo existe + `.pdf` + ≤5MB + **guia pertence ao lote** (`faturamento_lotes.Guia`) + senha casa com `base_guias` | Evita jobs fadados ao erro; 5MB = mesmo limite do `op1_autorizar_facplan` |
| Jobs criados direto (`db.add(Job rotina "19")`) em `routes/lotes.py`; credenciais resolvidas pelo scraper via `user_id` | Mesmo padrão do PUT `/lotes/itens` (OP18) |
| Consumer: rotina 19 (`marcar_guia_com_anexo`) + OP17 (`ListarAnexosGuia`) | Ao finalizar OP19, marca `tem_anexo=True` nos itens da guia; na OP17, consulta `/ConferenciaFaturamento/ListarAnexosGuia` por guia única (ou `TemAnexo` do payload) e persiste `faturamento_lotes.tem_anexo` (migration 0117) |
| WebPlanClient: primeiro multipart do projeto — `files=` sem Content-Type manual (requests gera boundary); bytes lidos 1× e re-wrap por tentativa | Padrão retry×3/refresh-sessão/HasError da casa (`post_conferir_item`) |

## Arquivos

| Camada | Arquivo |
|---|---|
| Migration | `backend/migrations/0116_anexar_arquivo_guia.sql` + `scripts/apply_migration_0116.py` (seeds 3 catálogos, sem DDL) |
| Worker | `Local_worker/Worker/6-ipasgo/op/op19_anexar_arquivo_guia.py` · `core/webplan_client.py` (+`post_anexar_arquivo_guia`) · `core/scraper.py` (op_map `"19"`) |
| Hub | `routes/lotes.py` (POST `/lotes/{id}/anexos/analisar` e `/lotes/{id}/anexos`; helper `_parse_anexo_filename`) · `routes/jobs.py` (validação OP19 + is_standalone) · `services/guias_sync_service.py` (ROTINAS_NAO_IMPORTAVEIS += 19) |
| Frontend | `GestaoLotes.jsx` (botão Anexos + modal textarea→preview→criar jobs) · `Importacoes.jsx` (caminhos OP19: protocolo/guia/senha/caminho) |
| Docs | este doc + CHANGELOG + `graphify update .` |

## Params do job (OP19)

`{protocolo (capaLoteId), numeroGuiaOperadora, senha, caminho_arquivo, nome_arquivo}` + `user_id`.

## Endpoints novos

- `POST /api/lotes/{id_lote}/anexos/analisar` `{caminhos:[...]}` → `[{caminho, arquivo, senha, guia, valido, motivo}]`
- `POST /api/lotes/{id_lote}/anexos` `{caminhos:[...]}` → `{criados, rejeitados:[{arquivo, motivo}]}` (1 job por válido; exige `lote.protocolo`)

## Checklist QA

**Local**: py_compile + carga via importlib; asserts do parse (`rhaviluizgoncalvesdacruz24768401331.pdf` → senha `24768401331`/guia `24768401`; rejeita 12 dígitos e não-PDF); multipart com field `arquivo` + filename original; `npm run build`.
**Homologação (lote 101671/protocolo 903505)**: analisar 3 caminhos (válido / guia fora do lote / inexistente) → preview correto; criar jobs → OP19 sobe o PDF (log `anexo_enviado`, retorno do portal sem HasError); re-import OP17 mostra `TemAnexo` na guia; job success na Importações.
**Docs/Ops**: migration 0116 aplicada e idempotente; restart do hub; `graphify update .` executado.

## Tasks

| # | Task | Status |
|---|------|--------|
| T1 | Migration 0116 (seeds OP19) + script aplicador | ✅ aplicada e idempotente |
| T2 | WebPlanClient `post_anexar_arquivo_guia` (multipart) | ✅ |
| T3 | OP19 + `op_map` | ✅ (carga via importlib validada; asserts do parse OK) |
| T4 | Backend: analisar/criar anexos + validações jobs + consumer no-op | ✅ |
| T5 | Frontend: modal Anexos no GestaoLotes + campos OP19 nas Importações | ✅ (`npm run build` OK) |
| T6 | Migration + docs + CHANGELOG + `graphify update .` | ✅ (14.181 nós / 38.106 arestas) |

**Pendente**: homologação com portal real (checklist acima) + restart do hub.

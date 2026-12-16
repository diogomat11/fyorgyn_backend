# Plano — OP21: Anexar Arquivo ao Recurso de Glosa (IPASGO)

> Status: **plano (não implementado)** — 2026-11-06.
> Base: OP19 (`op19_anexar_arquivo_guia`, anexo por guia na Conferência de Faturamento) + OP10/OP16 (Recurso de Glosa).
> Objetivo: o hub passa a **enviar os anexos do recurso de glosa de um protocolo**, reaproveitando a estrutura da OP19 (pasta → 1 job por PDF → monitor/reprocessar/abortar) e a navegação/sessão da OP16 (`GuiasTISS/RecursoGlosa` com cookies da OP0).

---

## 1. Análise das requisições

### 1.1 `AnexarArquivoGuia` (referência — OP19, já implementada)

```
POST /ConferenciaFaturamento/AnexarArquivoGuia?capaLoteId={protocolo}&numeroGuiaOperadora={guia}
multipart/form-data: arquivo = <PDF>
```

Um único POST sobe o arquivo **e** o vincula à guia. Isso está em `WebPlanClient.post_anexar_arquivo_guia`.

### 1.2 `RecursoGlosa/SaveFile` (novo)

```
POST /RecursoGlosa/SaveFile
{"param": "<base64>"}
```

**O `param` é Base64 de um JSON UTF-8** (decodificado e confirmado):

```json
{
  "NumeroProtocolo": 895854,
  "PathFileName": "C:\\inetpub\\wwwroot\\IPASGO\\NovoWebPlan\\Uploads\\Temp\\n05jo3bjdxcqng5unidaecas\\abraaopereiracarvalho-24533543382.pdf",
  "FileName": "abraaopereiracarvalho-24533543382.pdf"
}
```

| Campo | Significado | Origem |
|---|---|---|
| `NumeroProtocolo` | capa/protocolo do recurso (mesmo 895854 da OP10/OP16) | `lotes_convenio.protocolo` |
| `PathFileName` | **caminho no SERVIDOR do portal** (`Uploads\Temp\<pasta aleatória>\<arquivo>`) | **resposta de um upload anterior ao Temp** (ver 1.3) |
| `FileName` | nome original do arquivo | nome do PDF local |

> **Resposta à dúvida do usuário:** o payload não existe pronto em lugar nenhum — o JS do portal monta o JSON e aplica `btoa(...)` (Base64) no navegador. O ponto crítico é o `PathFileName`: o portal gera uma pasta temporária aleatória no servidor (`n05jo3b...`) durante um upload prévio, e devolve esse caminho. O `SaveFile` apenas **confirma/move** o arquivo temporário para o protocolo. Logo, **não dá para fabricar o `PathFileName`**: precisa ser lido da resposta do upload ao Temp.

### 1.3 `Upload/SendFile` (Upload temporário ao servidor — Mapeado)

Identificado diretamente no frontend do portal (`Local_worker/repositories.js:5128` em `UploadRepository.sendFile` e `Local_worker/js_page.js:7726` em `InputFile.sendFile`):

```
POST /Upload/SendFile
multipart/form-data:
  file: <binário do PDF> (filename original)
  uniqueTempFolderId: "" (opcional/vazio)
headers:
  Referer: https://novowebplanipasgo.facilinformatica.com.br/GuiasTISS/RecursoGlosa
  X-Requested-With: XMLHttpRequest
```

**Resposta do portal:**
```json
{
  "Data": "C:\\inetpub\\wwwroot\\IPASGO\\NovoWebPlan\\Uploads\\Temp\\n05jo3bjdxcqng5unidaecas\\abraaopereiracarvalho-24533543382.pdf",
  "HasError": false,
  "Message": null
}
```
O campo `Data` retorna a string exata do `PathFileName` gerada temporariamente no servidor IIS!

### 1.4 `RecursoGlosa/GetAnexos` (Listagem e Verificação)

```
GET /RecursoGlosa/GetAnexos?chaveCapa={protocolo}
headers:
  Referer: https://novowebplanipasgo.facilinformatica.com.br/GuiasTISS/RecursoGlosa
  Accept: */*
```

**Resposta:**
```json
[
  {
    "Id": 24378337,
    "Data": "06/11/2026",
    "Excluido": false,
    "Nome": "abraaopereiracarvalho-24533543382.pdf",
    "Tamanho": 99,
    "Usuario": "WEB_HOSP",
    "IdTipoAnexo": null,
    "DescTipoAnexoGuia": null,
    "DataExclusao": null
  }
]
```

### 1.5 Fluxo Completo Mapeado (100% Desbloqueado)

O fluxo real de envio de 1 anexo é automatizável em 3 passos na mesma sessão:
```
[1] POST /Upload/SendFile (multipart: file=<PDF>)
    → Lê `response["Data"]` que contém `PathFileName`
[2] POST /RecursoGlosa/SaveFile
    → payload: {"param": base64(json({"NumeroProtocolo": p, "PathFileName": path, "FileName": nome}))}
[3] GET  /RecursoGlosa/GetAnexos?chaveCapa={protocolo}
    → Valida que `Nome == FileName` e `Excluido == false`
```

> [!NOTE]
> A função de criptografia (`cryptography` em `Local_worker/repositories.js:7061`) confirmou que o payload é simplesmente UTF-8 codificado em Base64 padrão do `JSON.stringify(model)`:
> `sMyBase64 = base64EncArr(strToUTF8Arr(JSON.stringify(param)))`.

---

## 2. Decisões de produto

| Decisão | Racional |
|---|---|
| **OP21 = `op21_anexar_recurso_glosa`** | 0–20 ocupadas (OP20 = validar código beneficiário; OP9 stub legado) |
| Anexo é **por protocolo (capa)**, não por guia | `SaveFile` só recebe `NumeroProtocolo`; sem `capaLoteId + guia`. Atende o "ao invés de extrair guia a guia, apenas requisitar o envio" |
| **Sem parse de senha/guia** do nome do arquivo e sem validar guia no lote | Não há guia no payload. Validações mantidas: existe, `.pdf`, ≤5MB, não vazio |
| Entrada: **pasta ou arquivos**, 1 job por PDF | Mesma UX/estrutura da OP19 (`_expandir_caminhos_anexos`) |
| Sessão = OP0 (login pelo scraper) + bootstrap em `GuiasTISS/RecursoGlosa` | Mesmo do OP16: `op10.bootstrap_recurso_glosa_context`; cookies/CSRF herdados do Selenium via `WebPlanClient` |
| Fluxo do job: **upload Temp → SaveFile** (2 POSTs na mesma sessão) | `PathFileName` do passo 1 alimenta o passo 2; retry atômico do par (nunca reutilizar `PathFileName` de tentativa anterior) |
| Reuso integral do circuit-breaker/cascata/fail-fast da OP19 | Mesmo portal, mesmo risco de bloqueio 403/429 |
| Dedup de jobs pendentes por `protocolo + caminho_arquivo` | Igual OP19 |
| Hub: nova rota em `routes/recurso_glosa.py` (não em `lotes.py`) | Módulo/aba dono do protocolo; `_lote_do_usuario` já faz o isolamento multi-tenant |

---

## 3. Arquitetura

```
Frontend RecursoGlosa.jsx  (botão "Anexos" no card/linha do lote — mesmo modal da OP19)
  ├─ POST /api/recurso-glosa/lotes/{id}/anexos/analisar   {caminhos[]}
  ├─ POST /api/recurso-glosa/lotes/{id}/anexos            {caminhos[]} → N jobs OP21
  ├─ GET  /api/recurso-glosa/lotes/{id}/anexos/status     (monitor, polling)
  ├─ POST /api/recurso-glosa/lotes/{id}/anexos/reprocessar
  └─ POST /api/recurso-glosa/lotes/{id}/anexos/abortar
Worker (6-ipasgo) — op21
  1. valida arquivo local
  2. bootstrap RecursoGlosa (op10)  → WebPlanClient(referer=GuiasTISS/RecursoGlosa)
  3. client.post_upload_temp_recurso_glosa(...)  → PathFileName      [T0]
  3a. client.get_anexos_recurso_glosa(protocolo) → se Nome já existe e !Excluido: pula (idempotência)
  4. client.post_save_file_recurso_glosa(protocolo, PathFileName, FileName)
        └─ param = base64(json({NumeroProtocolo, PathFileName, FileName}))
  5. client.get_anexos_recurso_glosa(protocolo) → confirma Nome presente e !Excluido (senão erro)
Hub (guias_sync_service → recurso_glosa_service)
  └─ OP21 finalizada: marca anexo enviado (contagem por lote) — sem tocar nos itens
```

### 3.1 `WebPlanClient` (+2 métodos, `core/webplan_client.py`)

```python
def post_upload_temp_recurso_glosa(self, nome_arquivo, bytes_arquivo) -> dict:
    # multipart (campo/URL definidos em T0) — padrão post_anexar_arquivo_guia:
    # files=, sem Content-Type manual, BytesIO por tentativa, HTML => "Sessão Rejeitada",
    # 403/429/"bloqueio" => ValueError de bloqueio. Retorna PathFileName.

def post_save_file_recurso_glosa(self, protocolo, path_file_name, file_name) -> dict:
    payload = {"NumeroProtocolo": int(protocolo), "PathFileName": path_file_name, "FileName": file_name}
    param = base64.b64encode(json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
                             .encode("utf-8")).decode("ascii")
    # POST /RecursoGlosa/SaveFile  JSON {"param": param}
    # headers = _recurso_glosa_headers() + Content-Type application/json;charset=UTF-8
    # NÃO usar _recurso_glosa_request (retry x3 interno) — 1 tentativa por job, como OP19.
```

Pontos de cuidado:
- `json.dumps` default escapa `\` como `\\` no JSON — idêntico ao exemplo (`C:\\inetpub\\...`); conferir bytes decodificando o exemplo real em teste.
- Ordem de chaves igual ao exemplo (`NumeroProtocolo`, `PathFileName`, `FileName`); `separators` compacto (o exemplo não tem espaços).
- Header `Referer` = `GuiasTISS/RecursoGlosa`, mesmo de `_recurso_glosa_headers()`. Se o portal exigir `__RequestVerificationToken`, T0 mostrará; hoje o módulo funciona só com cookies.

### 3.2 `op21_anexar_recurso_glosa.py` (novo)

Estrutura copiada de `op19_anexar_arquivo_guia.py` com ajustes:

| OP19 | OP21 |
|---|---|
| bootstrap = `op17.bootstrap_conferencia_context` | bootstrap = `op10.bootstrap_recurso_glosa_context` (via `importlib`, igual OP16) |
| `post_anexar_arquivo_guia(capa, guia, nome, bytes)` | `upload_temp` → `save_file` |
| params: `protocolo, numeroGuiaOperadora, senha_guia, caminho_arquivo` | params: `protocolo, id_lote_interno, caminho_arquivo, nome_arquivo` |
| circuit-breaker filtra rotina `19/op19_...` | filtra rotina `21/op21_...` |
| retorno `anexo_enviado` + guia | retorno `anexo_recurso_enviado` + `protocolo`, `arquivo`, `path_file_name`, `bytes`, `resposta_portal` |

Para evitar duplicar ~200 linhas de helpers (`_is_falha_portal`, `_abortar_fila_protocolo`, `_checar_circuit_breaker`, `_bump_updated_at`, `_validar_arquivo`), **extrair para um módulo compartilhado** `op/_anexos_common.py` (parametrizado por conjunto de rotinas) e fazer OP19/OP21 importarem dele — DRY. Refatoração da OP19 deve ser **mecânica e coberta por teste de regressão** (ver 5).

Registrar em `core/scraper.py` (`op_map`): `"21": "op21_anexar_recurso_glosa"`, e estender as checagens `is_op19` (pré-flight, fail-fast, cascata, linhas ~274–432) para incluir OP21 (usar helper `_is_op_anexo(rotina)`).

### 3.3 Backend (hub)

| Arquivo | Mudança |
|---|---|
| `backend/migrations/0119_anexar_recurso_glosa.sql` + `scripts/apply_migration_0119.py` | seed OP21 nos 3 catálogos (`worker.integrador_operacoes`, `public.integrador_operacoes`, `public.convenio_operacoes`), igual 0116; sem DDL |
| `routes/recurso_glosa.py` | rotas de anexos (analisar/criar/status/reprocessar/abortar), reaproveitando `_expandir_caminhos_anexos` (mover para util compartilhado ou importar de `routes/lotes.py`). Sem `_parse_anexo_filename` e sem checagem de guia. Exige `lote.protocolo` |
| `routes/jobs.py` | validação OP21 (`protocolo`, `caminho_arquivo`) + `is_standalone` + lista de rotinas (linhas ~527 e ~662) |
| `services/guias_sync_service.py` | ramo `rotina in ["21","op21_anexar_recurso_glosa"]` → `recurso_glosa_service.marcar_anexo_enviado` (no-op de itens; incrementa contagem) e `ROTINAS_NAO_IMPORTAVEIS += 21` |
| `services/worker_service.py` | generalizar `sync_and_abort_op19_jobs`/`e_cascata_op19` para aceitar OP21 |
| (opcional) migration/coluna | `lotes_convenio.qtd_anexos_recurso` ou tabela `recurso_glosa_anexos(id_lote, arquivo, status, data_envio)` para exibir "anexado" na tela. **Decisão em aberto (7)** |

### 3.4 Frontend

"Manter mesma estrutura e frontend, com algumas modificações":

- Reaproveitar o modal **Anexos** do `GestaoLotes.jsx` (abas *monitor / novo*, polling, reprocessar, abortar). Extrair para componente `components/AnexosModal.jsx` parametrizado por `{ basePath, label, rotinaLabel, mostrarGuia }`; usado por `GestaoLotes` (OP19, com colunas senha/guia) e `RecursoGlosa` (OP21, **sem colunas senha/guia**, só arquivo/status/tentativas).
- `RecursoGlosa.jsx`: botão **Anexos** ao lado de "Importar", habilitado só com protocolo salvo (mesma regra do Importar). Textarea continua aceitando pasta ou caminhos; texto do rótulo: "Somente PDF ≤ 5MB; não é necessário nomear com a senha da guia".
- `services/recursoGlosa.js`: `analisarAnexos`, `criarAnexos`, `statusAnexos`, `reprocessarAnexos`, `abortarAnexos`.
- `Importacoes.jsx`: caminhos OP21 (protocolo + caminho_arquivo), como a OP19.

---

## 4. Tasks

| # | Task | Dep. | Status |
|---|---|---|---|
| **T0** | **Mapear upload temporário, SaveFile e GetAnexos** | — | ✅ Concluído (mapeado via `UploadRepository.sendFile` em `repositories.js`) |
| T1 | Migration 0119 (seed OP21) + script aplicador idempotente | — | Pronto para implementar |
| T2 | `WebPlanClient`: `post_upload_temp_recurso_glosa` + `post_save_file_recurso_glosa` + `get_anexos_recurso_glosa` (+ teste do Base64) | T0 | Pronto para implementar |
| T3 | Extrair `_anexos_common.py`; OP19 passa a usá-lo (regressão) | — | Pronto para implementar |
| T4 | `op21_anexar_recurso_glosa.py` + `op_map "21"` + ajustes de scraper | T2, T3 | Pronto para implementar |
| T5 | Backend: rotas de anexos do recurso, `jobs.py`, `guias_sync_service`, `worker_service` | T1 | Pronto para implementar |
| T6 | Frontend: `AnexosModal` compartilhado + integração no `RecursoGlosa.jsx` + service | T5 | Pronto para implementar |
| T7 | CHANGELOG + este doc + `graphify update .` | tudo | Pendente |

---

## 5. Checklist QA

**Local (sem portal):**
- [ ] `base64.b64decode(param)` do exemplo real == JSON do `post_save_file...` para o mesmo input (bytes idênticos)
- [ ] `py_compile` OP21/OP19/scraper; carga via `importlib`
- [ ] Regressão OP19 após extração de `_anexos_common` (circuit-breaker/cascata inalterados)
- [ ] Validação: inexistente, não PDF, vazio, >5MB, pasta → mensagens claras
- [ ] `npm run build`

**Homologação (protocolo 895854):**
- [ ] 1 PDF → job OP21 `success`, `PathFileName` retornado no log, anexo visível no portal em Recurso de Glosa
- [ ] Pasta com N PDFs → N jobs; reprocessar/abortar funcionam
- [ ] Sessão expirada (HTML) → "Sessão Rejeitada", navegador invalidado, re-login no próximo job
- [ ] 403/429 → aborta fila do protocolo (cascata) sem rotular como bloqueio os jobs em cascata
- [ ] Protocolo inexistente/sem permissão → erro explícito
- [ ] Multi-tenant: lote de outro usuário → 404
- [ ] Mesmo nome de arquivo enviado 2× → comportamento do portal (duplica ou rejeita) documentado

---

## 6. Riscos

| Risco | Mitigação |
|---|---|
| `PathFileName` é do servidor e expira (pasta Temp) | Upload (`Upload/SendFile`) e `SaveFile` no mesmo job, imediatos; nunca persistir/reutilizar |
| Bloqueio por volume (muitos PDFs) | Reuso do circuit-breaker + delay entre jobs; considerar 1 worker por protocolo |
| Refatorar OP19 pode regredir produção | Extração mecânica + testes de regressão; fazer T3 em commit separado |
| Encoding (acentos/espaços no nome) | `ensure_ascii=False` vs `True` — validar compatibilidade com UTF-8/Base64 idêntico a `repositories.js:cryptography` |

---

## 7. Perguntas e Alinhamentos

1. ~~**Upload ao Temp**~~: Resolvido via `Upload/SendFile`.
2. **Vínculo com guia/item**: Confirmado que no portal o anexo do recurso de glosa é **exclusivamente por protocolo/capa** (`NumeroProtocolo` e `chaveCapa`).
3. **Exibir anexos já enviados**: Usaremos `GetAnexos` para listar os anexos presentes no portal ou exibir o monitor de jobs do lote.
4. **Acionamento**: Modal "Anexos" dedicado no `RecursoGlosa.jsx` (mesmo fluxo da OP19: colar caminhos ou pasta → analisar → criar jobs), desacoplado do botão "Enviar Recurso" para permitir anexar antes ou depois de enviar as justificativas.
5. **Identificador da Operação**: **OP21** (`op21_anexar_recurso_glosa`) e migration **0119**.

## Metodologia
Lean (T0 antes de qualquer código), DRY (módulo comum de anexos, modal compartilhado), reuso da sessão OP0/bootstrap da OP10, e 1 tentativa por execução de job com retry controlado pelo dispatcher (padrão OP19).

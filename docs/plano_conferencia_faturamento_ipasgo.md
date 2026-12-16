# Plano — OPs 17/18: Conferência de Faturamento IPASGO (novo modal)

> Status: **implementado** (2026-11-03). Ref CHANGELOG `[2026-11-03]`.
> O portal substituiu o modal de faturamento: o fluxo agora vive em **ConferenciaFaturamento**, endereçado por **protocolo (capa)** — ex.: lote `100557` ↔ protocolo `899116`. OP6/OP7 inativadas (sem exclusão).

## Fluxo entregue

```
GestaoLotes (coluna Protocolo inline) ──Sincronizar──▶ job OP17 {protocolo, numero_lote, id_lote_interno}
OP17: Index?protocolo → ObterProcedimentos → itens normalizados (letra A/P/R; sem data → 'I' Inapto)
Sync: upsert faturamento_lotes (detalheId=IdServico, letra + espelho int A→67/P→78/R→82/I→NULL)
Ações (PUT /lotes/itens, conciliação ×6, ConferirTodos) ──▶ job OP18 {protocolo, idServico, status, dataRealizacao}
OP18: ConferirItem (status) + EditarDataRealizacao (data dd/MM/yyyy, prestador sem DV)
Sync: itens_sucesso → letra+int+data
Chain OP13_poll ▶ job 17 (protocolo do LoadLotes se expuser, senão lote_convenio.protocolo)
```

## Decisões

| Decisão | Detalhe |
|---|---|
| Status em duas colunas | `status_conferencia TEXT` (A/P/R/I/F, fonte nova) + Integer legado espelhado (67/78/82, I→NULL, F→78) — telas antigas e conciliação seguem funcionando |
| Fora do Prazo ('F') | Portal recusa qualquer ação na guia expirada ("prazo de faturamento expirado"); a OP17 **não** expõe o bloqueio (letra vem 'P') — só aparece na OP18. Consumer da OP18 marca 'F' + mensagem em `portal_meta.fora_prazo`; itens 'F' ficam fora do ConferirTodos, com envio bloqueado (frontend + 400 no backend), igual Inapto (2026-12-04, ref lote 106616/guia 25473630) |
| Inapto ('I') | `DataProcedimento` vazio → não habilitado a faturar: badge cinza, sem ciclo manual, sem envio (frontend + validação 400 no backend) |
| OP18 = confirmação + data juntas | Comportamento do novo portal: `ConferirItem` e, quando há data, `EditarDataRealizacao` na mesma operação; `itens_erro` distingue `etapa` 'conferencia' (status não aplicado → hub reverte ao `statusAnterior`) vs 'data' (status aplicado, só a data recusada) |
| Prestador sem DV | `EditarDataRealizacao` usa "01889" (de "01889-2"), como o `Capa.CodigoPrestador` |
| Mapeamento legado→portal | 67→'Aceito', 82→'Recusado', 78→'Pendente' (premissa a validar em homologação) |
| Import exige lote+protocolo | `lotes_convenio.protocolo` (coluna 0114), editável inline no GestaoLotes quando `form_config.requer_protocolo` |
| Inativação OP6/OP7 | `ativo=FALSE` nos `integrador_operacoes` + DELETE no seletor `convenio_operacoes` + fora do `is_standalone`; arquivos/consumers legados preservados |

## Arquivos

| Camada | Arquivo |
|---|---|
| Migration | `backend/migrations/0115_conferencia_faturamento.sql` + `scripts/apply_migration_0115.py` |
| Worker | `op/op17_importar_conferencia.py` · `op/op18_conferir_faturamento.py` · `core/webplan_client.py` (+3 métodos) · `core/scraper.py` (op_map) · `op/op13_poll_lote.py` (captura `Protocolo`) |
| Hub | `services/faturamento_conferencia_service.py` · `services/guias_sync_service.py` (branches 17/18 + chain 13_poll→17) · `routes/jobs.py` (validações/is_standalone) · `routes/lotes.py` (PUT itens→18 + PUT protocolo) · `routes/conciliacao.py` (6 blocos→18) · `lote_strategy/ipasgo.py`/`base.py` (rotina_sync=17, requer_protocolo) |
| Frontend | `pages/GestaoLotes.jsx` |

## Parâmetros dos jobs

- **OP17**: `protocolo` (obrigatório), `numero_lote`, `id_lote_interno`, credenciais injetadas.
- **OP18**: `protocolo` (obrigatório), `codigoPrestador`, OU unitário `{idServico, idDetalhe?, status, dataRealizacao?}` OU batch `{itens: [...]}`.

## Checklist QA

### Migration 0115 (validada)
- [x] Aplicada e idempotente; coluna `status_conferencia` criada
- [x] Catálogos: 17/18 ativos nos 3; 6/7 `ativo=FALSE` (integradores) e fora do seletor público

### Local (validado)
- [x] OPs 17/18 carregam via importlib; op_map registra "17"/"18"
- [x] Asserts com o anexo: IdServico 95681242 sem data → 'I'; `/Date(1790823600000)/` → date; CodigoItem "50001183"; Valor 55; OP18: 67→Aceito/82→Recusado/78→Pendente; "01889-2"→"01889"
- [x] Zero `rotina="7"` em lotes.py/conciliacao.py; 6/7 fora do is_standalone; `npm run build` OK

### Homologação (pendente — lote 100557 / protocolo 899116)
- [ ] OP17: login + bootstrap fecha notificação; ObterProcedimentos traz 134 guias; itens persistem por IdServico sem duplicar (re-import); lote grava numero_lote 100557 e protocolo 899116
- [ ] Inaptos: letra 'I' + int NULL + sem data; não aparecem em ConferirTodos; envio bloqueado (frontend e 400 no backend)
- [ ] OP18 unitário: POST ConferirItem(status=Aceito) + EditarDataRealizacao(04/10/2026, prestador sem DV); item vira A/67 com data
- [ ] OP18 batch (conciliar/reverter/manual/manual-ag/editar/excluir lote-ag): job 18 com N itens; retorno itens_sucesso aplicado
- [ ] **Premissas**: portal aceita 'Recusado'/'Pendente' no ConferirItem; chain 13_poll quando LoadLotes não traz Protocolo (job 17 falha com mensagem clara → usuário informa protocolo na tela)
- [ ] Sincronizar sem protocolo → bloqueado com mensagem; badges A/P/R/I com fallback 67/78/82

## Metodologia
Lean (OP17 sozinha entrega valor; inativação reversível), DRY (bootstrap/notificações da OP11 via importlib; consumers seguem padrão recurso_glosa), modularidade (`faturamento_conferencia_service` dedicado; branch OP6 legada intacta), clean code (mapeamentos A/P/R/I↔67/78/82 como constantes nomeadas nos dois lados).

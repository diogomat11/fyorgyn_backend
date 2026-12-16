# Diagnóstico F0 — Discovery TISS (foco IPASGO)

> **Plano de Implantação TISS, etapa E4/F0** · Formato: §18 do prompt mestre (`Prmpt_estruturacao_TISS.md`).
> Data: 2026-12-13 · Fonte de dados: **banco local Docker** (cópia real de produção importada na E3 —
> produção consultada somente leitura). Profiling reproduzível:
> `python backend/scripts/local_db/profiling_f0_tiss.py`.
> Legenda: **[FATO]** = verificado em dado/código nesta fase · **[HIPÓTESE]** = a confirmar na E5/E6.

---

## 1. Resumo executivo

O modelo atual é **item-first e funcional** para o ciclo operacional IPASGO (solicitação → guia autorizada →
agendamento com vínculo por saldo → faturamento por item de portal → conferência → glosa), mas apresenta
**um gap central e cinco lacunas estruturais** para o padrão TISS:

1. **[FATO] 5.992 das 7.504 guias IPASGO (79,9%) são externas** (capturadas do portal, sem solicitação da
   plataforma) — não têm cadeia solicitação→autorização→itens, violando o pipeline canônico e impedindo
   rastreio de origem, autorização parcial e vínculo com `agendamento_itens` futuro.
2. **[FATO] Campos obrigatórios do XML TISS ausentes em massa**: `registro_ans` vazio em 100% dos convênios
   em uso (IPASGO com 7.504 guias); CNES/CBO/conselho/UF do executante preenchidos em apenas **2 de 30**
   `user_convenios`; `carteirinhas` não têm CNS nem validade da carteira (colunas inexistentes).
3. **[FATO] 3.260 guias IPASGO (43%) com cronologia inválida** (`data_autorizacao < data_solicitacao`) —
   a auditoria anti-glosa TISS exige Solicitação ≤ Autorização ≤ Execução ≤ Envio.
4. **[FATO] Versão TISS**: vigente obrigatória é **4.03.00** (desde 01/07/2026); o XML gerado hoje para o
   IPASGO valida contra **tissV3_05_00.xsd** — não existe parametrização de versão por convênio.
5. **[FATO] Execução sem fonte única de verdade**: `base_guias.sessoes_realizadas` (migration 0039) está
   zerada em **100% das 10.465 guias** (todos os convênios); a execução real hoje é inferida de
   `agendamentos.numero_guia` + `faturamento_lotes`.
6. **[FATO] Multi-procedimento existe mas é raro** (33 senhas / 40 guias / 106 sessões compostas, ~0,5%):
   o modelo item-first atual cobre 99,5% dos casos — headers do pipeline (§0.2 do plano) devem ser
   **opcionais**, sem reescrever o operacional.

Prioridade E5+: **P0** cadeia de guias externas + config TISS por convênio; **P1** campos obrigatórios XML +
cronologia; **P2** headers/itens formais, Tabela 38 na glosa, fonte única de execução; **P3** `agendamento_itens`
(fase própria, constraints já travadas no plano §0.3).

---

## 2. Situação atual

Fluxo IPASGO verificado no código/dados — cada OP confirmada no catálogo `worker.integrador_operacoes` (8–25) e
no histórico de `worker.jobs`:

```
Solicitação (UI → job op1_autorizar_facplan) ──┐
                                              ├─→ solicitacoes (guia×terapia, status textual)
Portal IPASGO (FacPlan/Webplan)               │      └─ reconciled → base_guia_id
op11_import_guias_api ── guias autorizadas ───┴─→ base_guias (guia×terapia, saldo, validade+45d [0044])
      (sync: bulk_upsert_guias_from_json)              └─ triggers [0036/0095/0100] distribuem
                                                        agendamentos.numero_guia por saldo
Execução: agendamentos (1 linha/sessão, 1 procedimento) ──→ faturamento_lotes (op6/op7: detalheId do portal)
Conferência: op17/op18 → status_conferencia (0115) · Anexos: op19/op21/op22 (tem_anexo)
Lotes: lotes_convenio (op13/op14) + capa protocolo (0114) · Glosa: recurso_glosa_itens (op10/op16)
XML: docs/xml_tiss_ipasgo.md — gerado/adaptado por lote, XSD tissV3_05_00.xsd
```

**[FATO]** Estado por entidade (local = cópia de produção, 2026-12-13):

| Entidade | Volume | Observações-chave |
|---|---|---|
| `base_guias` | 10.465 (IPASGO 7.504 · UNIMED-GO 2.624 · AMIL 279 · UNIMED-ANA 58) | 1 linha por guia×procedimento |
| `solicitacoes` | 7.368 | Exportada 4.012 · Autorizado 1.503 · Negado 562 · Cancelado 431 · Pendente 294 |
| `agendamentos` | 20.728 | Confirmado 13.451 (13.122 vinculados) · Falta 861 (4 vinculados — desvinculação OK) |
| `faturamento_lotes` | 101.532 | 100% com `detalheId` (idempotência) · 12,2% com `agendamento_id` · 284 com senha/guia_prestador |
| `lotes_convenio` | 53 | 32 Abertos · 20 Cancelados · 1 Cancelando |
| `recurso_glosa_itens` | 2.597 | vínculos completos (lote/carteirinha/base_guia) |
| `protocolo_itens` | 627 | 624 com base_guia · **0 com agendamento_id** |
| `worker.jobs` | 4.214 | IPASGO 2.545 · rotinas top: op18 (992), op19 (870), op11 (267) |

---

## 3. Evidências

Todas as queries estão em `backend/scripts/local_db/profiling_f0_tiss.py` (IDs entre colchetes).

| # | Evidência | Fonte |
|---|---|---|
| E-01 | Guias externas IPASGO: 5.992 sem `solicitacoes` por (guia, convenio, terapia); 12 sem carteirinha; **0** sem `guia_prestador`; controle: 1.512 com solicitação | [A2][A3] |
| E-02 | `solicitacoes` IPASGO **sem job** (origem sync do portal): 1.889 — inclui 862 que hoje estão `Autorizado` (externas pendentes que o reconcile evoluiu), 480 `Negado`, 369 `Cancelado` | [A5] |
| E-03 | Autorização parcial: 21 `solicitacoes` com `qtde_solicitada <> sessoes_autorizadas`; 12 status `Parcialmente autorizada`; em `base_guias` IPASGO qtde_solicitada ≡ sessoes_autorizadas em todas as combinações relevantes | [A6][A7][A4] |
| E-04 | Multi-procedimento: 33 senhas e 40 nº de guia operadora com >1 terapia em `base_guias`; 47 em `solicitacoes`; 37 `numero_guia` atendendo >1 procedimento; **106 pares carteirinha+data com >1 procedimento** (sessão composta = N agendamentos hoje) | [B1–B5] |
| E-05 | DB-009: 72 agendamentos IPASGO com `numero_guia` que não casa com `base_guias.guia`; **0** casam com `senha` (o valor é sempre nº de guia, nunca senha) | [C1][C2] |
| E-06 | Vínculos por status: `Falta` 861 → 4 vinculados (regra de desvinculação funcionando); `A Confirmar` 6.400 → 4.340 vinculados | [C3] |
| E-07 | Execução: `sessoes_realizadas > 0` em **0 de 10.465** guias (todos os convênios); 3.724 guias IPASGO têm agendamentos vinculados válidos — execução real vive nos agendamentos | [C5][D5b] |
| E-08 | Cronologia: 3.260 guias IPASGO (43%) com `data_autorizacao < data_solicitacao`; 0 com validade < autorização; 0 AUTORIZADO sem validade (trigger 0044 OK); 0 com excedente de sessões | [D1–D4] |
| E-09 | Saldo IPASGO: 6.570 consistentes; **934** com `saldo <> autorizadas − realizadas` | [D5] |
| E-10 | 61 agendamentos fora da janela [data_autorizacao, validade] da guia vinculada | [D6] |
| E-11 | `registro_ans` vazio nos 4 convênios em uso: IPASGO (7.504 guias), UNIMED-GO (2.624), AMIL (279), UNIMED-ANA (58) | [E1] |
| E-12 | Executante em `user_convenios` (0087): CNES, nome, conselho, nº conselho, UF e CBO preenchidos em **2 de 30** registros | [E2b][EXTRA1] |
| E-13 | `carteirinhas`: **não existem** colunas CNS nem validade da carteira; há `codigo_beneficiario`(+auditoria 0118) | [E5][EXTRA3] |
| E-14 | Catálogo `procedimentos`: 54 códigos (1 não numérico), todos vinculados a convênio (0 genéricos), 5 convênios cobertos | [E4] |
| E-15 | Glosa: `recurso_glosa_itens` 2.597 (vínculos completos); `justificativas_glosa` = **2** registros texto livre (id/descricao/status) — **sem campo código Tabela 38** | [F3–F5] |
| E-16 | Anexos IPASGO: 79.412 itens sem anexo × 15.124 com anexo (`tem_anexo`, 0117) | [F6] |
| E-17 | `status_conferencia`: 63.867 nulos (coluna criada na 0115 — histórico anterior), I 24.984 · A 8.544 · P 3.927 · R 206 | [F1] |
| E-18 | XML IPASGO atual: gera ~649 guias/2.393 itens por ciclo, validado contra **tissV3_05_00.xsd**; limite 100 guias/mensagem respeitado | `docs/xml_tiss_ipasgo.md` (cabeçalho) |
| E-19 | TISS vigente: **4.03.00 obrigatória desde 01/07/2026** (CNPJ alfanumérico, centro de custo obrigatório, XSD tissV4_03_00, TUSS atualizado) | ANS/gov.br (2026-12-13): [padrão TISS](https://www.gov.br/ans/pt-br/assuntos/prestadores/padrao-para-troca-de-informacao-de-saude-suplementar-2013-tiss/padrao-tiss-julho-2026) · [histórico de versões](https://www.gov.br/ans/pt-br/assuntos/prestadores/padrao-para-troca-de-informacao-de-saude-suplementar-2013-tiss/padrao-tiss-historico-das-versoes-dos-componentes-do-padrao-tiss) |
| E-20 | FKs sem índice (DB-001 do prompt mestre): **0 hoje** (resolvido por 0091/0104/0105 + índices 0124) — alerta desatualizado | [H1] |
| E-21 | RLS: 9 tabelas public, 0 no schema worker; `mfa_code` zerado no local pela import (prod tem coluna — DB-006 segue válido); 3 `worker_api_keys` | [H2][H3] |
| E-22 | `users_id_seq` atrasada na produção (`last_value=21` < `max=99`) — achado da E3, confirmado no local pós-setval | E3 §registro |

---

## 4. Problemas identificados (classificados e priorizados)

| ID | Classe | Prioridade | Problema | Base factual |
|---|---|---|---|---|
| P-01 | MODEL_GAP + BUSINESS_RULE_GAP | **P0** | Guias externas (79,9% do volume IPASGO) sem cadeia solicitação→autorização→itens; sem origem rastreável; autorização parcial sem rastreio por item (21 casos) | E-01, E-02, E-03 |
| P-02 | INTEGRATION_GAP | **P0** | Versão TISS não parametrizada por convênio: IPASGO valida 3.05.00; padrão vigente obrigatório 4.03.00 (desde 01/07/2026) | E-18, E-19 |
| P-03 | DATA_INTEGRITY | **P1** | Campos obrigatórios do XML ausentes: registro ANS (100% dos convênios em uso), CNES/CBO/conselho/UF do executante (2/30), CNS/validade da carteira (colunas inexistentes) | E-11, E-12, E-13 |
| P-04 | DATA_INTEGRITY | **P1** | 3.260 cronologias inválidas (autorização < solicitação) — risco de glosa administrativa em auditoria | E-08 |
| P-05 | MODEL_GAP | **P2** | Execução sem fonte única de verdade (`sessoes_realizadas` morto; execução inferida de agendamentos/faturamento); 934 saldos divergentes; `protocolo_itens.agendamento_id` nunca preenchido (0/627) | E-07, E-09, E-06(protocolo) |
| P-06 | MODEL_GAP | **P2** | Headers do pipeline canônico (§0.2) inexistentes: pedido de solicitação, autorização como entidade (inclusive negada), guia como documento; 106 sessões compostas hoje = N linhas de agendamento | E-04 |
| P-07 | MODEL_GAP | **P2** | Glosa sem código Tabela 38 (`justificativas_glosa` texto livre; 2 registros) — impede relatório de glosa padronizado e recurso estruturado | E-15 |
| P-08 | DATA_INTEGRITY | **P1** | DB-009 confirmado: `agendamentos.numero_guia` TEXT sem FK → 72 órfãos; 61 agendamentos fora da janela de validade da guia | E-05, E-10 |
| P-09 | DATA_INTEGRITY | **P1** | `users_id_seq` atrasada na produção (21 < 99): próximo `INSERT` sem id explícito colide | E-22 |
| P-10 | TECH_DEBT | **P2** | 16 migrations aplicadas em prod sem registro em `migrations_log`; arquivos editados pós-apply divergem do catálogo de prod (3 funções, FKs de `procedimentos` SET NULL × plain, defaults); BOM na 0101 | E2 (histórico_migrations.md, baseline_schema_local.md) |
| P-11 | UX_GAP | **P3** | Origem da solicitação (plataforma × externa) e status por item não visíveis no frontend | E-01, E-02 |
| P-12 | MODEL_GAP (futuro) | **P3** | `agendamento_itens` inexistente (constraints de design já travadas no plano §0.3) | E-04 |

**Alertas do prompt mestre revisados:** DB-001 (FKs sem índice) **resolvido** [E-20]; DB-005 (RLS parcial)
confirmado (9 public / 0 worker) — aceito por design (service_role); DB-006 (segredos) vigente (api_keys/mfa)
— nenhuma alteração de exposição necessária; DB-007 (triggers) mapeado na 0124 (corpos byte-exatos de prod).

---

## 5. Impacto funcional

- **Faturamento IPASGO (crítico):** sem registro ANS/CNES/CBO no cadastro, o XML TISS continuaria sendo
  gerado com placeholders/valores fixos — para 4.03.00 (alvo ANS) isso vira **rejeição de lote**. O ciclo
  atual só funciona porque o portal IPASGO aceita o formato 3.05.00 gerado com os valores que já tem.
- **Auditoria anti-glosa:** cronologia inválida (43% das guias IPASGO) é a causa clássica de glosa
  administrativa (Tabela 38 códigos 1001–1005) — hoje invisível porque não há validação pré-lote.
- **Rastreabilidade:** 80% das guias IPASGO não têm origem — impossível hoje responder "esta senha foi
  solicitada por nós ou veio pronta do convênio?" sem abrir o portal; `agendamento_itens` futuro não terá
  com o que se relacionar nessas guias.
- **Recurso de glosa:** sem código Tabela 38, o KPI de recuperação fica manual (2 justificativas livres).

## 6. Impacto técnico

- Modelo item-first (guia×terapia) **permanece como fonte operacional** (99,5% dos casos com 1 procedimento
  — E-04); headers do §0.2 entram como **enriquecimento opcional** (FKs nullable), sem reescrever
  `bulk_upsert_guias_from_json` (3.147 linhas) nem os triggers de saldo.
- A cadeia de guias externas (P-01) é **aditiva e idempotente** — reaproveita `uq_solicitacao_guia_terapia`
  e o índice funcional 0047; nenhum DROP (N2).
- Versão XML por adapter (P-02): o gerador atual (3.05.00) vira o adapter IPASGO; novo adapter 4.03.00 para
  convênios com webservice — parametrizado por `config TISS por convênio` com vigência.
- `sessoes_realizadas` (P-05): **não reativar a coluna** como escrita manual; criar fonte derivada
  (view `execucoes_por_guia` contando agendamentos válidos + validação contra faturamento).

## 7. Tabelas/componentes envolvidos

| Tabela/Componente | Situação | Ação proposta |
|---|---|---|
| `public.solicitacoes` | nível item; sem origem | `origem` (PLATAFORMA/EXTERNA_PORTAL/IMPORTACAO) + FKs opcionais de header |
| `public.base_guias` | nível item; autorização embutida | FK opcional `autorizacao_id`; manter índice 0047 |
| `public.convenios` | sem registro_ans em uso | backfill de dados (não estrutural) + config TISS (tabela nova, não colunas soltas) |
| `public.user_convenios` | executante 2/30 | tornar CNES/CBO/conselho obrigatórios no perfil TISS por convênio (validação backend) |
| `public.carteirinhas` | sem CNS/validade | `ADD COLUMN IF NOT EXISTS` nullable + captura gradual |
| `public.agendamentos` | 1:1 procedimento; numero_guia TEXT | manter; `agendamento_itens` só na fase própria (§0.3) |
| `public.justificativas_glosa` | texto livre | `codigo_tabela38` + domínio versionado |
| `worker.*` | jobs/locks/integradores | **sem mudança estrutural** (N1) — apenas params de versão TISS no payload quando a OP precisar |

## 8. Solução recomendada (valida o desenho E5 do plano)

1. **Cadeia de guias externas (P0):** `solicitacoes.origem` + serviço idempotente
   (`solicitacao_externa_service`) chamado por `bulk_upsert_guias_from_json` — cria
   solicitação/autorização/itens para guias autorizadas sem origem na plataforma (chave: convenio +
   nº guia operadora/senha + terapia), reaproveitando `solicitacao_reconcile_service` para as pendentes;
   backfill dedicado para as 5.992 existentes.
2. **Config TISS por convênio (P0):** tabela `config_tiss_convenio` (versão TISS, vigência, política de
   guia INDIVIDUAL/PACIENTE_DIA/…, campos opcionais por perfil) — IPASGO: `3.05.00` (adapter atual);
   alvo ANS: `4.03.00` (adapter novo, webservice).
3. **Campos obrigatórios XML (P1):** migration aditiva (carteirinhas CNS/validade; glosa código Tabela 38;
   domínio Tabela 38 versionado) + backfill de dados (registro_ans por convênio, CNES/CBO dos
   prestadores) com validação backend e pendência no frontend.
4. **Cronologia (P1):** backfill corretivo das 3.260 datas (`data_solicitacao := LEAST(data_solicitacao,
   data_autorizacao)` onde flagada) + CHECK `NOT VALID`→`VALIDATE` após saneamento + validação pré-lote.
5. **Execução (P2):** view derivada `execucoes_por_guia` (agendamentos válidos) como fonte de leitura;
   `protocolo_itens.agendamento_id` passa a ser preenchido pelo fluxo de protocolo (ajuste backend).
6. **Headers opcionais (P2):** `solicitacao_pedidos`/`autorizacoes`/`guias` como enriquecimento com FKs
   nullable nas linhas atuais — formaliza o pipeline §0.2 sem quebrar o operacional item-first.
7. **Correções de infra (P1/P2):** `setval(users_id_seq)` em produção (E9, script); decisões de FKs de
   `procedimentos` (whitelist) e alinhamento de arquivos × catálogo (E5).

## 9. Alterações no schema `public` (previstas E5)

Aditivas e idempotentes (N2/N3): `solicitacoes.origem` + colunas de referência externa; FKs nullable para
headers; `carteirinhas.cns`, `carteirinhas.validade_carteirinha`; `justificativas_glosa.codigo_tabela38`;
`tabela38_glosas` (domínio versionado); `config_tiss_convenio`; CHECKs de cronologia `NOT VALID`;
índices por consulta real (nenhum FK sem índice hoje — manter). **Sem DROP/TRUNCATE/renomeação.**

## 10. Alterações no schema `worker`

**Nenhuma estrutural** (N1). Ajustes de payload apenas se uma OP precisar transportar a versão TISS ou a
origem da guia (QA_017: compatibilidade com jobs antigos — params são JSONB, sem migration).

## 11. Alterações backend / backend_worker

- `backend`: `solicitacao_externa_service.py` (idempotente, chamado pelo sync); validações pré-lote TISS
  (cronologia/numeração/TUSS/campos por perfil de versão); adapter XML 4.03.00 + atual 3.05.00; preenchimento
  de `protocolo_itens.agendamento_id`; rotas de config TISS por convênio; backfill script dedicado.
- `backend_worker`: **sem mudança** (bridge de jobs; nada de TISS passa por ela).

## 12. Alterações frontend

- BaseGuias: badge de origem (Plataforma × Externa) e status por item; pendências pré-lote TISS
  (campos faltantes do prestador/convênio); config TISS por convênio (admin); lotes com indicador de
  versão do XML. Estados loading/vazio/erro padrão do projeto.

## 13. Migrations propostas (0125+, ordem sugerida)

| # | Conteúdo | Atende |
|---|---|---|
| 0125 | `solicitacoes.origem` + refs externas + `config_tiss_convenio` (versão/vigência/política) | P-01, P-02 |
| 0126 | Domínios: `tabela38_glosas` + `justificativas_glosa.codigo_tabela38`; CBO domínio | P-07 |
| 0127 | `carteirinhas.cns`/`validade_carteirinha`; CHECKs cronologia `NOT VALID` | P-03, P-04 |
| 0128 | Headers opcionais (pedido/autorização/guia) com FKs nullable nas linhas | P-06 |
| 0129+ | Conforme E5 detalhar (execução derivada é view, sem migration; `agendamento_itens` fica para fase própria) | P-05, P-12 |

Scripts dedicados (não-migration): backfill da cadeia externa (5.992), backfill de dados TISS
(registro_ans/CNES/CBO), saneamento de cronologia, `setval(users_id_seq)` em prod (E9).

## 14. Testes necessários

QA_001–QA_020 (prompt mestre) + QA_IPASGO_EXT_01–04 + QA_ENV_01 (já executado no bloco E0→E3) e novos:
- **QA_F0_CRON_01:** após saneamento, 0 guias com autorização < solicitação; CHECK validado.
- **QA_F0_XML_01/02:** lote IPASGO no adapter 3.05.00 continua válido (regressão); XML 4.03.00 gera e valida
  contra XSD oficial (CNPJ alfanumérico/centro de custo quando o convênio alvo existir).
- **QA_F0_ORFAOS_01:** import de guia nova com `numero_guia` já removido da base não gera órfão (72 atuais
  são legados — auditados, não auto-corrigidos sem regra de negócio).
- **QA_F0_EXEC_01:** view de execução concorda com agendamentos válidos por guia (amostra IPASGO 3.724).
- **QA_F0_ANEXO_01:** pendências pré-lote apontam itens sem anexo exigido (79.412 base atual como cenário).

## 15. Riscos e rollback

| Risco | Mitigação |
|---|---|
| Backfill da cadeia externa duplicar registros | chave idempotente (convenio+guia+senha+terapia) + QA_IPASGO_EXT_02; execução com dry-run e contagens antes/depois |
| Adapter 4.03.00 rejeitado por convênios que usam versão anterior | versão parametrizada por convênio com vigência; adapter 3.05.00 preservado (IPASGO) |
| Saneamento de cronologia alterar dado histórico | backup/snapshot pré-E9; log de alterações por linha; produção só após aprovação |
| Headers opcionais confundirem o operacional atual | FKs nullable + nenhuma query existente muda; usados primeiro pelo XML/diagnóstico |
| `setval` em produção | script dedicado E9 com validação prévia no local (já executado aqui com sucesso) |

Rollback geral: migrations são `ADD COLUMN/CREATE ... IF NOT EXISTS` (no-op reverso ignorado); scripts de
backfill têm contrapartida de log; banco local recriável com E2/E3.

## 16. Pendências e decisões (gate E5)

1. **[HIPÓTESE → E5]** Origem das 3.260 cronologias inválidas: backfill da 0068 teria gravado
   `data_solicitacao` com data da importação (verificar amostra antes do saneamento).
2. **[HIPÓTESE → E8]** O portal IPASGO aceita 3.05.00 porque o upload é manual (FacPlan não valida
   `versaoPadrao`?) — testar envio pontual na janela de teste, com aviso prévio (OP de escrita).
3. **Decisão E5:** FKs de `procedimentos` (arquivo `SET NULL` × prod plain) — adotar o catálogo de prod?
4. **Decisão E5:** manter `sessoes_realizadas` congelado (leitura derivada) ou reativá-lo com trigger a
   partir da view de execução?
5. **Dado de entrada para backfill:** registro ANS por convênio (IPASGO/UNIMED/AMIL) — solicitado ao PO na E5.
6. **Próximo gate:** aprovação expressa da **E5** (desenho final + migrations 0125+ conforme §13).

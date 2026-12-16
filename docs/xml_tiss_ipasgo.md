# XML TISS de Faturamento — IPASGO (diagnóstico + geração do lote 94651)

> Gerado em 2026-11-02. Script: `backend/scripts/gerar_xml_tiss_lote.py`.
> XSDs oficiais da ANS 3.05.00 espelhados de `C:\dev\Facil.Saude.FacTiss\bin\Resources\V3_05_00` (host do webservice TISS da Facil Informática).

## Resultado — lote 94651 (id_lote 193, agosto/2026)

- **649 guias / 2.393 itens / R$ 210.424,00** → 7 arquivos (limite TISS: 100 guias por mensagem), **todos validados 100% contra o XSD tissV3_05_00.xsd**.
- Arquivos em `backend/exports/lote_94651_tiss30500_parte1de7.xml` … `parte7de7.xml` (ISO-8859-1, epílogo com MD5).
- Tipo de guia: `guiaSP-SADT`; prestador identificado por `codigoPrestadorNaOperadora` = "00632-2" (CNPJ não é obrigatório no XSD).

## Fontes dos dados (tudo do hub)

| Campo TISS | Fonte | Cobertura no lote |
|---|---|---|
| numeroGuiaPrestador/Operadora, senha, validade, dataAutorizacao, dataSolicitacao | `base_guias` | 649/649 guias |
| numeroCarteira + nomeBeneficiario | `recurso_glosa_itens` (portal) + `carteirinhas` | carteirinha resolvida em ~40% (resto usa codigo_segurado do portal) |
| codigoProcedimento + descricao | `faturamento_lotes.cod_procedimento_fat` + `base_guias.nome_terapia` | 2.393/2.393 itens |
| valorUnitario/valorTotal | `faturamento_lotes.ValorProcedimento` (1 detalhe = 1 sessão) | 2.393/2.393, Σ bate com o banco |
| profissionalSolicitante (conselho/nº/UF/CBOS) | `corpo_clinico` + `areas_atuacao.cbo` | ver gap abaixo |
| CNES + nomeContratado | `user_convenios.cnes` (NULL) + `users.username` | placeholders — ver pendências |

## Respostas do PO às dúvidas

1. **RegistroANS é do IPASGO (operadora)** — vai no `destino` do cabeçalho e em cada guia. Valor usado: **424188** (Ipasgo Saúde; registro aprovado pela ANS em 27/09/2024). Colunar em `convenios.registro_ans` (id 6).
2. **Razão social é da clínica (contratado)** — usada em `contratadoSolicitante/Executante`. Hoje lida de `users.username` ("Clinica Larissa Martins Ferreira"); ideal cadastrar razão social formal (+CNPJ) no prestador.
3. **CBO/profissional** — o vínculo já existe (`corpo_clinico.id_area → areas_atuacao.cbo`), e o gerador escolhe o profissional da **área da guia**. Gap atual: só 1 profissional apta (psicóloga CRP 5773 GO) → ela assinou as 649 guias, inclusive fono/TO. **E dá para importar da guia sim**: a API de faturamento do portal (`LoadDetalhes`/dialog de procedimento) retorna `NumConselho/NomeConselho/UFConselho/CNS/CNPJ` do executante por item — futura OP pode persistir por detalhe.

## Pendências antes de um envio real (ordem de bloqueio)

1. **CNES** do executante (placeholder `0000000`) — cadastrar `user_convenios.cnes` ou `--cnes`.
2. **Profissionais por área** com conselho+registro+UF (corpo clínico: 90 sem área/preenchimento; 1 fono incompleta) — o gerador passa a escolher sozinho.
3. **Constantes a confirmar contra o XML que o próprio portal gera** (`Relatorios/GetXmlServico`): `codigoTabela` (usado "22"/TUSS; portal resolve por prestador via `CodigoTabelaPrestador`), `tipoAtendimento` ("09"), `indicacaoAcidente` ("0") e a regra exata do hash MD5 (implementado: MD5 hex da mensagem sem epílogo, ISO-8859-1).
4. CNS e hora dos atendimentos são **opcionais** no XSD (omitidos).

## Reproduzir

```bash
cd backend
python scripts/gerar_xml_tiss_lote.py 94651 --cnes 1234567
```

## Spike: tentativa de baixar o XML gerado pelo portal (2026-11-02)

Script `Local_worker/baixar_xml_servico_portal.py` (login OP0 real + sessão WebPlanClient). Resultado:

- `LoadLotes` revelou campos valiosos por lote: **`CodigoFatura`** (94651→1691296), `TipoPrestador` (2), `CodigoPrestador` ("00632"), `DataProcessamento`, `Valor/ValorLiquido` — hoje não persistimos nada disso.
- `Relatorios/GetXmlServico` (sync e Assync+Check, com `codigoFatura` correto): responde consistentemente **"Não há informações para geração do Demonstrativo de Análise de Contas"** — testado na fatura atual (1691296) e na mais antiga processada do prestador (lote 5841/fatura 44263, de 2024). O endpoint gera o XML do **Demonstrativo de Análise de Contas** (mensagem TISS distinta), não o XML do lote de faturamento — e esse dado não é publicado no portal do IPASGO.
- `DemonstrativoCobranca/GetCobrancas` → 404 (módulo não implantado no IPASGO); `DemonstrativoPagamento/Pesquisar` → 500 (parâmetros distintos; de qualquer forma é XML de pagamento, não de faturamento).
- Os módulos XML ativos no portal: **`RecebeXMLTISS/*` (upload de XML pelo prestador)** e `AuditoriaRetrospectiva/GetXmlTiss` (auditoria da operadora).

**Conclusão**: o portal **não expõe download do XML de lotes criados via web** — a opção "faturamento XML" do IPASGO é o fluxo de **envio** (prestador sobe XML TISS em vez de digitar). Portanto a geração local (XSD-validada) é o caminho para exportação, e as constantes pendentes (codigoTabela/tipoAtendimento/indicacaoAcidente/hash) só se confirmam com um envio real ao fluxo XML ou com a operadora. Evolução natural (Fase 2): submeter nossos XMLs pelo fluxo RecebeXMLTISS/webservice, substituindo a digitação web.

**Bônus do spike**: vale persistir `LoadLotes.CodigoFatura/DataProcessamento/Valor` (opção: coluna em `lotes_convenio` ou `faturamento_lotes`) — habilita demonstrativos e conciliação de pagamento no futuro.

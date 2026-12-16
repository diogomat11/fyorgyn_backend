---
name: padrao-tiss-ans-clinicas
description: Guia operacional completo e skill técnica de toda a cadeia do Padrão TISS (ANS) para clínicas, recepção e faturamento médico — da prescrição e elegibilidade à autorização, execução, preenchimento de guias, geração de XML, auditoria prévia, demonstrativos e recurso de glosas.
---

# Skill Operacional: Cadeia Completa do Padrão TISS (ANS) para Clínicas, Recepção e Faturamento Médico

Este documento estabelece o fluxo padrão, regras de negócio, validações críticas e estrutura técnica do **Padrão TISS (Troca de Informações na Saúde Suplementar)** regulamentado pela **Agência Nacional de Saúde Suplementar (ANS)** (RN nº 501/2022 e atualizações), cobrindo desde a entrada do paciente até o recebimento financeiro e recurso de glosas.

---

## 1. Visão Geral da Cadeia TISS na Clínica

O ciclo de faturamento na saúde suplementar é linear e interdependente. Uma falha na recepção impacta diretamente na glosa do faturamento semanas depois.

```text
[1. Prescrição / Pedido Médico]
        │
        ▼
[2. Recepção: Elegibilidade & Biometria/Token]
        │
        ▼
[3. Solicitação & Autorização Prévia (Senha)]
        │
        ▼
[4. Execução do Atendimento & Coleta de Assinaturas]
        │
        ▼
[5. Preenchimento Técnico das Guias (TUSS / CBO / CID)]
        │
        ▼
[6. Auditoria Interna (Pré-Faturamento) & Lote XML + Hash MD5]
        │
        ▼
[7. Envio à Operadora & Protocolo de Recebimento]
        │
        ▼
[8. Retorno: Demonstrativo de Análise de Conta (Glosas)]
        │
        ▼
[9. Recurso de Glosa & Conciliação Financeira]
```

---

## 2. Os 5 Componentes do Padrão TISS (Base Regulatória)

Todo sistema de clínica, recepcionista e faturista deve compreender os pilares definidos pela ANS:

1. **Organizacional:** Define o conjunto de regras operacionais, prazos de envio, fluxos de atendimento e responsabilidades entre prestadores e operadoras.
2. **Conteúdo e Estrutura:** Define a arquitetura de dados e os layouts obrigatórios das guias em papel e eletrônico (Consulta, SP/SADT, Honorário Individual, Internação, Outras Despesas, Recurso de Glosa, Demonstrativos).
3. **Representação de Conceitos em Saúde (TUSS):** A **Terminologia Unificada da Saúde Suplementar**, que padroniza os códigos de procedimentos (Tabela 22), materiais/OPME (Tabela 19), medicamentos (Tabela 20), taxas/diárias (Tabela 18), além de tabelas de domínio (CBO, Conselho Profissional, Via de Acesso, Técnica Utilizada, etc.).
4. **Segurança e Privacidade:** Estabelece requisitos de sigilo médico, proteção de dados (LGPD), rastreabilidade de logs, uso de certificado digital (ICP-Brasil) e integridade de arquivos XML via cálculo de **Hash MD5**.
5. **Comunicação:** Define os meios e métodos de troca eletrônica de mensagens (Webservices SOAP/XML com schemas XSD oficiais da ANS ou upload manual em portais das operadoras).

---

## 3. Etapa a Etapa: Operação da Recepção ao Faturamento

### Etapa 1: Prescrição Médica (Solicitação)
Antes de agendar ou autorizar qualquer exame/procedimento, a recepção deve auditar o pedido médico físico ou digital:
* **Dados obrigatórios no pedido:** Nome completo do beneficiário, data da solicitação (atenção ao prazo de validade do pedido, geralmente 30 a 90 dias conforme regra da operadora), descrição clara do exame/procedimento, justificativa clínica/indicação clínica (obrigatória para procedimentos com Diretriz de Utilização - DUT), assinatura e carimbo com número do conselho (CRM/CRO/etc.) do profissional solicitante.
* **Regra de ouro:** Pedidos rasurados, sem data, com data futura ou sem justificativa clínica em exames de alta complexidade (ex.: ressonância, tomografia, terapias seriadas) devem ser devolvidos antes do atendimento.

---

### Etapa 2: Recepção — Elegibilidade e Validação do Beneficiário
No momento do agendamento e confirmada no *check-in* presencial:
* **Conferência Documental:** Documento oficial com foto + carteirinha física ou virtual da operadora.
* **Checagem de Elegibilidade (Portal/Webservice):**
  * Verificar se o plano está **ativo** e sem bloqueio financeiro.
  * Conferir **número da carteira** (exatamente com zeros à esquerda/dígitos verificadores), **validade da carteira** e **CNS (Cartão Nacional de Saúde)** quando exigido.
  * Verificar **segmentação assistencial** (Ambulatorial, Hospitalar, Referência, Odontológico) e **abrangência geográfica** (Municipal, Estadual, Nacional).
  * Checar **carências** ou Cobertura Parcial Temporária (CPT) para o procedimento solicitado.
* **Validação Presencial (Antifraude):** Coletar **biometria facial/digital**, **token** enviado ao app/SMS do beneficiário ou leitura de QR Code no ato da recepção.

---

### Etapa 3: Autorização Prévia
* **Consultas Eletivas:** Em regra, dispensam autorização prévia, exigindo apenas validação de elegibilidade/token no ato.
* **Exames, Terapias e Procedimentos (SP/SADT):**
  * **Sem necessidade de autorização prévia:** Exames laboratoriais simples ou raios-X básicos (conforme rol contratual da operadora) podem ser autorizados automaticamente no sistema.
  * **Com necessidade de autorização prévia:** Exames de imagem complexos, cirurgias ambulatoriais, sessões de fisioterapia/psicologia/fonoaudiologia exigem envio prévio da solicitação + laudos/justificativa clínica.
* **Dados críticos gerados na autorização:**
  * **Número da Guia na Operadora** (gerado pelo sistema da operadora).
  * **Senha de Autorização** e **Data de Validade da Senha** (nunca executar o procedimento se a senha estiver vencida ou com status "Em Análise" / "Negado").
  * **Quantidade Autorizada vs. Quantidade Solicitada** (a clínica só pode faturar o que foi efetivamente autorizado e executado).

---

### Etapa 4: Execução do Atendimento e Coleta de Assinaturas
Após a realização da consulta, exame ou sessão terapêutica:
* **Data de Execução:** Deve corresponder exatamente ao dia em que o atendimento ocorreu (nunca anterior à data da autorização ou da solicitação, exceto em urgência/emergência comprovada).
* **Assinaturas Obrigatórias na Guia Física/Impressa:**
  1. **Assinatura do Beneficiário ou Responsável** (com data do atendimento). Em terapias seriadas (ex.: 10 sessões de fisioterapia na mesma guia), coletar **uma assinatura e data para cada sessão realizada**.
  2. **Assinatura e Carimbo do Profissional Executante** (com número do conselho e UF).
* **Registros Clínicos (Prontuário):** O laudo do exame ou evolução clínica/ficha de presença deve estar arquivado no prontuário eletrônico ou físico para respaldar eventuais auditorias retrospectivas.

---

### Etapa 5: Preenchimento Técnico das Guias (Campo a Campo Crítico)

#### A. Guia de Consulta
Utilizada exclusivamente para consultas médicas em consultório/ambulatório.
* **Campos 1 a 3:** Registro ANS da operadora, Número da Guia no Prestador e Data da Autorização (quando houver).
* **Campos 4 a 7 (Dados do Beneficiário):** Número da carteira, validade, atendimento a RN (Recém-Nascido), nome completo.
* **Campos 8 a 11 (Dados do Contratado Executante):** Código na Operadora ou CNPJ/CPF, Nome do Contratado, Código CNES (Cadastro Nacional de Estabelecimentos de Saúde — obrigatório).
* **Campos 12 a 16 (Profissional Executante):** Nome do médico, Conselho Profissional (ex.: `06` para CRM), Número no Conselho, UF, **Código CBO (Classificação Brasileira de Ocupações)** compatível com a especialidade executada.
* **Campos 17 a 22 (Dados do Atendimento):**
  * **Indicação de Acidente:** `0` (Acidente ou doença relacionada ao trabalho), `1` (Trânsito), `2` (Outros), `9` (Não acidente — padrão na maioria dos casos).
  * **Data do Atendimento:** DD/MM/AAAA.
  * **Tipo de Consulta:** `1` (Primeira consulta), `2` (Retorno — atenção ao prazo de retorno gratuito definido pela operadora, geralmente 15 a 30 dias), `3` (Pré-natal), `4` (Por encaminhamento).
  * **Tabela:** `22` (TUSS Procedimentos).
  * **Código do Procedimento:** `10101012` (Consulta em consultório no horário normal ou preestabelecido).
  * **Valor do Procedimento:** Conforme tabela contratual negociada (CBHPM, AMB ou pacote).

#### B. Guia de Serviço Profissional / Serviço Auxiliar de Diagnóstico e Terapia (SP/SADT)
Utilizada para exames, terapias, pequenas cirurgias ambulatoriais e atendimentos de pronto-socorro sem internação.
* **Bloco Solicitação (Campos 13 a 28):**
  * Dados do **Profissional Solicitante** (Nome, Conselho, Número, UF, CBO).
  * **Caráter do Atendimento:** `1` (Eletivo) ou `2` (Urgência/Emergência).
  * **Data da Solicitação** e **Indicação Clínica**.
* **Bloco Executante (Campos 29 a 31):**
  * Dados da clínica executante (CNPJ/Código na Operadora, Nome, CNES).
* **Bloco Dados do Atendimento (Campos 32 a 35):**
  * **Tipo de Atendimento:** Ex.: `01` (Remoção), `02` (Pequena Cirurgia), `03` (Terapias), `04` (Consulta), `05` (Exame), `06` (Atendimento Domiciliar), `07` (Internação), `08` (Quimioterapia), `09` (Radioterapia), `10` (TRS - Terapia Renal Substitutiva), `11` (Pronto Socorro), `23` (Exame Clínico).
  * **Indicação de Acidente** e **Motivo de Encerramento do Atendimento** (ex.: `11` Alta curado, `12` Alta melhorado, `41` Permanência por características próprias da doença, etc.).
* **Bloco Procedimentos e Exames Realizados (Campos 36 a 47):**
  * Data, Hora Inicial/Final (quando aplicável), Tabela (`22` TUSS), Código TUSS de 8 dígitos, Descrição, Quantidade Executada, **Via de Acesso** (`1` Única, `2` Mesma via, `3` Diferentes vias — impacta percentuais de cobrança em múltiplos procedimentos), **Técnica Utilizada** (`1` Convencional, `2` Videolaparoscopia, `3` Robótica), **Fator de Redução/Acréscimo** (ex.: `1.00` normal, `0.70` para segunda via, `1.30` acréscimo de urgência/horário especial se previsto em contrato), Valor Unitário e Valor Total.
* **Bloco Identificação da Equipe (Campos 48 a 55):**
  * Obrigatório quando há participação de cirurgião principal, auxiliares, anestesista ou instrumentador. Define o **Grau de Participação** (`00` Cirurgião, `01` Primeiro Auxiliar, `06` Anestesista, etc.).

#### C. Outras Guias Relevantes na Rotina Clínica
* **Guia de Outras Despesas:** Utilizada vinculada a uma guia principal (SP/SADT ou Internação) para cobrar **materiais (Tabela 19)**, **medicamentos (Tabela 20)**, **taxas/aluguéis de equipamentos (Tabela 18)** e **gases medicinais** utilizados no atendimento. Exige código TUSS específico, unidade de medida (ex.: ampola, frasco, mL, unidade) e fator de conversão correto.
* **Guia de Honorário Individual:** Utilizada para cobrança de honorários médicos de profissionais que não faturam junto com a conta hospitalar/clínica principal.

---

## 4. Auditoria Pré-Faturamento (Checklist Anti-Glosa)

Antes de fechar o lote eletrônico, o setor de faturamento deve executar a auditoria preventiva:

- [ ] **Cronologia válida:** `Data Solicitação <= Data Autorização <= Data Execução <= Data Envio Lote`.
- [ ] **Numeração:** Número da Guia no Prestador único (sem duplicidade no mesmo lote ou lotes anteriores) e Número da Guia na Operadora/Senha idênticos ao portal.
- [ ] **Códigos TUSS vigentes:** Conferir se o código TUSS não foi excluído ou substituído na versão vigente da Tabela TUSS da ANS.
- [ ] **Compatibilidade de regras:** Procedimento compatível com o sexo e idade do paciente, especialidade (CBO) do médico executante e tipo de atendimento selecionado.
- [ ] **Valores e contratos:** Valores unitários, filmes radiológicos (m²), portes anestésicos e taxas exatamente iguais à tabela negociada em contrato.
- [ ] **Documentação física:** Todas as guias físicas impressas possuem assinaturas do beneficiário e do profissional, carimbo e pedido médico anexado (quando exigido pela operadora).

---

## 5. Geração de Lote XML, Hash MD5 e Envio

O faturamento eletrônico no Padrão TISS é realizado por meio do arquivo **XML de Lote de Guias**.

### Estrutura Básica do Arquivo XML TISS
Todo arquivo XML segue o schema `.xsd` oficial publicado pela ANS (ex.: `tissV4_01_00.xsd` ou versão vigente) e possui três blocos principais:

```xml
<?xml version="1.0" encoding="ISO-8859-1"?>
<ans:mensagemTISS xmlns:ans="http://www.ans.gov.br/padroes/tiss/schemas">
  <ans:cabecalho>
    <ans:identificacaoTransacao>
      <ans:tipoTransacao>ENVIO_LOTE_GUIAS</ans:tipoTransacao>
      <ans:sequencialTransacao>1025</ans:sequencialTransacao>
      <ans:dataRegistroTransacao>2026-12-12</ans:dataRegistroTransacao>
      <ans:horaRegistroTransacao>10:30:00</ans:horaRegistroTransacao>
    </ans:identificacaoTransacao>
    <ans:origem>
      <ans:identificacaoPrestador>
        <ans:codigoPrestadorNaOperadora>123456</ans:codigoPrestadorNaOperadora>
      </ans:identificacaoPrestador>
    </ans:origem>
    <ans:destino>
      <ans:registroANS>333333</ans:registroANS>
    </ans:destino>
    <ans:Padrao>4.01.00</ans:Padrao>
  </ans:cabecalho>

  <ans:prestadorParaOperadora>
    <ans:loteGuias>
      <ans:numeroLote>20261201</ans:numeroLote>
      <ans:guiasTISS>
        <!-- Inserção das tags <ans:guiaConsulta> ou <ans:guiaSP-SADT> -->
      </ans:guiasTISS>
    </ans:loteGuias>
  </ans:prestadorParaOperadora>

  <ans:epilogo>
    <ans:hash>d41d8cd98f00b204e9800998ecf8427e</ans:hash>
  </ans:epilogo>
</ans:mensagemTISS>
```

### Regras Técnicas Críticas do XML
1. **Codificação (Encoding):** O padrão ANS exige `ISO-8859-1` (Latin-1). Caracteres especiais não suportados ou acentos mal codificados invalidam o schema.
2. **Cálculo do Hash MD5 (`<ans:hash>`):**
   * O hash MD5 é calculado concatenando **exclusivamente os valores textuais (conteúdo das tags)** de todo o documento XML, na ordem em que aparecem, **excluindo** as próprias tags XML, espaços em branco de indentação e o conteúdo da tag `<ans:epilogo>`.
   * Se qualquer caractere ou centavo for alterado manualmente no XML após a geração, o hash ficará inválido e a operadora rejeitará o arquivo inteiro na recepção eletrônica.
3. **Validação XSD:** Validar o arquivo contra os schemas `.xsd` da ANS antes do envio evita rejeições estruturais imediatas.
4. **Envio e Protocolo:**
   * Enviar o XML via Webservice ou Portal da Operadora respeitando a **janela de faturamento** contratual (ex.: envio até o dia 05 ou dia 15 de cada mês).
   * Salvar obrigatoriamente o **XML de Protocolo de Recebimento** (com número de protocolo, data/hora e status de validação estrutural) e encaminhar as guias físicas correspondentes ao malote da operadora, se exigido.

---

## 6. Retorno da Operadora, Glosas e Recursos

Após o processamento da conta médica pela operadora, a clínica recebe dois arquivos/demonstrativos eletrônicos:
1. **Demonstrativo de Pagamento:** Informa o valor bruto apresentado, valor glosado, retenções tributárias (IRRF, ISS, PIS/COFINS/CSLL) e valor líquido creditado.
2. **Demonstrativo de Análise de Conta Médica:** Detalha linha a linha cada guia e procedimento, apontando o **Código de Glosa da Tabela 38 da ANS**.

### Classificação das Glosas
* **Glosa Administrativa:** Erros cadastrais, falta de assinatura, senha vencida, número de guia incorreto, envio fora do prazo, divergência de tabela de preços.
* **Glosa Técnica (Auditoria Médica/Enfermagem):** Divergência de conduta clínica, cobrança de material/medicamento considerado incluso na taxa/procedimento, falta de justificativa clínica ou laudo comprobatório.
* **Glosa Linear:** Corte aplicado de forma generalizada pela operadora sem justificativa específica por item (passível de contestação formal imediata).

### Principais Códigos de Glosa (Tabela 38 ANS) e Ação Corretiva

| Código | Descrição da Glosa (Tabela 38) | Causa Comum | Como Resolver / Prevenir |
| :--- | :--- | :--- | :--- |
| **1001** | Número da carteira inválido | Digitação errada ou falta de zeros à esquerda | Conferir carteirinha no portal via leitura/cópia |
| **1005** | Atendimento anterior à inclusão do beneficiário | Paciente sem cobertura ativa na data | Validar elegibilidade antes do atendimento |
| **1201** | Atendimento fora da vigência do contrato | Plano suspenso ou cancelado | Checar status ativo no check-in |
| **1304** | Senha de autorização inválida ou inexistente | Senha vencida ou não informada na guia | Validar validade da senha antes da execução |
| **1401** | Procedimento não coberto pelo plano | Segmentação não cobre o exame (ex.: ambulatorial vs. hospitalar) | Verificar cobertura na autorização prévia |
| **1705** | Valor cobrado superior ao contratado | Tabela desatualizada no sistema da clínica | Atualizar tabelas de preços conforme aditivos contratuais |
| **1801** | Procedimento/exame já cobrado anteriormente | Duplicidade de envio de guia ou item | Controlar numeração única de guias por lote |
| **2004** | Ausência de assinatura do beneficiário | Guia enviada sem assinatura do paciente | Conferência física obrigatória antes de fechar o lote |
| **3001** | Procedimento incompatível com o diagnóstico/idade/sexo | Erro no código TUSS ou cadastro do paciente | Revisar código TUSS e cadastro antes do faturamento |

### Fluxo de Recurso de Glosa
1. **Prazo Legal:** Conforme a Lei nº 13.003/2014 e normativas da ANS, o prestador tem no mínimo **30 dias** (ou prazo maior previsto em contrato) após o recebimento do demonstrativo para protocolar o recurso, e a operadora tem igual prazo para responder.
2. **Montagem do Recurso (Guia de Recurso de Glosa / XML):**
   * Identificar o número do protocolo de faturamento original, número da guia, código TUSS glosado e o código da glosa (Tabela 38).
   * Redigir justificativa objetiva e fundamentada (contratual para glosas administrativas; técnica/literatura médica/prontuário para glosas técnicas).
   * Anexar provas documentais (cópia da guia assinada, print da autorização/senha, aditivo contratual, laudo do exame, evolução clínica ou nota fiscal de OPME).
3. **Acompanhamento:** Monitorar o retorno do recurso. Se deferido, o pagamento entra no próximo ciclo de faturamento como crédito complementar.

---

## 7. Indicadores-Chave de Desempenho (KPIs) do Faturamento TISS

Para manter a saúde financeira da clínica, acompanhe mensalmente:
* **Índice de Glosa Inicial:** `(Valor Total Glosado / Valor Total Faturado) x 100` *(Meta saudável: abaixo de 3% a 5%)*.
* **Taxa de Recuperação de Glosas:** `(Valor Recuperado via Recurso / Valor Total Recursado) x 100` *(Meta saudável: acima de 70%)*.
* **Prazo Médio de Recebimento (PMR):** Tempo médio em dias entre a execução do atendimento e o crédito em conta pela operadora *(Meta: 30 a 45 dias)*.
* **Taxa de Devolução/Rejeição de Lote XML:** Percentual de lotes rejeitados na validação estrutural (XSD/Hash) antes mesmo de entrarem em análise *(Meta: 0%)*.

---
*This is for informational purposes only. For medical advice or diagnosis, consult a professional. AI responses may include mistakes.*

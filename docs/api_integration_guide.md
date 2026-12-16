# Agenda Hub - Guia de Integração da API e Especificação do Backend Worker

Este documento descreve detalhadamente a arquitetura de execução de jobs do **Agenda Hub**, a especificação técnica dos endpoints do **`backend_worker`**, os parâmetros detalhados de cada operação (OP) por convênio e as regras de retorno de dados via webhooks.

---

## 1. Princípios de Design e Desacoplamento

O **`backend_worker`** e seus scrapers funcionam de forma **totalmente independente e isolada** do schema público do Hub Principal. Ele não faz queries ou escritas nas tabelas públicas (`BaseGuia`, `FaturamentoLote`, `LoteConvenio`, `Agendamento`, etc.).

### Regras de Ouro:
1. **Payload Exaustivo:** O requisitante (Hub Backend ou cliente integrador) deve enviar todos os dados necessários para o processamento de cada Job no JSON de parâmetros (`params`). O worker **não busca ou enriquece dados** a partir do banco de dados do Hub.
2. **Retorno via Webhook:** Ao finalizar um job (sucesso ou falha), o worker envia os resultados estruturados no payload do webhook. Cada backend cliente (incluindo o Hub Backend principal) faz o parse do JSON de resultados e persiste as informações em seu respectivo banco de dados (schema `public`).
3. **Isolamento de Estado:** O worker não executa inteligência de fluxo entre OPs. O encadeamento de jobs é gerenciado integralmente pelo Hub Backend ao receber as notificações de webhook de sucesso.
4. **`carteirinha_id` e `id_convenio` são apenas metadados de rastreamento:** O campo `carteirinha_id` (int) no payload do job serve apenas para que o Hub Backend saiba a qual carteirinha pertence o resultado retornado no webhook. O Worker **jamais usa esse ID para consultar** nenhuma tabela. O número real da carteirinha (o código do cartão) deve sempre ser enviado **dentro do campo `params`** (como `carteirinha`, `Carteira`, ou equivalente conforme a rotina).

---

## 2. Endpoints do `backend_worker`

O `backend_worker` disponibiliza os seguintes endpoints REST para criação e monitoramento de tarefas.

### 2.1 Criar um Job Único
*   **URL:** `POST /api/v1/jobs`
*   **Headers:** `Content-Type: application/json`, `Authorization: Bearer <token>`
*   **Payload do Request:**

    > **`params` é obrigatório** e deve conter todos os dados operacionais que o Worker precisa.
    > `carteirinha_id` e `id_convenio` são **opcionais** e servem apenas para rastreamento pelo Hub Backend.

    ```json
    {
      "carteirinha_id": 12,
      "id_convenio": 2,
      "rotina": "op2_captura",
      "priority": 0,
      "max_attempts": 3,
      "params": {
        "carteirinha": "002538192038102",
        "login": "usuario_portal",
        "senha_criptografada": "senha_plana_ou_criptografada",
        "cod_prestador": "98271",
        "numero_guia": "83748291"
      }
    }
    ```
*   **Resposta (HTTP 201 Created):**
    ```json
    {
      "id": 1548,
      "user_id": 5,
      "carteirinha_id": 12,
      "id_convenio": 2,
      "rotina": "op2_captura",
      "params": {
        "login": "usuario_portal",
        "senha_criptografada": "senha_plana_ou_criptografada",
        "cod_prestador": "98271",
        "Carteira": "002538192038102",
        "numero_guia": "83748291"
      },
      "result_data": null,
      "result_consumed": false,
      "status": "pending",
      "attempts": 0,
      "max_attempts": 3,
      "priority": 0,
      "depending_id": null,
      "locked_by": null,
      "error_message": null,
      "created_at": "2026-07-13T20:45:00Z",
      "updated_at": "2026-07-13T20:45:00Z"
    }
    ```

### 2.2 Criar Jobs em Lote (Batch)
*   **URL:** `POST /api/v1/jobs/batch`
*   **Headers:** `Content-Type: application/json`, `Authorization: Bearer <token>`
*   **Payload do Request:**
    ```json
    {
      "jobs": [
        {
          "carteirinha_id": 12,
          "id_convenio": 2,
          "rotina": "op2_captura",
          "params": {
            "login": "usuario_portal",
            "senha_criptografada": "senha_plana_ou_criptografada",
            "cod_prestador": "98271",
            "Carteira": "002538192038102",
            "numero_guia": "83748291"
          }
        },
        {
          "carteirinha_id": 13,
          "id_convenio": 2,
          "rotina": "op2_captura",
          "params": {
            "login": "usuario_portal",
            "senha_criptografada": "senha_plana_ou_criptografada",
            "cod_prestador": "98271",
            "Carteira": "002538192038103",
            "numero_guia": "83748292"
          }
        }
      ]
    }
    ```
*   **Resposta (HTTP 201 Created):**
    Retorna uma lista contendo os objetos de resposta dos jobs criados.

---

## 3. Especificação de Parâmetros e Resultados por Convênio

Todas as rotinas exigem que as credenciais do portal sejam enviadas diretamente no campo `params`.

---

### 🟢 Unimed Anápolis (`id_convenio = 2`) & Unimed Goiânia (`id_convenio = 3`)

As rotinas das duas Unimeds operam de forma isolada e possuem algumas variações em seus formatos de retorno.

#### Rotina: `op1_consulta`
Verifica a elegibilidade e busca as guias de faturamento geradas para a carteira informada.
*   **Campos Obrigatórios em `params`:**
    *   `login` (string): Nome do usuário no portal.
    *   `senha_criptografada` (string): Senha do usuário.
    *   `cod_prestador` (string): Código do prestador cadastrado no convênio.
    *   `Carteira` (string): Número do cartão de identificação do beneficiário.
*   **Campos Opcionais em `params` (injetados automaticamente pelo Hub):**
    *   `prazo_pei_dias` (integer): Prazo PEI do convênio (`convenios.prazo_pei_dias`, 30–365, default 180). O worker de Goiânia usa este valor como **cutoff de paginação** — guias autorizadas anteriores a `hoje - prazo` interrompem a varredura (default do worker quando ausente: 270).
    *   `guias_multiprestador` (boolean): Flag `convenios.guias_multiprestador` (ver comportamento na `op2_captura`).
    *   `procedimentos_habilitados` (array de strings): Códigos ativos em `procedimentos` para o convênio 3 — usados para marcar guias com procedimento habilitado no `valida_prestador`.
*   **Payload Exemplo (`params`):**
    ```json
    {
      "login": "medico_anapolis",
      "senha_criptografada": "senha123",
      "cod_prestador": "84729",
      "Carteira": "097010293049100",
      "prazo_pei_dias": 180,
      "guias_multiprestador": true
    }
    ```
*   **Retorno do Webhook (`result_data`):**
    *   **Unimed Anápolis (id_convenio=2) - Retorna lista de dicionários contendo o campo `carteirinha` e aceita múltiplos status:**
        ```json
        [
          {
            "carteirinha": "097010293049100",
            "numero_guia": "83748291",
            "data_autorizacao": "15/07/2026",
            "senha": "123456",
            "validade_senha": "15/08/2026",
            "codigo_terapia": "50000142",
            "qtde_solicitada": "20",
            "qtde_autorizada": "20",
            "status_guia": "Autorizado"
          }
        ]
        ```
    *   **Unimed Goiânia (id_convenio=3) - Retorna lista de dicionários sem o campo `carteirinha` e apenas com status "Autorizado":**
        ```json
        [
          {
            "numero_guia": "83748291",
            "data_autorizacao": "15/07/2026",
            "senha": "123456",
            "validade_senha": "15/08/2026",
            "codigo_terapia": "50000142",
            "qtde_solicitada": "20",
            "qtde_autorizada": "20",
            "status_guia": "Autorizado"
          }
        ]
        ```


#### Rotina: `op2_captura`
Efetua a captura biométrica/confirmação inicial no portal e registra o horário no qual o portal registrou a guia.
*   **Campos Obrigatórios em `params`:**
    *   `login` (string)
    *   `senha_criptografada` (string)
    *   `cod_prestador` (string)
    *   `Carteira` (string)
    *   `numero_guia` (string): Número da guia SADT a capturar.
*   **Campos Opcionais em `params` (injetados automaticamente pelo Hub):**
    *   `guias_multiprestador` (boolean): Flag do convênio. Quando `true` e a guia **não for localizada** no grid do portal, o worker **não** lança erro — retorna status `"Capturada por outro prestador"` (no portal Unimed a guia capturada por outro `cod_prestador` simplesmente não é exibida para os demais; o `getErrosSapia` não detecta captura).
*   **Payload Exemplo (`params`):**
    ```json
    {
      "login": "medico_anapolis",
      "senha_criptografada": "senha123",
      "cod_prestador": "84729",
      "Carteira": "097010293049100",
      "numero_guia": "83748291",
      "guias_multiprestador": true
    }
    ```
*   **Retorno do Webhook (`result_data`):**
    ```json
    {
      "numero_guia": "83748291",
      "timestamp_captura": "2026-07-13T14:32:00.000Z"
    }
    ```
*   **Retorno alternativo — guia não localizada em convênio multiprestador (2026-08-15):**
    *Em vez de `PermanentError`, o item retorna com status próprio. O Hub NÃO grava a guia como capturada e cria automaticamente um job de consulta (`consulta_guias`, `depending_id` deste job) para re-sincronizar a carteirinha.*
    ```json
    [
      {
        "numero_guia": "83748291",
        "status": "Capturada por outro prestador",
        "detalhe": "Guia não localizada/exibida no portal (multiprestador): possivelmente capturada por outro cod_prestador ou inexistente.",
        "multiprestador": true
      }
    ]
    ```

#### Rotina: `op3_execucao`
Executa e fatura a guia SADT com data, hora, profissional e código de procedimento indicados.
*   **Campos Obrigatórios em `params`:**
    *   `login` (string)
    *   `senha_criptografada` (string)
    *   `cod_prestador` (string)
    *   `numero_guia` (string)
    *   `agendamento_id` (integer): ID do agendamento correspondente na base pública do Hub.
    *   `nome_profissional` (string): Nome do profissional executante.
    *   `conselho` (string): Nome do conselho regional (Ex: `"CRP"`, `"CREFITO"`, `"CRM"`).
    *   `data_hora` (string): Data e hora da execução (Formato `"dd/mm/aaaa hh:mm"`).
    *   `cod_procedimento_fat` (string): Código de faturamento do procedimento.
*   **Campos Opcionais em `params`:**
    *   `timestamp_captura` (string): Timestamp retornado pela `op2_captura`. Caso seja enviado, o worker de Goiânia validará preventivamente a regra de expiração de 59 minutos antes de subir o Selenium.
*   **Payload Exemplo (`params`):**
    ```json
    {
      "login": "medico_anapolis",
      "senha_criptografada": "senha123",
      "cod_prestador": "84729",
      "numero_guia": "83748291",
      "agendamento_id": 1054,
      "nome_profissional": "MARIA SOUZA",
      "conselho": "CRP",
      "data_hora": "13/07/2026 14:00",
      "cod_procedimento_fat": "50000142",
      "timestamp_captura": "2026-07-13T14:32:00.000Z"
    }
    ```
*   **Retorno do Webhook (`result_data`):**
    ```json
    [
      {
        "numero_guia": "83748291",
        "agendamento_id": 1054,
        "executado": true,
        "data_hora": "13/07/2026 14:00",
        "profissional": "MARIA SOUZA"
      }
    ]
    ```

---

### 🟢 IPASGO (`id_convenio = 6`)

#### Rotina: `op1_autorizar_facplan`
Preenche o formulário do portal FacPlan para solicitar autorização de novos procedimentos.
*   **Campos Obrigatórios em `params`:**
    *   `login`, `senha_criptografada`, `cod_prestador` (strings)
    *   `carteira` (string): Número da carteira do beneficiário.
    *   `paciente_CID` (string): Classificação Internacional de Doenças (Ex: `"F84"`).
    *   `dataSolicitacao` (string): Data da solicitação (Formato `"dd/mm/aaaa"`).
    *   `codigoProcedimento_aut` (string): Código de procedimento a ser autorizado.
    *   `qtde` (integer): Quantidade de sessões solicitadas.
    *   `profissional_codigo_ipasgo` (string): Código do profissional solicitante/executante no IPASGO.
    *   `profissional_CBO` (string): Código da Classificação Brasileira de Ocupações.
    *   `anexo_RM` (string): URL ou caminho do anexo da Requisição Médica.
*   **Campos Opcionais em `params`:**
    *   `anexo_RC` (string): URL ou caminho do anexo de Relatório Clínico.
    *   `anexo_AI` (string): URL ou caminho do anexo de Avaliação Inicial.
    *   `texto_Justificativa` (string): Justificativa textual a preencher no campo do portal.
*   **Payload Exemplo (`params`):**
    ```json
    {
      "login": "clinica_ipasgo",
      "senha_criptografada": "senha123",
      "cod_prestador": "98271",
      "carteira": "098172635410928",
      "paciente_CID": "F84",
      "dataSolicitacao": "13/07/2026",
      "codigoProcedimento_aut": "50000142",
      "qtde": 10,
      "profissional_codigo_ipasgo": "12345",
      "profissional_CBO": "251510",
      "anexo_RM": "http://api.agendahub.com/uploads/rm_102.pdf",
      "texto_Justificativa": "Necessidade de terapia continuada."
    }
    ```
*   **Retorno do Webhook (`result_data`):**
    ```json
    {
      "numero_guia": "83746281",
      "senha": "SENHA_AUTORIZADA_123",
      "status": "Autorizado"
    }
    ```

#### Rotina: `op3_import_guias`
Consulta e extrai dados de guias no portal FacPlan via navegação visual e raspagem do Selenium.
*   **Campos Obrigatórios em `params`:**
    *   `login`, `senha_criptografada`, `cod_prestador` (strings)
*   **Campos Opcionais em `params`:**
    *   `guia` (string): Permite focar a pesquisa em uma única guia.
    *   `carteira` (string): Permite pesquisar apenas guias de um beneficiário.
    *   `data_ini` (string): Data inicial (Formato `"aaaa-mm-dd"` ou `"dd/mm/aaaa"`).
    *   `data_fim` (string): Data final (Formato `"aaaa-mm-dd"` ou `"dd/mm/aaaa"`).
    *   `situacao` (string): Filtra pelo status da guia (Ex: `"Autorizado"`).
*   **Payload Exemplo (`params`):**
    ```json
    {
      "login": "clinica_ipasgo",
      "senha_criptografada": "senha123",
      "cod_prestador": "98271",
      "data_ini": "2026-07-01",
      "data_fim": "2026-07-13"
    }
    ```
*   **Retorno do Webhook (`result_data`):**
    ```json
    [
      {
        "paciente": "JOAO SILVA",
        "guia": "83746281",
        "codigo_beneficiario": "098172635410928",
        "senha": "123456",
        "status_guia": "Autorizado",
        "data_solicitacao": "2026-07-01",
        "data_autorizacao": "2026-07-02",
        "codigo_terapia": "50000142",
        "qtde_solicitada": 20,
        "sessoes_autorizadas": 20,
        "validade": "2026-08-16T00:00:00",
        "saldo": 0,
        "data_atualizacao": "2026-07-13T20:00:00.000Z"
      }
    ]
    ```

#### Rotina: `op11_import_guias_api`
Consulta e extrai dados de guias no portal FacPlan utilizando chamadas diretas HTTP rápidas (API) via cookies sequestrados do Selenium.
*   **Campos Obrigatórios em `params`:**
    *   `login`, `senha_criptografada`, `cod_prestador` (strings)
*   **Campos Opcionais em `params`:**
    *   `guia` (string), `carteira` (string), `codigoBeneficiario` (string)
    *   `data_ini` (string), `data_fim` (string)
    *   `situacao` (string)
*   **Payload Exemplo (`params`):**
    ```json
    {
      "login": "clinica_ipasgo",
      "senha_criptografada": "senha123",
      "cod_prestador": "98271",
      "data_ini": "01/07/2026",
      "data_fim": "13/07/2026"
    }
    ```
*   **Retorno do Webhook (`result_data`):**
    ```json
    [
      {
        "codigo_beneficiario": "098172635410928",
        "nome_beneficiario": "JOAO SILVA",
        "codigo_prestador": "98271",
        "nome_prestador": "CLINICA ABC",
        "numero_guia": "83746281",
        "guia_prestador": "GP982710",
        "status_guia": "Autorizado",
        "codigo_terapia": "50000142",
        "data_solicitacao": "2026-07-01",
        "data_autorizacao": "2026-07-02",
        "senha": "123456",
        "validade": "2026-08-30",
        "nome_terapia": "FONOAUDIOLOGIA",
        "qtde_solicitada": 20,
        "sessoes_autorizadas": 20,
        "necessita_senha": false,
        "has_senha": true,
        "email_beneficiario": "joao@email.com"
      }
    ]
    ```


#### Rotina: `op4_confirma_guia`
Liquida/confirma as sessões executadas de uma determinada guia no portal FacPlan.
*   **Campos Obrigatórios em `params`:**
    *   `login`, `senha_criptografada`, `cod_prestador` (strings)
    *   `numero_guia` (string)
    *   `sessoes_realizadas` (integer): Quantidade de sessões a liquidar.
*   **Payload Exemplo (`params`):**
    ```json
    {
      "login": "clinica_ipasgo",
      "senha_criptografada": "senha123",
      "cod_prestador": "98271",
      "numero_guia": "83746281",
      "sessoes_realizadas": 5
    }
    ```
*   **Retorno do Webhook (`result_data`):**
    ```json
    {
      "numero_guia": "83746281",
      "sessoes_confirmadas": 5,
      "status": "Confirmado"
    }
    ```

#### Rotina: `op5_impress_guia`
Gera a impressão da guia no portal IPASGO simulando cliques de interface (Selenium).
*   **Campos Obrigatórios em `params`:**
    *   `login`, `senha_criptografada`, `cod_prestador` (strings)
    *   `numero_guia` (string)
*   **Campos Opcionais em `params`:**
    *   `numero_copias` (integer): Padrão `1`.
*   **Payload Exemplo (`params`):**
    ```json
    {
      "login": "clinica_ipasgo",
      "senha_criptografada": "senha123",
      "cod_prestador": "98271",
      "numero_guia": "83746281",
      "numero_copias": 1
    }
    ```
*   **Retorno do Webhook (`result_data`):**
    ```json
    [
      {
        "numero_guia": "83746281",
        "copias_impressas": 1,
        "sucesso": true
      }
    ]
    ```

#### Rotina: `op12_impressao_api`
Gera a impressão do relatório de Guia SP/SADT acessando diretamente a URL interna da API de impressão do FacPlan (via Selenium bootstrap).
*   **Campos Obrigatórios em `params`:**
    *   `login`, `senha_criptografada` (strings)
    *   `guia` (string): Número da guia operadora.
    *   `GuiaPrestador` (string): Número da guia prestadora.
*   **Campos Opcionais em `params`:**
    *   `numero_copias` (integer): Padrão `1`.
*   **Payload Exemplo (`params`):**
    ```json
    {
      "login": "clinica_ipasgo",
      "senha_criptografada": "senha123",
      "guia": "83746281",
      "GuiaPrestador": "GP982710",
      "numero_copias": 2
    }
    ```
*   **Retorno do Webhook (`result_data`):**
    ```json
    [
      {
        "numero_guia": "83746281",
        "copias_impressas": 2,
        "sucesso": true
      }
    ]
    ```

#### Rotina: `op6_check_baixados`
Varre as páginas do lote no FacPlan para auditar os detalhes de faturamento/conferência de contas.
*   **Campos Obrigatórios em `params`:**
    *   `login`, `senha_criptografada`, `cod_prestador` (strings)
    *   `loteId` (string): Número do lote fornecido pelo IPASGO.
*   **Campos Opcionais em `params`:**
    *   `id_lote_interno` (integer): ID correspondente na base do Hub.
*   **Payload Exemplo (`params`):**
    ```json
    {
      "login": "clinica_ipasgo",
      "senha_criptografada": "senha123",
      "cod_prestador": "98271",
      "loteId": "2026071301",
      "id_lote_interno": 45
    }
    ```
*   **Retorno do Webhook (`result_data`):**
    ```json
    [
      {
        "detalheId": 827361,
        "CodigoBeneficiario": "098172635410928",
        "dataRealizacao": "2026-07-10T00:00:00Z",
        "Guia": "83746281",
        "StatusConferencia": 67,
        "ValorProcedimento": 140.50,
        "cod_procedimento_fat": "50000142"
      }
    ]
    ```

#### Rotina: `op7_fat_facplan`
Envia modificações e atualiza o status de faturamento (conferência) de um array de itens.
*   **Campos Obrigatórios em `params`:**
    *   `login`, `senha_criptografada`, `cod_prestador` (strings)
    *   `itens` (array): Lista contendo os objetos de itens a faturar. Cada item exige:
        *   `detalheId` (integer): ID do detalhe do faturamento no portal.
        *   `status` (integer): O código numérico do status do faturamento (Ex: `67` para "Conferido").
        *   `dataRealizacao` (string): Formato `"dd/mm/aaaa"`.
*   **Payload Exemplo (`params`):**
    ```json
    {
      "login": "clinica_ipasgo",
      "senha_criptografada": "senha123",
      "cod_prestador": "98271",
      "itens": [
        {
          "detalheId": 827361,
          "status": 67,
          "dataRealizacao": "10/07/2026"
        }
      ]
    }
    ```
*   **Retorno do Webhook (`result_data`):**
    ```json
    {
      "itens_sucesso": [827361],
      "itens_erro": [
        {
          "detalheId": 827362,
          "status": 67,
          "erro": "Data de realização inválida para o procedimento"
        }
      ],
      "sucesso_count": 1,
      "erro_count": 1
    }
    ```

#### Rotina: `op13_criar_lote`
Solicita a geração assíncrona de um novo lote de faturamento no portal FacPlan.
*   **Campos Obrigatórios em `params`:**
    *   `login`, `senha_criptografada`, `cod_prestador` (strings)
    *   `data_fim` (string): Data limite de competência do lote (Formato `"dd/mm/aaaa"`).
*   **Campos Opcionais em `params`:**
    *   `id_lote_interno` (integer)
*   **Payload Exemplo (`params`):**
    ```json
    {
      "login": "clinica_ipasgo",
      "senha_criptografada": "senha123",
      "cod_prestador": "98271",
      "data_fim": "13/07/2026",
      "id_lote_interno": 45
    }
    ```
*   **Retorno do Webhook (`result_data`):**
    ```json
    {
      "status": "success",
      "message": "GerarLote request sent successfully.",
      "id_lote_interno": 45,
      "cod_prestador": "98271",
      "data_fim": "13/07/2026"
    }
    ```

#### Rotina: `op13_poll`
Monitora periodicamente a criação do lote gerado e captura seu ID definitivo no portal.
*   **Campos Obrigatórios em `params`:**
    *   `login`, `senha_criptografada`, `cod_prestador` (strings)
    *   `data_fim` (string): Mesma data utilizada em `op13_criar_lote`.
    *   `id_lote_interno` (integer)
*   **Campos Opcionais em `params`:**
    *   `poll_attempt` (integer): Índice da tentativa de verificação.
*   **Payload Exemplo (`params`):**
    ```json
    {
      "login": "clinica_ipasgo",
      "senha_criptografada": "senha123",
      "cod_prestador": "98271",
      "data_fim": "13/07/2026",
      "id_lote_interno": 45,
      "poll_attempt": 2
    }
    ```
*   **Retorno do Webhook (`result_data`):**
    *   Se estiver concluído no portal:
        ```json
        {
          "status": "ready",
          "lote_id_api": 2026071301,
          "id_lote_interno": 45,
          "cod_prestador": "98271"
        }
        ```
    *   Se ainda estiver processando no portal:
        ```json
        {
          "status": "processing",
          "id_lote_interno": 45,
          "poll_attempt": 2
        }
        ```

#### Rotina: `op14_cancelar_lote`
Cancela um lote ativo ou pendente no portal IPASGO.
*   **Campos Obrigatórios em `params`:**
    *   `login`, `senha_criptografada`, `cod_prestador` (strings)
    *   `numero_lote` (string): Número do lote atribuído pelo portal.
*   **Campos Opcionais em `params`:**
    *   `id_lote_interno` (integer)
*   **Payload Exemplo (`params`):**
    ```json
    {
      "login": "clinica_ipasgo",
      "senha_criptografada": "senha123",
      "cod_prestador": "98271",
      "numero_lote": "2026071301",
      "id_lote_interno": 45
    }
    ```
*   **Retorno do Webhook (`result_data`):**
    ```json
    {
      "status": "success",
      "message": "Lote cancelado com sucesso no portal.",
      "numero_lote": "2026071301",
      "id_lote_interno": 45
    }
    ```

---

### 🟢 Evoluir (`id_convenio = 100`)

#### Rotina: `op1_importPacientes`
Acessa o portal Evoluir e extrai a listagem total de pacientes cadastrados.
*   **Campos Obrigatórios em `params`:**
    *   `login`, `senha_criptografada` (strings)
*   **Payload Exemplo (`params`):**
    ```json
    {
      "login": "terapeuta_evoluir",
      "senha_criptografada": "senha123"
    }
    ```
*   **Retorno do Webhook (`result_data`):**
    ```json
    [
      {
        "id_paciente": "4820",
        "paciente": "MARCOS DE SOUZA"
      },
      {
        "id_paciente": "4821",
        "paciente": "ALICE DE FREITAS"
      }
    ]
    ```

#### Rotina: `op3_ListarPTS`
Consulta e extrai os relatórios de Projeto Terapêutico Singular (PTS) de um paciente.
*   **Campos Obrigatórios em `params`:**
    *   `login`, `senha_criptografada` (strings)
    *   **Identificador de Paciente:** Deve conter ao menos uma das seguintes chaves (o script extrairá de forma flexível de qualquer uma que for fornecida):
        *   `paciente` (string)
        *   `paciente_nome` (string)
        *   `nome_paciente` (string)
*   **Payload Exemplo (`params`):**
    ```json
    {
      "login": "terapeuta_evoluir",
      "senha_criptografada": "senha123",
      "nome_paciente": "MARCOS DE SOUZA"
    }
    ```
*   **Retorno do Webhook (`result_data`):**
    ```json
    [
      {
        "data_pts": "2026-06-15",
        "tipo_terapia": "Terapia Ocupacional",
        "sessoes_semanais": 2,
        "profissional": "ANA PAULA",
        "status_pts": "Ativo"
      }
    ]
    ```

---

### 🟢 CAESAN (`id_convenio = 16`, integrador `id_integrador = 102`)

Portal `https://www.caesan.com.br` · Webservice `https://ws2.bios.inf.br/wsbios/service/V1` · Fluxo por OP: `Local_worker/docs/fluxos/102-caesan/`

#### Rotina: `solicitar_autorizacao` (canônica do form — hub direciona ao integrador 102 → `op1_autorizacao`)

Campos obrigatórios em `params`:
- `carteira` (ou `Carteira` — injetada do `carteirinhas`), `codigo` (procedimento), `nome_profissional` (ou `id_profissional`, enriquecido pelo hub), `tabela` (`'22'` Convencionais | `'00'` Especiais; derivável de `tecnica`), `quantidade`
- Credenciais injetadas pelo hub: `login`, `senha_criptografada`, `cod_prestador`, `webhook_url`

Opcionais: `data_solicitacao`, `data_atendimento` (dd/mm/aaaa ou ISO), `justificativa`, `caminho_doc` (URL/diretório/arquivo do RC), `secretaria` (default `JANAINA`), `cid`.

Payload exemplo:
```json
POST /api/jobs/
{ "type": "single", "rotina": "solicitar_autorizacao", "id_convenio": 16,
  "carteirinha_ids": [123],
  "params": "{\"carteira\":\"17134403\",\"codigo\":\"50000470\",\"nome_profissional\":\"LARA BIANKA FARIA LIMA\",\"tabela\":\"22\",\"quantidade\":4,\"data_atendimento\":\"01/10/2026\",\"justificativa\":\"...\"}" }
```

Retorno do webhook `result_data` (data):
```json
{ "status": "pendente", "status_guia": "Pendente", "guia": "882989", "numero_solicitacao": "882989",
  "carteira": "17134403", "carteirinha_id": 123, "codigo_terapia": "50000470", "qtde_solicitada": 4,
  "data_solicitacao": "01/10/2026", "tabela": "22", "id_convenio": 16 }
```
O hub grava/atualiza a **Solicitação pendente** (match por `job_id`); a guia nasce quando a OP2 retorna Autorizado.

#### Rotina: `op1_autorizacao` (física — usada pela importação de planilha)

Igual à canônica (a importação em lote `POST /api/jobs/import/caesan-autorizacoes` monta o mesmo payload por linha da aba `modelo_csv`: `ID Paciente, Nome do Paciente, CID, data_atendimento, Técnica, PROFISSIONAL, Espc_Autorização, BASE_RC.ABREV, codigo, Total, dia_semana, caminho, JUSTIFICATIVA`).

#### Rotina: `op2_consultar_guia`

Campos obrigatórios: `guia` (nº da solicitação/guia); `cod_prestador` (default: credencial do tenant). OP0 automática; consulta no BIOS com payload fixo `{"coddao":490,"conteudo":null,"parametros":["W8",<guia>,"<prestador>"]}`.

Retorno do webhook `result_data` (data, lista por procedimento):
```json
[ { "guia": "882989", "status_guia": "Autorizado", "senha": "3201368829895",
    "data_solicitacao": "28/09/2026", "data_autorizacao": "28/09/2026",
    "codigo_terapia": "22010040", "nome_terapia": "Avaliação Neuropsicológica Infantil",
    "qtde_solicitada": 1, "sessoes_autorizadas": 1, "codigo_beneficiario": "9804304",
    "carteirinha_id": 123, "id_convenio": 16 } ]
```
Split do hub: `Autorizado` → `base_guias`; `Pendente`/`Negado` → `solicitacoes`.

#### Envelope de integrador

Todo job do hub sai com `params["id_integrador"]` (carimbo de `job_service._stamp_id_integrador`; garantido pela ponte `backend_worker._create_job_db`). O Local_worker despacha o pacote do integrador por esse carimbo (102 → `102-caesan`).

---

### 🟢 AMIL (`id_convenio = 9`)

Portal `https://credenciado.amil.com.br` (Akamai) · Worker: `Local_worker/Worker/9-amil/` · Fluxo por OP: `Local_worker/docs/fluxos/9-amil/` · Ref: `docs/plano_amil_op0_op1.md` · Release 2026-11-20/21

#### Rotina: `op0_login` (aliases `0`)

Login Selenium undetected-chromedriver (portal com Akamai). Sessão do driver: cookies/tokens em runtime, extração mascarada (tokens **nunca persistem completos no banco**). Operação **standalone** — não exige `carteirinha_ids`.

#### Rotina: `op1_consulta` / `op1_consulta_guias` (alias `1`) — Consulta de Guia de Autorização

Consulta no contexto autenticado da OP0 contra `/credenciadomedico/pedidos-autorizacao` (fetch via JS no navegador). **Operação standalone** — não exige `carteirinha_ids`.

**Validação do hub (400 se falhar):** a OP1 exige **≥ 1 filtro** em `params` — `data_ini`, `data_fim`, `senha` ou `carteirinha`. Com `senha` (ou `carteirinha`/`guia`), a API do portal **despreza o intervalo de datas** (filtro unificado `identificacao`).

Campos em `params` (todos opcionais, payload só com os preenchidos):
- `data_ini` / `data_fim` — ISO (ex. `2026-11-01`); intervalo de autorização
- `senha` — senha de autorização
- `carteirinha` — número da carteirinha
- `guia` — número do pedido
- Credenciais injetadas pelo hub: `login`, `senha_criptografada`, `cod_prestador`
- `strict_session_affinity=true` (fixado pelo hub para OP0/OP1) — a sessão Akamai fica presa ao mesmo slot Chrome

Payload exemplo:
```json
POST /api/jobs/
{ "type": "single", "rotina": "op1_consulta", "id_convenio": 9,
  "params": "{\"data_ini\":\"2026-11-01\",\"data_fim\":\"2026-11-20\"}" }
```

Retorno do webhook `result_data` (data — **1 record por procedimento**; detalhe por pedido enriquece a listagem):
```json
[ { "guia": "202611000001", "guia_prestador": "seq001",
    "carteirinha": "080988488", "codigo_beneficiario": "080988488",
    "paciente": "NOME DO ASSOCIADO", "status_guia": "Autorizado",
    "senha": "...", "data_solicitacao": "2026-11-01", "data_autorizacao": "2026-11-02",
    "validade": "2026-12-02", "codigo_terapia": "10101012", "nome_terapia": "SESSAO FISIOTERAPIA",
    "qtde_solicitada": 4, "sessoes_autorizadas": 4,
    "status_token": true, "codigo_faturamento": "91000947",
    "id_convenio": 9 } ]
```

Notas:
- `carteirinha`/`codigo_beneficiario` **sempre texto** (zeros à esquerda preservados — regra PO 2026-11-21).
- `status_guia` normalizado pelo sync: `Autorizado` / `Cancelado` / `Em análise`.
- Split do hub: `Autorizado` → `base_guias` (com `status_token`); `Cancelado`/`Em análise` → `solicitacoes`.
- `codigo_faturamento` (pacote) não é coluna de `base_guias` — o sync faz upsert do vínculo `procedimentos.codigo_procedimento → procedimentos.faturamento` por convênio; falha no cadastro não impede a gravação das guias.
- Carteirinha do beneficiário vinculada/criada automaticamente (`_ensure_carteirinha_amil`).
- 404 `integracao.pedido.autorizacao.nao.encontrado` = **resultado vazio** (job success com 0 records, sem retry).

---

### 🟢 ABA CLMF (`id_integrador = 101`, tipo agendamento)

Painel novo `https://app.abalarissamartinsferreira.com.br` (API + SSO) · Sistema antigo `https://abalarissamartinsferreira.com.br` (raiz PHP, alvo das OPs) · Fluxo por OP: `Local_worker/docs/fluxos/101-aba_clmf/`

> **2026-11-21 — login reescrito:** o login visual Selenium foi aposentado pelo portal. A OP0 agora é HTTP puro: `POST /api/auth/login` (painel) → `POST /api/sso/emitir` (token SSO de uso único) → POST do token → sessão PHP no sistema antigo. A sonda de sessão (`is_logged_in`) valida por `GET {BASE_URL}{SSO_DESTINO}` sem redirect. Falha → `LOGIN_REJEITADO` (fatal). Sem mudança no contrato das OP1/OP2 para o requisitante.

Operações do catálogo: `sincronizar_agendamentos` (OP1), `consultar_carteirinha` (OP2), `confirmar_agendamento`, `registrar_falta`, `remover_falta`, `atualizar_rc` — ver Anexo (Contract de capabilities) e `Local_worker/docs/fluxos/101-aba_clmf/fluxo_aba_clmf.yaml`.

---

## Anexo — Catálogo Canônico e Validação de Rotinas (2026-08-25)

Ref: `docs/plano_integradores_agendamento.md` · `docs/runbook_integradores_agendamento.md`

### Novo endpoint de espelho do catálogo (backend_worker)

`GET /api/v1/integradores/operacoes?id_integrador=<W>&apenas_ativas=true` — lista o catálogo
`worker.integrador_operacoes` com `rotina`, `operacao_canonica`, `ativo`, `modo_execucao` e dados do
integrador. Uso: diagnóstico e verificação de capabilities Hub↔backend_worker.

### Validação na criação de jobs (422)

Para convênios cujo integrador (via `convenios.id_integrador`) seja tipo **`agendamento`** (100/101),
`POST /api/v1/jobs` e `/api/v1/jobs/batch` passam a exigir `(id_integrador, rotina)` registrada e
**ativa** no catálogo — senão `422 {"detail": "Rotina 'opX' não registrada/ativa para o integrador Y..."}`,
sem criar o job. Convênios tipo `convenio` (1/2/3/6...) mantêm o comportamento legado (aliases aceitos).

### Contract de capabilities do Hub (para UIs e clientes)

`GET /api/integradores/meus` (JWT do tenant) →
```json
[{
  "id_integrador": 101, "sigla": "ABA_CLMF", "nome": "ABA CLMF",
  "tipo_operacao": "agendamento", "id_convenio": 101,
  "operacoes": ["atualizar_rc", "confirmar_agendamento", "consultar_carteirinha",
                 "registrar_falta", "remover_falta", "sincronizar_agendamentos"],
  "credenciais_configuradas": true
}]
```
Admin recebe todos os integradores de agendamento ativos; sub-usuário recebe os do gestor.

---

## 9. Bradesco Faturi (`id_convenio = 1`, `contexto = "fature"`) — MFA e Consulta em Cascata

> Release 2026-10-21 · Ref: `docs/plano_mfa_bradesco.md` · worker: `Local_worker/Worker/1-bradesco/op_fature/`

### 9.1 Endpoints MFA do hub (prefixo `/api`)

| Método | Rota | Auth | Função |
|---|---|---|---|
| GET | `/jobs/mfa/pending` | JWT (tenant) | Pendências MFA do usuário (poll 3s do `MfaWatcher` global) |
| POST | `/jobs/{id}/mfa` `{ "codigo": "123456" }` | JWT (dono do job) | Entrega o código digitado (4–8 dígitos) |
| POST | `/jobs/{id}/mfa/cancel` | JWT (dono) | Cancela a digitação → job error `MFA_CANCELLED` |
| GET | `/jobs/{id}/mfa` | JWT (dono) | Estado do ciclo (`none/required/provided/expired/cancelled/done` + `expires_at`) — **nunca expõe o código** |
| POST | `/jobs/{id}/mfa/required` | worker (webhook best-effort) | Telemetria: tela de código detectada |

Regras: timeout **300s por ciclo**; máx. **2 ciclos** (código rejeitado → novo pedido); `MFA_TIMEOUT`/`MFA_CANCELLED`/`MFA_MAX_CYCLES` são fatais (sem retry). O código trafega em `worker.jobs.mfa_code` (migration 0113), é consumido com `UPDATE...RETURNING` atômico e **apagado após o uso** (jamais logado).

### 9.2 OP1 `op1_consultar_guias` (cascata) — params do job

`{ "guia", "dataInicio" (YYYY-MM-DD), "dataFim", "prestador_id", "reg_ans", "contexto": "fature" }`

Fluxo: pré-passo `Status_Guia/Get?StatusGuia=199` (pendentes) → cascata `Status_Guia/GetGuiasLote` para cada `reg_ans` (`[reg_ans do job, "421715"]`, dedup) × cada `Status_Guia_Id` em `[5, 101, 102, 103, 4, 3, 403]` (prioriza 5) — para na primeira que localizar. Fetch JS com `AbortController` 20s + `set_script_timeout` 30s; HTTP 401/403 → `SessionExpiredError` (escada do scraper: re-login → reciclar driver — **nunca** "não localizada"); transporte falho sem resposta conclusiva → error re-tentável; todas 200 vazias → `"Guia não localizada"`.

Resultado: `[{ "guia", "status_guia", "descricao", "reg_ans", "status_guia_id", "tentativas", "duracao_ms" }]`.

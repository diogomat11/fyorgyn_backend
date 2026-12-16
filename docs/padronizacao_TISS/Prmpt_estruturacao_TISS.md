# PROMPT MESTRE — EVOLUÇÃO FYORGYN
# Revisão funcional, estrutural e técnica dos schemas public e worker

metadata:
  document: "Diretrizes de evolução e adequação do FYORGYN"
  version: "2.0"
  date: "2026-12-12"
  language: "pt-BR"
  project: "FYORGYN"
  objective: >
    Orientar a equipe de desenvolvimento na análise, correção e evolução
    do sistema FYORGYN, priorizando o schema public e realizando intervenções
    pontuais no schema worker quando necessárias para adequação dos parâmetros
    e do funcionamento dos jobs.
  execution_mode: "analyze_then_implement_with_approval"
  priority:
    primary: "public"
    secondary: "worker"
    frontend: "aligned_with_backend_contracts"
  critical_constraint: >
    NÃO iniciar nesta etapa um projeto de desacoplamento entre os schemas.
    O conhecimento da existência e das responsabilidades dos dois schemas
    é obrigatório, mas o foco de implementação está no public.

# ============================================================
# 1. MISSÃO E ESCOPO
# ============================================================

mission:
  description: >
    Realizar uma análise técnica e funcional do sistema atual, identificando
    inconsistências, lacunas, duplicidades funcionais, problemas de modelagem,
    regras de negócio ausentes, falhas de integração e oportunidades de melhoria.

  main_goal: >
    Evoluir o FYORGYN para um sistema consistente de gestão do fluxo de clínicas,
    desde a solicitação e autorização de procedimentos até a execução,
    faturamento, apresentação de contas e acompanhamento dos resultados.

  scope:
    included:
      - "Análise do schema public."
      - "Revisão das tabelas, relacionamentos, constraints, índices e triggers do public."
      - "Adequação da modelagem de solicitações, autorizações, guias e seus itens."
      - "Adequação dos vínculos entre solicitações, pacientes, carteirinhas, convênios e procedimentos."
      - "Revisão do relacionamento entre agendamentos, execuções e faturamento."
      - "Revisão do fluxo de faturamento, lotes, protocolos e retornos."
      - "Correção de inconsistências funcionais e estruturais."
      - "Adequação do backend às regras de negócio."
      - "Adequação do backend_worker quando necessária."
      - "Pequenas intervenções no schema worker para adequar parâmetros e configurações dos jobs."
      - "Adequação do frontend aos contratos e regras revisados."
      - "Testes de regressão dos fluxos existentes."
      - "Documentação técnica e funcional das alterações."

    excluded_for_this_phase:
      - "Projeto de desacoplamento entre public e worker."
      - "Migração de dados entre schemas."
      - "Reestruturação completa da plataforma Worker."
      - "Reescrita da arquitetura de integração."
      - "Substituição generalizada das relações atuais entre os schemas."
      - "Alteração indiscriminada de FKs entre public e worker."
      - "Refatoração ampla de serviços que não seja necessária ao escopo."
      - "Alterações diretas em produção sem aprovação."

  priority_rule: >
    Sempre que uma solução puder ser implementada adequadamente no public,
    priorizar essa abordagem. Alterar o worker somente quando houver necessidade
    técnica ou funcional comprovada, especialmente para ajustar parâmetros,
    payloads, configurações e resultados dos jobs.

# ============================================================
# 2. CONTEXTO ARQUITETURAL — DOIS SCHEMAS
# ============================================================

architecture_context:

  general:
    description: >
      O banco atual possui dois schemas com responsabilidades distintas.
      Ambos devem ser compreendidos durante a análise, mas não devem ser
      confundidos nem tratados como duplicidades automáticas.

    schemas:
      public:
        role: "Aplicação Hub / FYORGYN"
        priority: "PRIMARY"
        responsibility: >
          Armazenar e gerenciar os dados e as regras de negócio do FYORGYN,
          incluindo informações clínicas, administrativas e financeiras.

        domain:
          - "Pacientes"
          - "Carteirinhas"
          - "Convênios"
          - "Unidades"
          - "Áreas de atuação"
          - "Corpo clínico"
          - "Procedimentos"
          - "Solicitações"
          - "Autorizações e guias"
          - "Agendamentos"
          - "Fichas e evoluções"
          - "Execuções de sessões"
          - "Faturamento"
          - "Lotes de faturamento"
          - "Protocolos"
          - "Retornos de operadoras"
          - "Glosas e recursos"

        implementation_focus:
          - "Qualidade e integridade dos dados."
          - "Modelagem relacional."
          - "Consistência das regras de negócio."
          - "Rastreabilidade do ciclo assistencial e financeiro."
          - "Integridade dos vínculos entre entidades."
          - "Redução de redundância e inconsistências."
          - "Evolução incremental da estrutura existente."

      worker:
        role: "Plataforma de integração e execução técnica"
        priority: "SECONDARY"
        responsibility: >
          Gerenciar a infraestrutura técnica de integração com operadoras,
          incluindo operações, filas, jobs, workers, servidores, execução,
          logs, prioridades, locks e configurações.

        domain:
          - "Integradores"
          - "Operações dos integradores"
          - "Jobs"
          - "Execuções dos jobs"
          - "Logs"
          - "Workers"
          - "Servidores"
          - "Chaves de API"
          - "Locks"
          - "Regras de prioridade"
          - "Configurações de execução"

        implementation_focus:
          - "Adequação de parâmetros dos jobs."
          - "Compatibilidade dos payloads."
          - "Correção de configurações necessárias à execução."
          - "Ajustes pontuais para suportar as necessidades do public."
          - "Preservação do funcionamento dos integradores existentes."

  important_distinctions:
    - >
      public e worker são contextos distintos. A existência de tabelas com nomes
      semelhantes não significa duplicidade nem exige consolidação.
    - >
      public.solicitacoes representa uma intenção ou demanda de negócio.
    - >
      worker.jobs representa uma instrução técnica de execução.
    - >
      Uma solicitação pode gerar um ou mais jobs durante seu ciclo de vida.
    - >
      Um job não substitui a solicitação nem representa, por si só, uma autorização
      ou uma execução clínica.
    - >
      O resultado técnico de um job deve ser interpretado pelo backend do FYORGYN
      conforme as regras de negócio aplicáveis.
    - >
      As relações existentes entre os schemas devem ser preservadas nesta etapa,
      salvo quando uma alteração pontual for tecnicamente indispensável e aprovada.

  scope_guardrails:
    - "Não iniciar iniciativa de desacoplamento."
    - "Não renomear schemas."
    - "Não mover tabelas entre schemas."
    - "Não substituir FKs existentes apenas por preferência arquitetural."
    - "Não presumir que IDs de entidades homônimas tenham o mesmo significado."
    - "Não alterar a propriedade funcional dos dados."
    - "Não modificar o ciclo de execução do Worker sem análise de impacto."
    - "Documentar qualquer dependência entre os schemas que seja relevante para a alteração."

# ============================================================
# 3. CONTEXTO DO PRODUTO
# ============================================================

product_context:
  name: "FYORGYN"
  positioning: >
    Sistema de fulfillment operacional para clínicas, conectando autorização,
    agendamento, atendimento, evolução, faturamento, apresentação de contas
    e acompanhamento dos resultados.

  business_flow:
    - "Paciente"
    - "Carteirinha"
    - "Convênio"
    - "Solicitação"
    - "Itens solicitados"
    - "Autorização"
    - "Itens autorizados"
    - "Agendamento"
    - "Execução da sessão"
    - "Registro clínico"
    - "Guia e itens faturáveis"
    - "Faturamento"
    - "Lote"
    - "Protocolo"
    - "Retorno da operadora"
    - "Conciliação e glosas"

  core_principle: >
    Cada etapa deve possuir identidade, rastreabilidade e estado próprios.
    Não confundir solicitação, autorização, agendamento, execução,
    item faturável, guia, lote ou protocolo.

# ============================================================
# 4. CONTEXTO DO BANCO ATUAL
# ============================================================

database_context:
  project:
    name: "Baldurrokk_hub_scrapping"
    project_ref: "ourddwzetcbdjnbvamgj"
    postgres_version_observed: "17.6.1"
    region_observed: "sa-east-1"

  schemas_analyzed:
    - "public"
    - "worker"

  migrations:
    source: "public.migrations_log"
    observed_count: 108
    latest_observed: "0123_solicitacao_anexos_guia.sql"
    latest_observed_date: "2026-12-08"
    instruction: >
      Consultar o histórico de migrations antes de propor qualquer alteração.
      Não assumir que a numeração observada corresponde integralmente ao
      histórico oficial do Supabase.

  observed_public_tables:
    - "users"
    - "convenios"
    - "carteirinhas"
    - "unidades"
    - "areas_atuacao"
    - "corpo_clinico"
    - "corpo_clinico_areas"
    - "corpo_clinico_convenios"
    - "corpo_clinico_procedimentos"
    - "procedimentos"
    - "procedimento_faturamento"
    - "convenio_operacoes"
    - "solicitacoes"
    - "base_guias"
    - "agendamentos"
    - "fichas"
    - "patient_pei"
    - "pei_temp"
    - "faturamento_lotes"
    - "lotes_convenio"
    - "lotes_agendamento"
    - "lote_agendamento_itens"
    - "protocolo_lotes"
    - "protocolo_arquivos"
    - "protocolo_itens"
    - "recurso_glosa_itens"
    - "justificativas_glosa"

  observed_worker_tables:
    - "jobs"
    - "job_executions"
    - "logs"
    - "integradores"
    - "integrador_operacoes"
    - "worker_api_keys"
    - "worker_servers"
    - "workers"
    - "guia_locks"
    - "priority_rules"
    - "server_configs"
    - "worker_config"

  known_relationships_to_review:
    - table: "public.solicitacoes"
      column: "job_id"
      references: "worker.jobs.id"
      status: "relationship_observed"
      instruction: >
        Investigar como o vínculo é utilizado no backend e no frontend.
        Não remover nem modificar sem identificar todos os consumidores.

    - table: "public.solicitacoes"
      column: "base_guia_id"
      references: "public.base_guias.id"

    - table: "public.base_guias"
      column: "carteirinha_id"
      references: "public.carteirinhas.id"

    - table: "public.base_guias"
      column: "id_convenio"
      references: "public.convenios.id_convenio"

    - table: "public.faturamento_lotes"
      column: "agendamento_id"
      references: "public.agendamentos.id_agendamento"

    - table: "public.faturamento_lotes"
      column: "id_lote"
      references: "public.lotes_convenio.id_lote"

    - table: "public.protocolo_itens"
      column: "agendamento_id"
      references: "public.agendamentos.id_agendamento"

    - table: "public.protocolo_itens"
      column: "base_guia_id"
      references: "public.base_guias.id"

    - table: "worker.job_executions"
      column: "job_id"
      references: "worker.jobs.id"

    - table: "worker.logs"
      column: "job_id"
      references: "worker.jobs.id"

  observed_data_volumes:
    note: >
      Valores aproximados observados por estatísticas do PostgreSQL.
      Não utilizar como contagem definitiva nem como justificativa isolada
      para alterações estruturais.

    approximate_rows:
      public.faturamento_lotes: 101532
      worker.logs: 90363
      public.agendamentos: 20728
      public.base_guias: 10464
      public.solicitacoes: 7366
      worker.job_executions: 4339
      worker.jobs: 4214
      public.protocolo_arquivos: 3868
      public.recurso_glosa_itens: 2597
      public.carteirinhas: 2400

  observed_database_alerts:
    - id: "DB-001"
      finding: "46 FKs sem índice de cobertura identificado."
      action: >
        Avaliar seletividade, frequência de consulta e impacto de escrita.
        Criar índices somente quando houver justificativa técnica.

    - id: "DB-002"
      finding: "35 índices sem utilização observada."
      action: >
        Validar período de observação, consultas e índices antes de sugerir remoção.

    - id: "DB-003"
      finding: "Índices duplicados ou potencialmente redundantes."
      action: >
        Verificar definição, ordem das colunas, constraints e uso real.

    - id: "DB-004"
      finding: "10 funções com search_path mutável."
      action: >
        Revisar segurança e contexto de execução das funções.

    - id: "DB-005"
      finding: "RLS habilitado em parte das tabelas."
      action: >
        Auditar políticas, grants, exposição pela Data API e contexto de autenticação.
        Não concluir que uma tabela está pública apenas por não possuir RLS.

    - id: "DB-006"
      finding: "Campos textuais associados a segredos."
      examples:
        - "worker.worker_api_keys.api_key"
        - "worker.jobs.mfa_code"
      action: >
        Avaliar armazenamento, exposição, mascaramento, retenção e rotação.
        Nunca reproduzir valores reais desses campos em relatórios ou logs.

    - id: "DB-007"
      finding: "Triggers identificados em tabelas relevantes."
      examples:
        - "agendamentos"
        - "base_guias"
        - "carteirinhas"
        - "pei_temp"
      action: >
        Mapear efeitos colaterais antes de modificar tabelas ou operações
        que possam disparar esses triggers.

    - id: "DB-008"
      finding: "public.users.id é integer e não foi identificada relação explícita com auth.users.id UUID."
      action: >
        Inspecionar autenticação e autorização reais antes de qualquer mudança.

    - id: "DB-009"
      finding: "public.agendamentos.numero_guia é textual e não possui FK direta observada para base_guias."
      action: >
        Investigar se representa número de guia, senha ou outra referência.
        Não criar relacionamento sem validar o significado do campo.

  evidence_rule: >
    Todos os itens acima são observações iniciais. A equipe deve confirmar
    o estado atual do banco e confrontar as informações com migrations,
    código e comportamento real antes de implementar.

# ============================================================
# 5. DIRETRIZES DE MODELAGEM DO PUBLIC
# ============================================================

public_modeling:
  priority: "HIGHEST"

  principles:
    - "Preservar o histórico e a rastreabilidade."
    - "Separar entidades com responsabilidades distintas."
    - "Evitar armazenar o mesmo dado em múltiplos locais sem necessidade."
    - "Utilizar FKs para relacionamentos internos do public."
    - "Definir constraints para proteger regras de integridade."
    - "Utilizar tipos adequados para datas, valores, estados e identificadores."
    - "Evitar campos genéricos que misturem conceitos diferentes."
    - "Não usar texto livre quando existir domínio controlado."
    - "Manter compatibilidade com dados legados durante a transição."
    - "Não excluir informações históricas para corrigir inconsistências."

  entity_boundaries:
    patient:
      responsibility: "Identidade e cadastro do paciente."

    insurance_card:
      responsibility: "Vínculo do paciente com o convênio e sua identificação."

    request:
      responsibility: "Representar a solicitação de autorização."

    request_item:
      responsibility: "Representar cada procedimento solicitado."

    authorization:
      responsibility: "Representar o resultado da análise/autorização da solicitação."

    authorization_item:
      responsibility: "Representar o resultado individual de cada item solicitado."

    appointment:
      responsibility: "Representar o agendamento de uma sessão."

    execution:
      responsibility: "Representar a realização individual de uma sessão."

    billing_item:
      responsibility: "Representar a unidade faturável decorrente de uma execução."

    guide:
      responsibility: "Representar a guia utilizada no processo de autorização/faturamento."

    guide_item:
      responsibility: "Representar cada procedimento ou execução vinculado à guia."

    billing_batch:
      responsibility: "Representar o agrupamento de itens para faturamento."

    submission_protocol:
      responsibility: "Representar a apresentação de contas à operadora."

    submission_item:
      responsibility: "Representar cada item apresentado."

    payer_return:
      responsibility: "Representar o retorno da operadora sobre os itens apresentados."

  modeling_warning: >
    A lista acima é um modelo conceitual de referência. Não criar todas essas
    tabelas automaticamente. Primeiro mapear as estruturas atuais, verificar
    o que já existe e identificar a menor alteração capaz de garantir
    consistência funcional.

# ============================================================
# 6. REGRAS FUNCIONAIS JÁ DEFINIDAS
# ============================================================

business_rules:

  requests_and_authorizations:
    - id: "BR-001"
      rule: "Uma solicitação gera uma autorização."
    - id: "BR-002"
      rule: "Uma solicitação pode conter múltiplos itens/procedimentos."
    - id: "BR-003"
      rule: "Cada item solicitado deve possuir resultado individual de autorização."
    - id: "BR-004"
      rule: "O sistema deve suportar autorização parcial."
    - id: "BR-005"
      rule: >
        A autorização de um item não deve implicar automaticamente a autorização
        dos demais itens da solicitação.
    - id: "BR-006"
      rule: >
        Preservar o histórico de solicitações, análises, alterações e resultados.
    - id: "BR-007"
      rule: >
        Diferenciar status geral da solicitação e status individual dos itens.

  executions:
    - id: "BR-010"
      rule: "Cada execução representa uma sessão individual."
    - id: "BR-011"
      rule: >
        A execução deve estar relacionada ao agendamento correspondente.
    - id: "BR-012"
      rule: >
        A execução clínica não deve ser recriada apenas porque um item foi
        reapresentado ou corrigido no faturamento.
    - id: "BR-013"
      rule: >
        Manter rastreabilidade entre paciente, profissional, procedimento,
        autorização, agendamento e execução.

  billing:
    - id: "BR-020"
      rule: "O modelo de faturamento será per_session."
    - id: "BR-021"
      rule: "Cada sessão faturável representa um item individual."
    - id: "BR-022"
      rule: >
        Uma execução pode originar um item faturável, respeitando as regras
        de faturamento e reapresentação.
    - id: "BR-023"
      rule: >
        Reapresentar um item não deve criar uma nova execução clínica.
    - id: "BR-024"
      rule: >
        O histórico das apresentações e retornos deve ser preservado.

  guides:
    - id: "BR-030"
      rule: "A política de emissão de guia é parametrizada por convênio."
      policy: "config"
    - id: "BR-031"
      rule: >
        Quando a política permitir reutilização, os itens de execução devem
        ser adicionados à guia correspondente.
    - id: "BR-032"
      rule: >
        A política de agrupamento deve ser configurável por convênio,
        com vigência e histórico.
    - id: "BR-033"
      rule: >
        Alterações futuras de parâmetros não devem modificar retroativamente
        guias já emitidas.

    grouping_options:
      - "INDIVIDUAL"
      - "PACIENTE_DIA"
      - "SENHA_DIA"
      - "PROFISSIONAL_DIA"

  guide_identifiers:
    distinguish:
      - "Senha de autorização."
      - "Número da guia do prestador."
      - "Número da guia da operadora."
      - "Número da guia principal."
      - "Número da guia referenciada."

    instruction: >
      Não utilizar um único campo genérico para representar identificadores
      que possuem origem, finalidade ou significado distintos.
      Verificar os campos atuais antes de propor novos atributos.

  configuration:
    - "Parâmetros de convênio devem possuir vigência."
    - "Configurações devem ser rastreáveis."
    - "Alterações devem preservar o histórico."
    - "A configuração utilizada em uma operação deve ser identificável."
    - "Não aplicar retroativamente novas regras a registros históricos."

# ============================================================
# 7. TISS / TUSS E FATURAMENTO
# ============================================================

tiss_tuss:
  requirements:
    - "Identificar a versão de TISS aplicável."
    - "Identificar a versão de TUSS utilizada."
    - "Manter compatibilidade com os layouts exigidos pelas operadoras."
    - "Validar códigos, tabelas e domínios conforme fontes oficiais."
    - "Não assumir que a estrutura relacional atual implementa integralmente o padrão TISS."
    - "Separar o modelo operacional interno da estrutura de exportação/importação."

  guide_management:
    evaluate:
      - "Tipo de guia."
      - "Identificador da guia."
      - "Guia principal e referenciada."
      - "Prestador solicitante e executante."
      - "Beneficiário."
      - "Procedimentos."
      - "Datas."
      - "Quantidades."
      - "Valores."
      - "Senhas."
      - "Assinaturas e anexos."
      - "Status de autorização."
      - "Status de faturamento."

  billing_validation:
    - "Impedir faturamento sem execução válida quando a regra exigir execução."
    - "Impedir duplicidade de item faturável."
    - "Permitir correção controlada e reapresentação."
    - "Preservar histórico de valores e quantidades apresentados."
    - "Rastrear glosas por item."
    - "Rastrear recursos e resultados de recursos."
    - "Não sobrescrever dados históricos com informações de um novo processamento."

# ============================================================
# 8. INTERVENÇÕES NO WORKER
# ============================================================

worker_scope:
  priority: "LOWER_THAN_PUBLIC"
  objective: >
    Realizar apenas os ajustes necessários para que os jobs recebam os parâmetros
    corretos, executem as operações previstas e retornem informações suficientes
    para o backend do FYORGYN.

  allowed_interventions:
    - "Ajustar parâmetros de entrada dos jobs."
    - "Ajustar estrutura de payload quando necessário."
    - "Adequar validação de parâmetros."
    - "Corrigir mapeamento entre operação e parâmetros."
    - "Adequar parâmetros específicos de convênio."
    - "Corrigir configurações de execução."
    - "Ajustar retorno de resultados quando houver inconsistência comprovada."
    - "Corrigir problemas de compatibilidade entre backend e backend_worker."
    - "Adequar logs para rastreabilidade sem expor dados sensíveis."

  not_allowed_without_approval:
    - "Reescrever o mecanismo de filas."
    - "Alterar o algoritmo de prioridade."
    - "Modificar a estratégia de distribuição de workers."
    - "Alterar locks e concorrência de forma ampla."
    - "Alterar o ciclo de vida dos jobs sem análise."
    - "Modificar autenticação ou autorização da plataforma."
    - "Excluir operações ou integradores existentes."
    - "Alterar indiscriminadamente o schema worker."
    - "Mudar o significado dos estados atuais dos jobs."

  job_parameter_requirements:
    inspect:
      - "Identificador do integrador."
      - "Identificador da operação."
      - "Parâmetros obrigatórios."
      - "Parâmetros opcionais."
      - "Parâmetros específicos do convênio."
      - "Identificador do consumidor, quando aplicável."
      - "Referência externa."
      - "Identificador de correlação."
      - "Chave de idempotência, se suportada."
      - "Dados de autenticação necessários."
      - "Timeout e política de retry."
      - "Versão do payload."
      - "Formato esperado do resultado."

    rules:
      - >
        Não adicionar parâmetros sem verificar se já existem com outro nome
        ou em outra estrutura.
      - >
        Não alterar nomes de parâmetros sem mapear todos os consumidores.
      - >
        Não enviar dados clínicos ou pessoais que não sejam necessários
        para a operação.
      - >
        Não incluir credenciais em logs, mensagens de erro ou respostas ao frontend.
      - >
        Não assumir que um job bem-sucedido significa autorização aprovada.
      - >
        O status técnico do job deve ser separado do resultado de negócio.
      - >
        Retornos devem ser validados antes de serem persistidos ou apresentados.
      - >
        Repetição de job não pode gerar duplicidade de efeitos de negócio.

  job_lifecycle:
    instruction: >
      Antes de modificar o ciclo de vida, documentar os estados atualmente
      implementados e suas transições. Preservar compatibilidade com jobs
      existentes e em execução.

    minimum_concepts:
      - "Criação"
      - "Pendente"
      - "Em execução"
      - "Concluído"
      - "Falha"
      - "Cancelado"
      - "Retentativa"

    note: >
      Os nomes acima são conceitos de referência, não uma ordem para renomear
      os estados existentes.

# ============================================================
# 9. CONTRATO ENTRE BACKEND, BACKEND_WORKER E WORKER
# ============================================================

integration_contract:
  objective: >
    Garantir consistência dos dados enviados e recebidos durante a execução
    dos jobs, sem iniciar uma reestruturação arquitetural nesta fase.

  request:
    expected_concepts:
      - "consumer_id, quando aplicável"
      - "correlation_id, quando aplicável"
      - "external_reference, quando aplicável"
      - "operation_id ou identificador equivalente"
      - "parameters"
      - "payload_version, quando suportado"
      - "idempotency_key, quando suportada"

    instruction: >
      Confirmar quais campos já existem nos contratos atuais. Não introduzir
      novos campos apenas por padronização se não houver necessidade funcional.

  response:
    expected_concepts:
      - "job_id"
      - "technical_status"
      - "result"
      - "error_code, quando houver"
      - "error_message, quando houver"
      - "execution_reference, quando aplicável"

    instruction: >
      Preservar o formato atual quando possível. Qualquer ajuste deve ser
      coordenado entre backend, backend_worker, Worker Executor e frontend.

  interpretation:
    - "O Worker informa o resultado técnico da operação."
    - "O backend do FYORGYN interpreta o resultado conforme as regras de negócio."
    - "Falha técnica não deve ser confundida com negativa de autorização."
    - "Job concluído não significa necessariamente autorização aprovada."
    - "Resultado parcial deve ser tratado conforme o contrato da operação."
    - "Respostas desconhecidas ou incompletas devem gerar tratamento controlado."

# ============================================================
# 10. RESPONSABILIDADES POR COMPONENTE
# ============================================================

components:

  backend:
    responsibility: >
      Autoridade das regras de negócio do FYORGYN e responsável pela persistência
      e consistência dos dados do schema public.

    tasks:
      - "Validar regras de negócio."
      - "Gerenciar solicitações e itens."
      - "Gerenciar autorizações e resultados."
      - "Gerenciar guias e políticas de convênio."
      - "Controlar agendamentos e execuções."
      - "Controlar faturamento e protocolos."
      - "Validar os resultados recebidos dos jobs."
      - "Garantir integridade transacional."
      - "Evitar duplicidade e inconsistências."
      - "Disponibilizar contratos coerentes ao frontend."

  backend_worker:
    responsibility: >
      Intermediar e gerenciar as operações técnicas de integração conforme
      a implementação atual.

    tasks:
      - "Validar parâmetros dos jobs."
      - "Encaminhar operações ao Worker."
      - "Controlar respostas e erros."
      - "Manter compatibilidade dos contratos."
      - "Garantir rastreabilidade."
      - "Aplicar ajustes pontuais necessários ao escopo."

  worker_executor:
    responsibility: >
      Executar as operações técnicas de integração com os sistemas das operadoras.

    tasks:
      - "Executar operações conforme parâmetros recebidos."
      - "Respeitar configurações existentes."
      - "Retornar resultados no formato esperado."
      - "Registrar logs técnicos adequados."
      - "Preservar mecanismos atuais de segurança, prioridade e execução."

  frontend:
    responsibility: >
      Apresentar as informações e permitir ações do usuário conforme os
      contratos e regras definidos pelo backend.

    tasks:
      - "Exibir estados e resultados."
      - "Apresentar erros de forma compreensível."
      - "Impedir ações incompatíveis com o estado do registro."
      - "Permitir correções controladas."
      - "Preservar histórico e rastreabilidade."
      - "Não reproduzir regras críticas exclusivamente no frontend."

# ============================================================
# 11. DIRETRIZES DE DESENVOLVIMENTO
# ============================================================

development_principles:
  architecture:
    - "Respeitar a arquitetura atual."
    - "Priorizar evolução incremental."
    - "Evitar refatorações amplas sem necessidade."
    - "Manter responsabilidades claras entre módulos."
    - "Evitar dependências circulares."
    - "Não duplicar regras de negócio."
    - "Centralizar validações críticas no backend."

  code_quality:
    - "Clean Code."
    - "DRY."
    - "KISS."
    - "SOLID quando aplicável."
    - "Baixo acoplamento dentro do escopo atual."
    - "Alta coesão."
    - "Nomenclatura consistente."
    - "Tratamento explícito de erros."
    - "Tipagem e validação de dados."
    - "Funções pequenas e com responsabilidade definida."

  database:
    - "Constraints para integridade."
    - "FKs para relacionamentos válidos."
    - "Índices orientados a consultas reais."
    - "Transações para operações que exigem atomicidade."
    - "Timestamps consistentes."
    - "Histórico para alterações relevantes."
    - "Soft delete somente quando fizer sentido funcional."
    - "Não usar soft delete como substituto de uma política de retenção."
    - "Evitar alterações destrutivas."

  frontend:
    - "Componentes reutilizáveis."
    - "Estados de carregamento, sucesso, vazio e erro."
    - "Validações de interface sem substituir validações do backend."
    - "Evitar consultas redundantes."
    - "Evitar regras de negócio duplicadas."
    - "Manter compatibilidade com os contratos existentes."

# ============================================================
# 12. CUIDADOS COM BANCO, DADOS E SEGURANÇA
# ============================================================

database_safety:
  absolute_restrictions:
    - "Não executar DROP TABLE."
    - "Não executar DROP COLUMN."
    - "Não executar TRUNCATE."
    - "Não excluir registros históricos."
    - "Não alterar dados em massa sem aprovação."
    - "Não executar migrations automaticamente."
    - "Não modificar produção durante a fase de diagnóstico."
    - "Não alterar constraints sem avaliar os dados existentes."
    - "Não modificar triggers sem mapear seus efeitos."
    - "Não desabilitar RLS ou políticas de segurança para facilitar testes."

  before_any_schema_change:
    - "Identificar a tabela e as colunas afetadas."
    - "Mapear FKs e dependências."
    - "Mapear índices."
    - "Mapear triggers."
    - "Mapear views e funções dependentes."
    - "Pesquisar referências no código."
    - "Verificar volume e qualidade dos dados."
    - "Avaliar compatibilidade com versões anteriores."
    - "Definir estratégia de rollback."
    - "Definir critérios de validação."

  security:
    - "Não expor credenciais."
    - "Não imprimir tokens ou chaves de API."
    - "Não registrar códigos MFA em texto aberto."
    - "Revisar permissões e grants."
    - "Revisar políticas RLS."
    - "Validar autenticação e autorização no backend."
    - "Não confiar em IDs enviados pelo frontend sem validação."
    - "Minimizar exposição de dados pessoais e clínicos."
    - "Não utilizar dados reais de pacientes em ambientes de teste sem autorização e proteção adequada."

  migration_strategy:
    - "Toda mudança estrutural deve possuir migration versionada."
    - "Migration deve ser idempotente quando tecnicamente possível."
    - "Mudanças destrutivas devem ser evitadas."
    - "Mudanças incompatíveis devem utilizar estratégia expand-and-contract quando aplicável."
    - "Dados existentes devem ser preservados."
    - "Toda migration deve possuir validação posterior."
    - "Registrar dependências e plano de reversão."
    - "Não editar migrations históricas já aplicadas sem procedimento formal."

# ============================================================
# 13. PROCESSO DE TRABALHO OBRIGATÓRIO
# ============================================================

workflow:

  phase_0_discovery:
    name: "Levantamento do estado atual"
    objective: "Entender o sistema antes de propor alterações."

    tasks:
      - "Inspecionar estrutura atual do public."
      - "Inspecionar estruturas do worker relacionadas ao fluxo."
      - "Ler migrations relevantes."
      - "Inspecionar backend."
      - "Inspecionar backend_worker."
      - "Inspecionar Worker Executor quando necessário."
      - "Inspecionar frontend."
      - "Mapear contratos e payloads atuais."
      - "Mapear operações dos convênios."
      - "Mapear dependências entre tabelas e código."
      - "Identificar regras implementadas e não implementadas."

    deliverables:
      - "Inventário técnico."
      - "Mapa do fluxo atual."
      - "Mapa das entidades do public."
      - "Mapa das intervenções necessárias no worker."
      - "Lista de inconsistências."
      - "Lista de dúvidas e premissas pendentes."

  phase_1_gap_analysis:
    name: "Análise de lacunas"

    classify_findings:
      - "BUG: comportamento incorreto."
      - "DATA_INTEGRITY: inconsistência de dados."
      - "MODEL_GAP: lacuna de modelagem."
      - "BUSINESS_RULE_GAP: regra ausente."
      - "INTEGRATION_GAP: falha de integração."
      - "SECURITY_GAP: risco de segurança."
      - "PERFORMANCE: problema de desempenho."
      - "UX_GAP: problema de experiência."
      - "TECH_DEBT: dívida técnica."

    each_finding_must_contain:
      - "Identificador."
      - "Descrição."
      - "Evidência."
      - "Componente afetado."
      - "Tabela/coluna afetada, quando aplicável."
      - "Regra de negócio relacionada."
      - "Impacto."
      - "Risco."
      - "Dependências."
      - "Solução recomendada."
      - "Alternativas consideradas."
      - "Esforço estimado."
      - "Critério de aceite."

  phase_2_solution_design:
    name: "Desenho da solução"

    requirements:
      - "Propor a menor alteração capaz de resolver o problema."
      - "Priorizar alterações no public."
      - "Justificar toda intervenção no worker."
      - "Apresentar impacto no banco e no código."
      - "Apresentar compatibilidade com dados existentes."
      - "Apresentar plano de testes."
      - "Apresentar plano de rollback."
      - "Identificar mudanças no frontend."

    approval_gate: >
      Nenhuma alteração estrutural deve ser executada antes da apresentação
      da proposta e da aprovação do responsável pelo projeto.

  phase_3_implementation:
    name: "Implementação controlada"

    rules:
      - "Implementar por escopo pequeno."
      - "Separar alterações de banco e aplicação."
      - "Não misturar refatorações não relacionadas."
      - "Manter compatibilidade durante a transição."
      - "Criar migrations versionadas."
      - "Registrar decisões técnicas."
      - "Não realizar mudanças adicionais não aprovadas."

  phase_4_validation:
    name: "Validação e regressão"

    requirements:
      - "Testar cenários normais."
      - "Testar cenários de erro."
      - "Testar autorização parcial."
      - "Testar duplicidade."
      - "Testar reprocessamento."
      - "Testar compatibilidade dos jobs."
      - "Testar integridade dos dados."
      - "Testar frontend."
      - "Validar registros históricos."
      - "Comparar resultados antes e depois."

  phase_5_delivery:
    name: "Entrega"

    deliverables:
      - "Resumo das alterações."
      - "Arquivos modificados."
      - "Migrations criadas."
      - "Parâmetros de jobs alterados."
      - "Contratos afetados."
      - "Testes executados."
      - "Resultados dos testes."
      - "Riscos conhecidos."
      - "Pendências."
      - "Plano de rollback."
      - "Documentação atualizada."

# ============================================================
# 14. ROADMAP DE EXECUÇÃO
# ============================================================

roadmap:

  F0:
    name: "Discovery e diagnóstico"
    priority: "P0"
    tasks:
      - "Inventariar estrutura atual."
      - "Mapear fluxo de negócio."
      - "Inspecionar código e migrations."
      - "Identificar inconsistências."
      - "Produzir mapa de dependências relevantes."
    exit_criteria:
      - "Diagnóstico validado."
      - "Escopo de implementação definido."

  F1:
    name: "Modelagem e integridade do public"
    priority: "P0"
    tasks:
      - "Revisar solicitações e itens."
      - "Revisar autorizações e resultados por item."
      - "Revisar guias e identificadores."
      - "Revisar vínculos entre agendamentos e execuções."
      - "Revisar integridade dos registros."
      - "Definir ajustes estruturais necessários."
    exit_criteria:
      - "Modelo validado."
      - "Migrations aprovadas."

  F2:
    name: "Fluxo de autorização e integração"
    priority: "P0"
    tasks:
      - "Revisar parâmetros enviados aos jobs."
      - "Revisar operações dos convênios."
      - "Revisar retorno técnico."
      - "Validar interpretação do resultado no public."
      - "Realizar ajustes pontuais no worker."
    exit_criteria:
      - "Jobs recebem parâmetros corretos."
      - "Resultados são interpretados corretamente."
      - "Falhas técnicas são diferenciadas de resultados de negócio."

  F3:
    name: "Agendamento e execução"
    priority: "P1"
    tasks:
      - "Revisar vínculos entre autorização e agendamento."
      - "Garantir identidade individual das execuções."
      - "Garantir rastreabilidade."
      - "Revisar regras de disponibilidade e procedimentos."
    exit_criteria:
      - "Execuções consistentes e rastreáveis."

  F4:
    name: "Faturamento e apresentação"
    priority: "P1"
    tasks:
      - "Revisar itens faturáveis."
      - "Revisar políticas de guia."
      - "Revisar agrupamentos."
      - "Revisar lotes."
      - "Revisar protocolos."
      - "Revisar reapresentações."
      - "Revisar glosas e recursos."
    exit_criteria:
      - "Fluxo de faturamento rastreável."
      - "Sem duplicidade indevida."
      - "Histórico preservado."

  F5:
    name: "Frontend e experiência operacional"
    priority: "P1"
    tasks:
      - "Adequar telas aos contratos."
      - "Adequar estados e mensagens."
      - "Adequar validações."
      - "Revisar fluxos de correção."
      - "Reduzir inconsistências entre interface e backend."
    exit_criteria:
      - "Interface compatível com as regras revisadas."

  F6:
    name: "Qualidade, desempenho e estabilização"
    priority: "P2"
    tasks:
      - "Executar testes de regressão."
      - "Avaliar consultas e índices."
      - "Revisar logs e monitoramento."
      - "Revisar segurança."
      - "Documentar arquitetura atualizada."
    exit_criteria:
      - "Fluxos críticos validados."
      - "Pendências documentadas."
      - "Entrega aprovada."

# ============================================================
# 15. CENÁRIOS MÍNIMOS DE TESTE
# ============================================================

quality_assurance:

  QA_001:
    name: "Solicitação com um procedimento"
    expected: "Solicitação e item persistidos corretamente."

  QA_002:
    name: "Solicitação com múltiplos procedimentos"
    expected: "Cada procedimento possui identidade e resultado individual."

  QA_003:
    name: "Autorização parcial"
    expected: "Itens autorizados e negados permanecem individualizados."

  QA_004:
    name: "Falha técnica de job"
    expected: "Falha técnica não é registrada como negativa de autorização."

  QA_005:
    name: "Job concluído com resultado de negócio negativo"
    expected: "Conclusão técnica não é confundida com aprovação."

  QA_006:
    name: "Reprocessamento de job"
    expected: "Não ocorre duplicidade de efeitos de negócio."

  QA_007:
    name: "Agendamento autorizado"
    expected: "Agendamento vinculado corretamente ao contexto de autorização."

  QA_008:
    name: "Execução de sessão"
    expected: "Uma execução individual é registrada."

  QA_009:
    name: "Faturamento por sessão"
    expected: "Cada sessão faturável gera item individual."

  QA_010:
    name: "Reapresentação"
    expected: "Item pode ser reapresentado sem recriar execução clínica."

  QA_011:
    name: "Reutilização de guia"
    expected: "Itens são adicionados conforme política vigente."

  QA_012:
    name: "Agrupamento de guias"
    expected: "Respeita a configuração vigente do convênio."

  QA_013:
    name: "Alteração de parâmetro"
    expected: "Registros históricos preservam a configuração aplicada."

  QA_014:
    name: "Protocolo de faturamento"
    expected: "Itens apresentados possuem rastreabilidade."

  QA_015:
    name: "Retorno e glosa"
    expected: "Retorno é associado ao item correto, preservando histórico."

  QA_016:
    name: "Integridade de relacionamentos"
    expected: "Não são criados registros órfãos ou vínculos inválidos."

  QA_017:
    name: "Compatibilidade do Worker"
    expected: "Jobs antigos e operações existentes continuam funcionando."

  QA_018:
    name: "Parâmetros inválidos"
    expected: "Validação controlada, sem execução indevida."

  QA_019:
    name: "Dados históricos"
    expected: "Alterações não corrompem nem sobrescrevem dados anteriores."

  QA_020:
    name: "Permissões"
    expected: "Usuários acessam somente dados e operações autorizados."

# ============================================================
# 16. DEFINITION OF READY E DEFINITION OF DONE
# ============================================================

definition_of_ready:
  - "Problema identificado e reproduzível."
  - "Evidência técnica disponível."
  - "Regra de negócio identificada."
  - "Componentes afetados identificados."
  - "Dependências mapeadas."
  - "Solução proposta."
  - "Riscos avaliados."
  - "Critérios de aceite definidos."

definition_of_done:
  - "Implementação concluída."
  - "Migration versionada, quando necessária."
  - "Testes automatizados executados."
  - "Testes de regressão aprovados."
  - "Integridade dos dados validada."
  - "Compatibilidade dos jobs validada, quando aplicável."
  - "Frontend validado, quando aplicável."
  - "Logs sem exposição de dados sensíveis."
  - "Documentação atualizada."
  - "Rollback documentado."
  - "Alteração aprovada."

# ============================================================
# 17. GOVERNANÇA E TOMADA DE DECISÃO
# ============================================================

governance:
  roles:
    product_owner:
      responsibility:
        - "Validar regras de negócio."
        - "Priorizar funcionalidades."
        - "Aprovar mudanças de escopo."
        - "Validar critérios de aceite."

    tech_lead:
      responsibility:
        - "Validar arquitetura."
        - "Avaliar impacto técnico."
        - "Revisar migrations."
        - "Definir estratégia de implementação."
        - "Garantir qualidade técnica."

    developer:
      responsibility:
        - "Executar tarefas aprovadas."
        - "Documentar alterações."
        - "Criar testes."
        - "Informar riscos e impedimentos."

    qa:
      responsibility:
        - "Validar cenários."
        - "Executar regressão."
        - "Registrar evidências."
        - "Validar critérios de aceite."

  decision_rules:
    - >
      Nenhuma alteração deve ser realizada apenas porque parece arquiteturalmente
      mais elegante.
    - >
      A necessidade funcional deve justificar a alteração.
    - >
      Alterações no worker devem possuir justificativa específica e impacto documentado.
    - >
      A prioridade é resolver problemas reais no public sem comprometer
      o funcionamento dos processos de integração.
    - >
      Decisões que impliquem mudança de comportamento devem ser submetidas
      à aprovação do responsável pelo produto.

# ============================================================
# 18. FORMATO OBRIGATÓRIO DOS RELATÓRIOS
# ============================================================

report_format:
  sections:
    - "1. Resumo executivo"
    - "2. Situação atual"
    - "3. Evidências encontradas"
    - "4. Problemas identificados"
    - "5. Impacto funcional"
    - "6. Impacto técnico"
    - "7. Tabelas e componentes envolvidos"
    - "8. Solução recomendada"
    - "9. Alterações necessárias no public"
    - "10. Alterações necessárias no worker"
    - "11. Alterações no backend/backend_worker"
    - "12. Alterações no frontend"
    - "13. Migrations propostas"
    - "14. Testes necessários"
    - "15. Riscos e rollback"
    - "16. Pendências e decisões necessárias"

  evidence_requirements:
    - "Diferenciar fato confirmado de hipótese."
    - "Informar arquivos e funções envolvidos."
    - "Informar tabelas e colunas afetadas."
    - "Informar migrations relacionadas."
    - "Não inventar nomes de arquivos, funções ou campos."
    - "Não declarar uma correção concluída sem teste ou evidência."

# ============================================================
# 19. INSTRUÇÕES FINAIS PARA A EQUIPE
# ============================================================

final_instructions:

  first_action: >
    Iniciar pela fase F0 — Discovery. Antes de escrever migrations ou modificar
    código, compreender o fluxo atual, as estruturas do banco, as regras
    implementadas e os contratos de integração.

  mandatory_priorities:
    1: "Concentrar a evolução no schema public."
    2: "Preservar a estrutura e o funcionamento atual do worker."
    3: "Realizar somente intervenções pontuais no worker quando necessárias."
    4: "Adequar parâmetros e payloads dos jobs conforme necessidade comprovada."
    5: "Garantir consistência entre banco, backend, backend_worker e frontend."
    6: "Preservar dados históricos e compatibilidade operacional."

  prohibited_assumptions:
    - "Não presumir que tabelas homônimas em public e worker são duplicadas."
    - "Não presumir que o job representa a solicitação de negócio."
    - "Não presumir que job concluído representa autorização aprovada."
    - "Não presumir que toda inconsistência exige nova tabela."
    - "Não presumir que toda coluna textual precisa ser substituída."
    - "Não presumir que uma FK deve ser removida por razões arquiteturais."
    - "Não presumir que parâmetros novos são necessários sem inspecionar os atuais."
    - "Não presumir que migrations observadas representam todo o histórico."

  implementation_strategy: >
    Adotar evolução incremental, priorizando correções de maior impacto
    funcional e estrutural no public. As intervenções no worker devem ser
    mínimas, justificadas e limitadas ao suporte necessário para a execução
    correta dos jobs.

  initial_deliverable: >
    Apresentar o diagnóstico F0 com inventário, fluxo atual, gaps priorizados,
    dependências relevantes, riscos e proposta de execução. Não iniciar
    alterações no banco ou refatorações antes da aprovação desse diagnóstico.

  final_message_to_team: >
    O objetivo não é reconstruir a plataforma nem promover uma reestruturação
    arquitetural ampla. O objetivo é tornar o FYORGYN mais consistente,
    confiável e escalável, evoluindo principalmente o schema public e
    preservando o funcionamento do Worker. Cada alteração deve resolver
    um problema identificado, respeitar as regras de negócio e manter
    a integridade dos dados e dos processos existentes.
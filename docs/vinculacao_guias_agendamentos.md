# Regras de Negócio: Vinculação de Guias e Agendamentos

Este documento descreve detalhadamente o fluxo de banco de dados e backend para a vinculação automática de **Guias Autorizadas (BaseGuia)** aos **Agendamentos** dos pacientes. O processo é primariamente gerido por **Triggers no Banco de Dados (PostgreSQL)** para garantir consistência e performance em tempo real, independentemente da origem do dado (robôs de raspagem, importação manual ou API).

## 1. Fluxo de Entrada de Dados (Guias)
Quando uma Guia entra no sistema (seja importada pelos robôs OP ou cadastrada manualmente), ela é salva na tabela `base_guias`. Dependendo do convênio, algumas lógicas prévias ocorrem:
- **IPASGO (Convênio 6):** Uma trigger intercepta a criação e busca a carteirinha baseada no `codigo_beneficiario` (matrícula) para preencher o `carteirinha_id` automaticamente.
- **Terapia (Procedimento):** Se o nome da terapia estiver ausente, uma trigger busca o nome na tabela `procedimentos` a partir do `codigo_terapia`.

## 2. A Mágica de Vinculação: `trg_z_vincula_guia_a_agendamento`
Toda vez que uma guia sofre `INSERT` ou `UPDATE` na tabela `base_guias`, a trigger principal de vinculação é acionada (`func_vincula_guia_a_agendamento`).

### Condições de Disparo
A vinculação só prossegue se:
1. O **Saldo** da guia for maior que zero (`saldo > 0`).
2. O Status da Guia **não for** 'Cancelada' nem 'Negada'.
3. O `id_paciente` (dono da carteirinha atrelada à Guia) for devidamente identificado.

### Busca de Agendamentos (Match)
Se a guia for válida, a trigger vasculha a tabela `agendamentos` procurando sessões "órfãs" (sem guia) que pertençam a esta guia. Os critérios de match exatos são:
- `numero_guia IS NULL` (A sessão não pode já ter uma guia associada).
- `id_paciente` igual ao paciente da carteirinha da Guia.
- `id_convenio` igual ao convênio da Guia.
- `cod_procedimento_aut` igual ao `codigo_terapia` da Guia (ou seja, a guia cobre a terapia agendada).
- `Status` **diferente** de `Falta` ou `Cancelado` (Agendamentos perdidos não consomem guia).
- A data da sessão (`data`) deve estar entre a `data_autorizacao` e a `validade` da Guia.

### Restrição de Prestador — regra Multiprestador (migration 0100, 2026-08-15)
Além dos critérios acima, a trigger aplica a restrição de `cod_prestador` conforme a flag **`convenios.guias_multiprestador`** (migration 0096):

- **`guias_multiprestador = TRUE`** (ex.: Unimed Goiânia, id 3): **sem restrição** — o saldo da guia é compartilhado entre prestadores com vínculo de carteirinha (comportamento histórico das Unimeds).
- **`guias_multiprestador = FALSE`** (IPASGO e demais): a vinculação só ocorre se o agendamento for do **mesmo `user_id`** OU tiver o **mesmo `cod_prestador`** da guia. Prevalece o `cod_prestador` de origem da guia — o saldo **não** é compartilhado com outros prestadores, mesmo havendo relação carteirinha/`user_id`.
- Convenio ausente na tabela → tratado como restritivo (`FALSE`).

> Histórico: antes da 0100 esta restrição era hardcoded por `id_convenio = 6` (IPASGO). A generalização por flag permite ligar/desligar o compartilhamento por convênio no painel (Gestão de Convênios → "Guias Multiprestador"), sem alterar trigger.

### Ordem de Consumo de Saldo
A ordem com que as guias engolem as sessões difere por convênio:
- **Regra Exceção - Unimed Goiânia (3) e Anápolis (2):** 
  Os agendamentos são vinculados do **mais recente para o mais antigo** (`ORDER BY data DESC`). Isso ocorre porque as guias da Unimed sofrem renovação contínua e as mais recentes têm prioridade no "casamento" para garantir faturamento de lote assertivo.
- **Regra Padrão (Demais convênios):** 
  Os agendamentos são consumidos do **mais antigo para o mais recente** (`ORDER BY data ASC`), seguindo uma linha temporal normal (FIFO).

### Consumo do Saldo (Atualização Física)
Enquanto houver saldo na guia, o loop:
1. Atualiza o agendamento (`UPDATE agendamentos SET numero_guia = [número]`).
2. Desconta o saldo da guia.

**Diferença Crucial de Atualização de Saldo:**
- **Unimed (2 e 3):** O saldo da guia `base_guias.saldo` **NÃO** é descontado fisicamente no banco de dados. A Unimed é a fonte da verdade para o saldo. O robô atualiza o saldo lendo direto do portal, então o banco de dados local não pode interferir para não haver dessincronização.
- **Demais Convênios:** O saldo da guia é fisicamente decrementado (`NEW.saldo := v_saldo`), servindo como contabilidade local real.

---

## 3. Comportamento do Backend (`routes/agendamentos.py`)
No backend, o código simplesmente devolve os agendamentos já vinculados pelo banco de dados. Quando um agendamento novo é criado pela UI da plataforma, o fluxo é:
1. O backend insere na tabela `agendamentos`.
2. O Postgre detecta o novo agendamento, mas a trigger de vinculação atua no *update* da Guia. 
3. *Observação:* Existe uma trigger simétrica (`func_busca_guia_agendamento` originada em `0033_agendamentos_busca_guia.sql`) que faz o processo inverso: se o agendamento for inserido na tabela, ele procura em `base_guias` se há uma guia com saldo disponível para ele cobrir.

## Resumo Arquitetural
A responsabilidade primária de casar o Agendamento à Guia não está no Python (Backend), e sim na camada do banco de dados (PostgreSQL Triggers). Isso previne *race conditions* (quando o robô e o usuário operam ao mesmo tempo) e garante que o faturamento sempre encontre as regras invioláveis sem gargalos de performance.

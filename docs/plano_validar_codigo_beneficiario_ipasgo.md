# OP20 — Validar e Extrair `CodigoBeneficiario` (IPASGO)

## Objetivo
Validar todas as carteirinhas de cada usuário (`user_id`) vinculadas ao convênio **IPASGO (`id_convenio = 6`)**, extraindo o valor exato de `CodigoBeneficiario` (ex.: `"040473-0"`, tamanho variável, preservando hífen e zeros à esquerda) na tela `/GuiasTISS/LocalizarProcedimentos` e atualizando `carteirinhas.codigo_beneficiario` com auditoria e detecção de duplicados por tenant.

## Fluxo Técnico no Worker (`op20_validar_codigo_beneficiario.py`)
1. **Sessão OP0 + Bootstrap OP11**:
   - Reutiliza a sessão autenticada da `op0_login`.
   - Navega para `https://novowebplanipasgo.facilinformatica.com.br/GuiasTISS/LocalizarProcedimentos` e fecha modais/notificações via `_close_notification_robust`.
   - Injeta interceptador em `XMLHttpRequest` e `window.fetch` para capturar o payload de `POST /LocalizarProcedimentos/Localizar`.
2. **Extração em 3 Camadas (L1 + L2 + L3)**:
   - **L1**: `<input class="small inputSelectize selectized" value="040473-0">`
   - **L2**: `<div class="itemSelected" data-value="040473-0" title="(667372070) HEITOR SOUZA LYRA NASC: 22/05/2020">`
   - **Desempate de Múltiplas Opções**: Quando o Selectize abre `.selectize-dropdown-content .option[data-value]`, compara o número entre parênteses `(<carteirinha>)` e o nome do beneficiário com a carteirinha e paciente enviados pelo Hub, selecionando a opção correspondente.
   - **L3 (Payload `Pesquisar`)**: Ao acionar `#localizar-procedimentos-btn`, captura `"CodigoBeneficiario"` diretamente do corpo JSON enviado em `POST /LocalizarProcedimentos/Localizar`.

## Isolamento Multi-Tenant (`user_id`)
- **Criação (`criar_jobs_validacao_codigo_beneficiario`)**: Filtra estritamente `Carteirinha.user_id == current_user.id` e `Carteirinha.id_convenio == 6`, dividindo em chunks de até 100 carteirinhas por job.
- **Consumo (`consumir_resultado_op20`)**: Verifica que cada `carteirinha_id` pertence ao `job.user_id` antes de atualizar `carteirinhas.codigo_beneficiario` e gravar em `public.carteirinha_codigo_benef_auditoria`.
- **Duplicados (`listar_duplicados_codigo_beneficiario`)**: Agrupa `codigo_beneficiario` exclusivamente dentro do mesmo `user_id`.

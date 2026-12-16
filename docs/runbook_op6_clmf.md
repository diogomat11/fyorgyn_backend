# Runbook — OP6 Atualizar RC (Convênio 101 / ABA_CLMF)

> Manual operacional para disparar, monitorar e troubleshootear a OP6 `op6_atualizar_rc`
> do convênio ABA_CLMF (101). Esta OP grava o Relatório Clínico Mensal (RC) e baixa o PDF
> no portal `https://app.abalarissamartinsferreira.com.br`.
>
> Réplica do scraper `clmf_hub_basic/worker/Worker/clmf_scraper.py` (rotina `clmf_atualizar_rc`),
> adaptada ao padrão `BaseScraper`/`AbaClmfScraper` do Agenda_hub_MultiConv.

---

## 1. Disparo Manual

### 1.1 Via API (endpoint do Hub)
```bash
curl -X POST http://localhost:8000/api/jobs/ \
  -H "Authorization: Bearer <TOKEN>" \
  -H "Content-Type: application/json" \
  -d '{
    "type": "single",
    "id_convenio": 101,
    "rotina": "op6_atualizar_rc",
    "carteirinha_ids": [],
    "params": {
      "id_paciente": 12345,
      "id_profissional": 678,
      "AbrevEsp": "PSI",
      "id_especialidade": 12,
      "data_RC": "28/07/2026",
      "caminho_pasta": "/var/data/rc_pdfs",
      "nome_padrao": "RC-12345-PSI-2026-07.pdf",
      "paciente": "NOME DO PACIENTE (opcional, fallback)"
    }
  }'
```

**Params obrigatórios** (validados pelo worker):

| Param | Tipo | Formato | Observação |
|---|---|---|---|
| `id_paciente` | int\|str | ID interno do portal | Navega para `/prontuarios/prontuario/{id}` |
| `id_profissional` | int\|str | ID do profissional logado | Vai no payload AJAX como `user_id` |
| `AbrevEsp` | str | "PSI", "FONO", "TO", etc. | Abreviação da especialidade |
| `id_especialidade` | int\|str | ID da especialidade | Vai no payload AJAX como `ipasgo_profissional_atendimento` |
| `data_RC` | str | `dd/MM/yyyy` | Convertida para `yyyy-MM-dd` no POST |
| `caminho_pasta` | str | path absoluto | Pasta de destino do PDF (criada se não existir) |
| `nome_padrao` | str | nome do arquivo | Ex: `RC-{id}-{AbrevEsp}-{ano}-{mes}.pdf` |

### 1.2 Pré-requisitos
- Credenciais ABA_CLMF configuradas em `public.user_convenios` para o `user_id` + `id_convenio=101` (campos `login` + `senha_criptografada`).
- Conexão de rede do worker ao portal `app.abalarissamartinsferreira.com.br`.
- Permissão de escrita em `caminho_pasta` no filesystem do worker.

---

## 2. Monitoramento

### 2.1 Status do Job
```sql
SELECT id, rotina, status, attempts, error_message, created_at, updated_at
FROM worker.jobs
WHERE id_convenio = 101 AND rotina = 'op6_atualizar_rc'
ORDER BY created_at DESC
LIMIT 10;
```

### 2.2 Resultado devolvido pelo worker
```sql
SELECT id, result_data
FROM worker.jobs
WHERE id_convenio = 101 AND rotina = 'op6_atualizar_rc' AND status = 'success'
ORDER BY updated_at DESC LIMIT 5;
```
Shape esperado do `result_data`:
```json
{
  "status": "success",
  "op": "op6_atualizar_rc",
  "id_convenio": 101,
  "paciente": "...",
  "id_paciente": "...",
  "data_RC": "2026-07-28",
  "pdf_caminho": "/var/data/rc_pdfs/RC-12345-PSI-2026-07.pdf",
  "pdf_nome": "RC-12345-PSI-2026-07.pdf"
}
```

### 2.3 Logs
```sql
SELECT created_at, level, message
FROM worker.logs
WHERE job_id = <job_id>
ORDER BY created_at;
```

---

## 3. Troubleshooting por Código de Erro

O worker retorna `{"status": "error", "code": "<CODE>", "message": "..."}`. Cada `code` indica uma falha específica:

### `WIPEOUT_BLOCK`
**Sintoma:** *"Justificativa e Evolução estão VAZIAS no portal. Abortando POST para não sobrescrever com vazio."*

**Causa:** Proteção anti-wipeout. O portal está com ambos os campos (`ipasgo_justificativa_periodo_tratamento` e `ipasgo_evolucao_paciente`) vazios para o paciente/período. O POST AJAX gravar RC com conteúdo vazio apagaria dados válidos.

**Ação:**
1. Acesse o prontuário do paciente no portal manualmente e confirme se os campos estão realmente vazios.
2. Se sim, preencha justificativa e evolução manualmente no portal e refaça o disparo da OP6.
3. **NUNCA** desabilite a proteção em produção sem revisão do PO — risco real de perda de dados clínicos.

### `AJAX_FAIL`
**Sintoma:** *"Falha no POST AJAX do RC: ..."*

**Causa:** O POST para `/_ajax/RelatorioMensalIpasgo.ajax.php` (`callback_action=gravar`) falhou (rede, sessão expirada, payload malformado).

**Ação:**
1. Verifique se a sessão do portal ainda está ativa (cookies no `scraper.session`).
2. Confirme que `id_paciente`, `id_profissional`, `id_especialidade` são válidos no portal.
3. Veja o log de DEBUG `[POST gravar RC] data=...` para inspecionar o payload enviado.

### `PDF_NOT_GENERATED`
**Sintoma:** *"Resposta sem 'caminho': ..."* ou *"Falha ao gerar o PDF no servidor: ..."*

**Causa:** O POST `gerarRelatorio` retornou JSON sem a chave `caminho`, ou ocorreu erro HTTP.

**Ação:**
1. Verifique o log `-> AJAX gerar PDF response: ...` para ver a resposta bruta do portal.
2. Confirme que o `ipasgo_id` extraído do DOM é correto (log `-> ipasgo_id extraído: ...`).
3. Tente gerar o PDF manualmente no portal para o mesmo paciente/período.

### `DOWNLOAD_FAIL`
**Sintoma:** *"Falha ao baixar PDF ({url}): ..."*

**Causa:** O PDF foi gerado no servidor, mas o GET da URL falhou (404, timeout, permissão).

**Ação:**
1. Confirme que `caminho_pasta` existe e tem permissão de escrita.
2. A URL do PDF no log (`-> PDF URL retornada pelo backend: ...`) deve ser acessível via browser autenticado.
3. Verifique se o encoding de espaços (`%20`) na URL está correto.

### `INVALID_DATE`
**Sintoma:** *"Formato de data_RC invalido: {valor} (esperado dd/MM/yyyy)"*

**Causa:** O param `data_RC` não casou com `dd/MM/yyyy` (ex: "2026-07-28", "28-07-2026", "28/7/26").

**Ação:** Reenvie o job com `data_RC` no formato exato `dd/MM/yyyy` (ex: `"28/07/2026"`).

### `EXTRACT_FAIL`
**Sintoma:** *"Params obrigatorios ausentes na OP6: [...]"* ou *"Erro ao extrair dados do prontuario: ..."*

**Causa (params):** Faltou algum dos 7 params obrigatórios na criação do job.
**Causa (extração):** Timeout ou exceção ao ler o DOM do prontuário (página não carregou, layout mudou, paciente inexistente).

**Ação:**
- Params: complete o payload e reenvie.
- Extração: acesse o prontuário manualmente e confirme que os seletores XPath ainda batem (ver `op6_atualizar_rc.py` e `config/constants.py` para os seletores). Se o layout do portal mudou, atualize os seletores.

---

## 4. Smoke Test Regressivo

Após qualquer modificação no scraper ABA_CLMF ou no `guias_sync_service`, executar manualmente:

1. **OP0 (login)**: disparar job `op0_login` para convênio 101 e confirmar sessão capturada.
2. **OP1 (importar agendamentos)**: criar job `op1_importar_agendamentos` e confirmar upsert em `public.agendamentos`.
3. **OP2 (consultar carteirinha)**: criar job `op2_consultar_carteirinha` e confirmar criação de `public.carteirinhas`.
4. **OP3/OP4/OP5**: confirmar atualização de `Agendamento.Status` (Confirmado/Falta/A Confirmar).
5. **OP6 (atualizar RC)**: disparar conforme Seção 1 deste runbook.

Se qualquer OP falhar, **reverter** a modificação antes de prosseguir.

---

## 5. Referências

- **Plano de implantação:** `Prompts_implantacoes/Contextos/2026_07_28_Plano_OP5_CLMF_Valida_Prestador.md`
- **Origem (réplica):** `clmf_hub_basic/worker/Worker/clmf_scraper.py:166-462`
- **Especificação YAML (valida_prestador):** `Local_worker/docs/valida_prestador_replication_prompt.yaml`
- **Fluxos do sistema:** `fluxos.md` (Seção 5)
- **Código da OP6:** `Local_worker/Worker/101-aba_clmf/op/op6_atualizar_rc.py`
- **Constantes:** `Local_worker/Worker/101-aba_clmf/config/constants.py`
- **Consumo no Hub:** `backend/services/guias_sync_service.py` (braço `id_convenio == 101`, rotina `op6`)

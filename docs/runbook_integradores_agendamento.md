# Runbook — Integradores tipo Agendamento (estratégia + vínculo + catálogo canônico)

> Data: 2026-08-25 · Refere: `docs/plano_integradores_agendamento.md` (implementado)
> Componentes: `backend` (hub), `backend_worker`, `Local_worker`, `frontend`

## 1. Visão operacional

| Conceito | Onde | Regra |
|---|---|---|
| Integrador tipo `agendamento` | `worker.integradores.tipo_operacao` | Hoje: 100 Evoluir, 101 ABA CLMF |
| Vínculo User↔Integrador | `public.user_integradores` (id no **espaço W** = `worker.integradores`) | Sem vínculo → 403 nas OPs de portal; admin bypass; sub-usuário herda do gestor |
| Catálogo canônico | `worker.integrador_operacoes.operacao_canonica` (espelho em `public`) | OP canônica ativa = exposta; ausente/inativa → 403 no hub e 422 no backend_worker |
| Mapeamento convênio→integrador | `public.convenios.id_integrador` (1:N) | Ex.: convenio 21 → integrador 3; nunca hardcode em código novo |

## 2. Como habilitar um cliente (tenant) em um integrador

1. Admin → **Clientes** (`/clientes`, `Usuarios.jsx`) → editar usuário gestor → marcar o(s) integrador(es) → salvar (grava `user_integradores`).
2. O tenant precisa de credenciais do portal: **Credenciais Portais** (`user_convenios` do convênio canônico — 101 CLMF / 100 Evoluir).
3. Frontend atualiza o gating no próximo login (ou recarrega `/integradores/meus`).

Desabilitar = desmarcar o vínculo (403 imediato nas OPs) ou desativar o integrador no painel **Gestão de Integradores** (afeta todos os tenants).

## 3. Como ativar/desativar uma OP por integrador

- Admin → **Gestão de Integradores** → aba Operações → alternar `ativo` da rotina. Sem deploy.
- Rotina com `operacao_canonica` preenchida = OP de domínio exposta (botões/endpoints). Sem canônica = rotina interna (não aparece).
- Para criar uma nova exposição canônica: `UPDATE worker.integrador_operacoes SET operacao_canonica='<nome>' WHERE id_integrador=<W> AND rotina='<rotina>';` + espelhar em `public.integrador_operacoes` (mesma condição por `id_convenio`).

## 4. Diagnóstico rápido (3 erros mais comuns)

| Sintoma | Causa provável | Verificação |
|---|---|---|
| 403 "Integrador X não habilitado para este usuário." | Tenant sem vínculo em `user_integradores` | `SELECT * FROM user_integradores WHERE user_id=<tenant>;` (id no espaço W) |
| 403 "Operação não suportada pelo integrador X." | OP canônica ausente/inativa no catálogo do integrador | `SELECT rotina, operacao_canonica, ativo FROM worker.integrador_operacoes WHERE id_integrador=<W>;` |
| 422 no backend_worker "Rotina 'opX' não registrada/ativa..." | Job criado direto no backend_worker com rotina fora do catálogo | `GET {BACKEND_WORKER_URL}/api/v1/integradores/operacoes?id_integrador=<W>` |

Ferramentas de auditoria: `backend/scripts/audit_integrador_ids.py` (espaços de ID/vínculos) e `GET /api/integradores/meus` (capabilities do tenant logado).

## 5. OPs da agenda do Evoluir (onda 2 — IMPLANTADA)

`sincronizar_agendamentos` (OP9), `confirmar_agendamento` (OP10, `remover=true` desfaz), `registrar_falta` (OP11, motivo via de-para `motivo_falta`) e `remover_falta` (OP12) implantadas — plano/decisões: `plano_evoluir_implantacao_ops.md`. Ativa/desativa por OP no catálogo (`Gestão de Integradores` ou `seed_op1x_evoluir.py --ativar`); desativar a linha desliga a OP sem deploy. Falta sem vínculo de motivo → 422 orientado.

## 6. Rollback

- Migrations 0102/0103 são aditivas: rollback = `ALTER TABLE ... DROP COLUMN operacao_canonica` + `DELETE FROM user_integradores WHERE (criados pelo backfill)` (ids: user 1→101, user 14→100).
- Código: reverts por fase são independentes (rotas/strategy/worker/frontend). A 0102 (realinhamento de `public.integradores`) NÃO precisa ser revertida para o código legado funcionar — os ids reais coincidem com os valores que o runtime já usava.

# Baseline do schema local (Docker) — padronização TISS

> Gerado na E2/E2.2/E2.2b do plano (2026-12-13). Banco: `fyorgyn_db_local`
> (PostgreSQL 17.12 + pg_cron, `127.0.0.1:5433`, volume `fyorgyn_db_local_data`).
> **Resultado central: schemas `public` e `worker` do banco local são IDÊNTICOS
> aos de produção** (dif semântico de catálogo vazio, exceto as divergências
> aceitas listadas abaixo), e as migrations novas (`0043`, `0073b`, `0077b`,
> `0084b`, `0100b`, `0124`) foram **validadas como no-op sobre cópia real do
> schema de produção** (`validate_noop_prod_copy.py`: pg_dump antes/depois
> byte-idêntico).

## Como o baseline foi construído

1. **Stubs de ambiente** (`backend/scripts/local_db/00_supabase_stubs.sql`): roles
   `anon`/`authenticated`/`service_role`, schemas `auth`/`storage` mínimos,
   `storage.buckets`, extensões `pgcrypto`/`uuid-ossp`. O `pg_cron` (exigido pela
   migration `0012`) vem da imagem (`Dockerfile.db-local`, repositório PGDG).
2. **Cadeia de migrations 0001→0123** via runner
   `backend/scripts/local_db/apply_all_migrations.py` (ordem lexical, transação
   por arquivo, registro em `public.migrations_log`, para no 1º erro).
3. **6 lacunas de cadeia reconstruídas** (evidência em cada cabeçalho):
   | Arquivo | Fecha a lacuna | Evidência-chave |
   |---|---|---|
   | `0043_base_guias_status_guia.sql` | `base_guias.status_guia` (S1), `public.logs` legada (S2), `base_guias.data_solicitacao` (S3) | 0044/0058/0068 usam os objetos e nenhuma migration os criava; existem em prod por ALTER manual/create_all |
   | `0073b_worker_convenio_aba_clmf.sql` | `worker.convenios(101)` (ABA CLMF) | 0074/0079 inserem OPs com FK; 0072 não povoa o 101 no worker |
   | `0077b_anchor_users_unidades.sql` | `users(14)`, `users(15)` | 0078 semeia `unidades` para esses users (existentes em prod só via app) |
   | `0084b_anchor_convenio_evoluir.sql` | `convenios(100)` (Evoluir) | 0085 semeia `integradores` com FK; convênio criado via app em prod |
   | `0100b_anchor_relatorios_clinicos.sql` | `public.relatorios_clinicos` (14 colunas) | 0101 faz ALTER na tabela; em prod ela nasceu do `create_all` do ORM |
   | `0124_reconcilia_drift_producao.sql` | reconciliação do drift do diff | ver abaixo |
   Correção adicional: BOM UTF-8 removido de `0101` (rejeitado pelo parser SQL).
4. **0124 — reconciliação de drift** (cada statement é no-op sobre prod):
   colunas presentes em prod e ausentes no local (`carteirinhas.cid`,
   `faturamento_lotes.cod_procedimento_fat`, `lotes_agendamento.id_lote_convenio`+FK,
   `protocolo_lotes.convenio`, `relatorios_medicos_extracao.carga_nutricao/data_relatorio`,
   `user_convenios.worker_id_convenio`, `worker.worker_api_keys.servers/priority_rules/tipo_operacao`);
   ~30 índices `ix_*`/`uq_*` (artefatos `create_all`); 6 índices `idx_*` do local
   ausentes em prod (removidos); nomes de constraints `uq_corpo_clinico_*`
   (renomeados de nomes auto-gerados); unicidade de `detalheId` como índice
   `ix_faturamento_lotes_detalheId` (como em prod) em vez de constraint;
   corpos das funções `func_agendamento_acorda_guia`,
   `func_vincula_carteirinha_a_guias_orfas_ipasgo`,
   `func_vincula_guia_a_carteirinha_ipasgo` **byte-exatos do catálogo de
   produção** (arquivos foram editados após o apply; o comportamento real de
   prod prevalece); trigger `trg_agendamento_acorda_guia`; defaults/nullability/
   tipos divergentes normalizados para os valores de prod.
5. **Validação do no-op (E2.2b)**: `pg_dump --schema-only` (public+worker) de
   produção restaurado em banco efêmero; `0043`+`0124` aplicadas; pg_dump
   antes/depois **byte-idêntico** (filtrados apenas os tokens aleatórios
   `\restrict`/`\unrestrict` do próprio pg_dump 17).

## Novidades E5 (0125–0129) — aplicadas localmente, pendentes de E9 na produção

A E5 criou localmente (ver `plano_implantacao_TISS.md` §5/E5 e cabeçalhos das migrations):
tabelas `config_tiss_convenio`, `tabela38_glosas`, `cbo_ocupacoes`, `solicitacao_pedidos`,
`autorizacoes`, `guias`; view `execucoes_por_guia`; colunas `solicitacoes.origem/pedido_id/autorizacao_id`,
`base_guias.autorizacao_id/guia_documento_id`, `faturamento_lotes.guia_documento_id`,
`justificativas_glosa.codigo_tabela38`, `carteirinhas.cns/validade_carteirinha`; CHECKs de
cronologia NOT VALID; FKs de `procedimentos` normalizadas à forma de produção (0129 — removeu
os 2 itens da whitelist abaixo).
O `diff_schema_local_prod.py` carrega esses objetos nos conjuntos `E5_*` (exibidos como
"novidades E5, pendentes E9"): **quando a E9 aplicá-los em produção, os conjuntos devem ser
esvaziados** e o diff volta a exigir identidade total. Whitelist permanente atual: 2 colunas
`justificativas_glosa.created_at/updated_at` + legados de `worker.integradores`.

## Divergências aceitas (whitelist do `diff_schema_local_prod.py`)

Motivo comum: **N2 proíbe `DROP TABLE/COLUMN`** — sem risco para análise/import (E3/E4):

| Item | Divergência | Justificativa |
|---|---|---|
| `public.justificativas_glosa.created_at/updated_at` | só existem no local (migration 0114 atual no disco; tabela de prod nasceu do ORM sem essas colunas) | Nullable, sem default; inócuas para import/análise; drop proibido pela N2 |
| `worker.integradores.id` + `convenios_id_seq` + PK em `id` | local: PK `convenios_pkey ON (id)` (legado 0072→0086); prod: PK `ON (id_integrador)` | `UNIQUE(id_integrador)` existe nos dois lados (chave de negócio); coluna/sequence legadas inertes; rebuild da PK exigiria DROP COLUMN (N2) |

*(FKs de `procedimentos` saíram desta lista na E5: a 0129 normalizou o local à forma de produção — plain FK — e os 2 itens foram removidos da whitelist do diff.)*

## Diferenças de ambiente (fora do escopo do diff, por design)

* Extensões: `pgcrypto`/`uuid-ossp` instalam em `public` no local (stub) e no
  schema `extensions` no Supabase — funções de extensão são filtradas do diff.
* `auth`/`storage`/`extensions`/`cron` não são comparados (stubs locais;
  objetos próprios do Supabase).
* Função `0124` é a última migration; pg_cron schedules da `0012` são
  **removidos** no banco local (ambiente de análise estático; produção intocada).

## Ferramentas (backend/scripts/local_db/)

| Script | Papel |
|---|---|
| `gerar_env_local.py` | gera `.env_local` de cada repo (banco/Redis/storage locais) |
| `apply_all_migrations.py` | aplica a cadeia + stubs; remove pg_cron schedules |
| `diff_schema_local_prod.py` | diff semântico local×prod com whitelist documentada |
| `validate_noop_prod_copy.py` | prova no-op de 0043/0124 sobre cópia do schema de prod |
| `consulta_prod_readonly.py` | consultas read-only de evidência (migrations_log, catálogos) |
| `gerar_historico_migrations.py` | gera `historico_migrations.md` (arquivo × git × prod × local) |

## Rollback do ambiente local

```bash
docker compose -f docker-compose.db-local.yml down -v   # apaga banco e volume
python backend/scripts/local_db/apply_all_migrations.py # reconstroi do zero
```

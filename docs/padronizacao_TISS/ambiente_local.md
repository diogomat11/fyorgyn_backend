# Ambiente local Docker — padronização TISS (E0–E1)

> Como subir e usar o ambiente local isolado de produção. Detalhes de schema em
> `baseline_schema_local.md`; histórico de migrations em `historico_migrations.md`.

## Componentes

| Serviço | Onde | Porta | Observações |
|---|---|---|---|
| PostgreSQL 17.12 + pg_cron | `docker-compose.db-local.yml` → container `fyorgyn_db_local` | `127.0.0.1:5433` | imagem `fyorgyn-db-local:17-pgcron` (build local); volume nomeado `fyorgyn_db_local_data` |
| Redis (cache do hub) | `docker-compose.yml` (já existente) | `6379` | usado pelo backend local via `REDIS_URL=` vazia + `REDIS_HOST=localhost` |

## 1. Subir o banco

```bash
docker compose -f docker-compose.db-local.yml up -d      # build inclui pg_cron
docker compose -f docker-compose.yml up -d               # Redis local (opcional p/ cache)
```

Senha do banco local: definida via `LOCAL_DB_PASSWORD`
(default do compose local — valor não documentado neste arquivo; o compose e o
gerador de `.env_local` usam a mesma).

## 2. Gerar/atualizar os `.env_local` (E0)

```bash
python backend/scripts/local_db/gerar_env_local.py [--force] [--repo backend|backend_worker|Local_worker]
```

Cada `.env_local` é cópia fiel do `.env` de produção trocando SÓ o entorno
local: banco → `localhost:5433`; backend: `REDIS_URL=` vazia (fallback
`localhost:6379` do `cache.py`) e `USE_SUPABASE_STORAGE=false` (anexos de teste
em disco); `backend_worker`: `API_PORT=8001`; `Local_worker`:
`BACKEND_API_URL=http://localhost:8000/api` (hub local, não o Render).
Segredos (inclusive `FERNET_SECRET`, igual ao de prod) são copiados como estão
e **nunca impressos** (N5). `.env_local` está no `.gitignore` dos 3 repos.

## 3. Rodar serviços com o ambiente local

Todo serviço lê o env via `ENV_FILE` (novo, default `.env` → produção intacta):

```bash
# backend (hub) — porta 8000
ENV_FILE=.env_local uvicorn main:app --port 8000      # (dentro de backend/)
# backend_worker (bridge de jobs) — porta 8001
ENV_FILE=.env_local uvicorn main:app --port 8001      # (dentro de backend_worker/)
# Local_worker — dispatcher/GUI local
ENV_FILE=.env_local python gui.py                     # (dentro de Local_worker/)
```

> **Nota operacional (2026-12-13):** a GUI do Local_worker **supervisiona os workers** — ao gerenciar
> as portas 9000–9006 ela encerra qualquer `server.py` avulso dessas portas (`kill_process_by_port`)
> e recria os próprios filhos via multiprocessing, que **herdam o `ENV_FILE` do gui.py**. Portanto,
> em modo local basta subir `gui.py` com `ENV_FILE=.env_local` e usar o botão Start da GUI —
> NÃO suba `Worker/server.py` manualmente (a GUI o derrubará e recriará).
> Verificação de isolamento (QA_ENV_01): `netstat -ano | grep ESTABLISHED | grep ":6543"` deve
> retornar **vazio** e as conexões devem apontar `127.0.0.1:5433` (banco) e `[::1]:6379` (Redis local).

Ajustes de código feitos na E0 (todos compatíveis com produção):
* `database.py` (backend, backend_worker, Local_worker/Worker): carregam
  `ENV_FILE` (default `.env`) e `sslmode=prefer` quando o host é
  `localhost/127.0.0.1` (banco Docker não tem SSL; produção segue `require`).
* `Local_worker/gui.py` e `Worker/{1-bradesco,6-ipasgo,9-amil,102-caesan}/config/settings.py`:
  respeitam `ENV_FILE`.

## 4. Aplicar migrations / reconstruir o banco

```bash
python backend/scripts/local_db/apply_all_migrations.py           # stubs + 0001→0124
python backend/scripts/local_db/diff_schema_local_prod.py        # diff × produção (read-only)
python backend/scripts/local_db/validate_noop_prod_copy.py       # no-op de 0043/0124
```

Rollback total: `docker compose -f docker-compose.db-local.yml down -v`.

## Isolamento garantido (E0.1 / QA_ENV_01)

| Vetor de escrita em prod | Como foi neutralizado |
|---|---|
| Pooler Supabase | `.env_local` aponta para `localhost:5433`; runner e scripts abortam se `DATABASE_URL` não é localhost |
| Upstash Redis | `REDIS_URL=` vazia → fallback `localhost:6379` |
| Bucket Supabase Storage | `USE_SUPABASE_STORAGE=false` (decisão PO rev. 5) |
| Webhook do worker → Render | `Local_worker/.env_local` → `BACKEND_API_URL=http://localhost:8000/api` |
| Hub → backend_worker de prod | `BACKEND_WORKER_URL` default já é `http://localhost:8001` |
| Jobs pendentes importados | bloqueados na carga da E3 (status→`cancelled`, motivo `BLOQUEADO_IMPORT_LOCAL`) |
| pg_cron local | schedules da 0012 removidos após o runner (banco de análise estático) |

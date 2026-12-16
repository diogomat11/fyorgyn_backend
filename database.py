import os
import re
import socket
import threading
import time
from urllib.parse import urlsplit
from sqlalchemy import create_engine, event
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import sessionmaker
from dotenv import load_dotenv

# ENV_FILE permite alternar o arquivo de configuração (ex.: .env_local apontando
# para o banco Docker local) sem alterar o comportamento padrão de produção.
load_dotenv(os.path.join(os.path.dirname(__file__), os.getenv('ENV_FILE', '.env')))

# Handle Supabase Pooler usually requiring transaction mode or specific port
# The .env has keys like SUPABASE_DB_HOST, etc.
# Or we can construct from standard postgres connection string.
# Using the .env values if available, or falling back to a constructed string.

DB_USER = os.getenv("SUPABASE_DB_USER", "postgres")
DB_PASSWORD = os.getenv("SUPABASE_PASSWORD", "")
DB_HOST = os.getenv("SUPABASE_DB_HOST", "db.ourddwzetcbdjnbvamgj.supabase.co")
DB_PORT = os.getenv("SUPABASE_DB_PORT", "5432")
DB_NAME = os.getenv("SUPABASE_DB_NAME", "postgres")

from sqlalchemy.pool import QueuePool

# Prefer DATABASE_URL when explicitly set. A reescrita de porta 5432→6543 só
# se aplica ao POOLER (modo transação): URLs diretos (db.<ref>.supabase.co:5432)
# devem ser honrados como estão — reescrever a porta de um host direto apontava
# para um endpoint inexistente.
_DATABASE_URL_ENV = os.getenv("DATABASE_URL", "").strip()
if _DATABASE_URL_ENV:
    if "pooler.supabase.com" in _DATABASE_URL_ENV:
        SQLALCHEMY_DATABASE_URL = _DATABASE_URL_ENV.replace(":5432", ":6543")
    else:
        SQLALCHEMY_DATABASE_URL = _DATABASE_URL_ENV
elif DB_HOST and "supabase.co" in DB_HOST and DB_PASSWORD:
    SQLALCHEMY_DATABASE_URL = f"postgresql://postgres:{DB_PASSWORD}@{DB_HOST}:5432/{DB_NAME}"
else:
    SQLALCHEMY_DATABASE_URL = f"postgresql://{DB_USER}:{DB_PASSWORD}@{DB_HOST}:{DB_PORT}/{DB_NAME}"

# ── Resolver do host do banco em camadas ─────────────────────────────────────
# O host direto do Supabase é IPv6-only (não existe registro A) e o resolver
# do Windows desta máquina falha intermitentemente (getaddrinfo 11001/11004)
# mesmo com o DNS respondendo — cada falha devolvia 500 em TODOS os endpoints
# (get_current_user → db.query) e derrubava jobs do worker com erro vazio.
# Camadas: 1) getaddrinfo (resolver SO, quando saudável); 2) dnspython
# consultando 8.8.8.8/1.1.1.1 direto (bypassa o resolver do SO); 3) último IP
# válido em cache ("last known good", mesmo expirado).
_IPS_CACHE = {"ips": None, "expires": 0.0}
_IP_TTL = 300.0
_DNS_PUBLICOS = ("8.8.8.8", "1.1.1.1", "8.8.4.4")
_IP_TURNO = {"i": 0}
_CACHE_LOCK = threading.Lock()

# Circuit breaker para quedas de rede/DNS: evita que dezenas de threads fiquem
# presas em loops de DNS+connect_timeout e esgotem o threadpool do FastAPI.
# Cooldown curto (5s) permite retomada automática logo após a internet voltar.
_CB_LOCK = threading.Lock()
_CB_COOLDOWN_S = 5.0
_CB_STATE = {"open_until": 0.0, "last_dispose": 0.0, "last_error": ""}


def _resolver_todos(hostname):
    """Todos os IPs do host (A records; AAAA só se não houver A). O DNS do
    pooler do Supabase retorna múltiplos IPs e nem todos respondem — fixar
    um único IP fazia threads caírem no IP morto e queimarem connect_timeout
    x3 (~30s) por tentativa, esgotando o pool (estouro de 2026-11-06)."""
    try:
        infos = socket.getaddrinfo(hostname, None)
    except Exception:
        return []
    v4 = sorted(set(i[4][0] for i in infos if i[0] == socket.AF_INET))
    if v4:
        return v4
    return sorted(set(i[4][0] for i in infos if i[0] == socket.AF_INET6))


def _dns_direto(hostname):
    """Consulta DNS pública direto por UDP (dnspython), bypassando o resolver
    do sistema operacional. Retorna todos os registros encontrados."""
    try:
        import dns.resolver
        r = dns.resolver.Resolver(configure=False)
        r.nameservers = list(_DNS_PUBLICOS)
        r.lifetime = 3
        for tipo in ("A", "AAAA"):
            try:
                resp = r.resolve(hostname, tipo)
                if resp:
                    return sorted(set(str(x) for x in resp))
            except Exception:
                continue
    except Exception:
        pass
    return []


def _hosts_do_banco() -> list:
    """IPs candidatos do host do banco, com cache, rotação e fallback em camadas.
    Thread-safe: evita corrida entre threads ao ler/atualizar _IPS_CACHE."""
    now = time.time()
    with _CACHE_LOCK:
        cached_ips = _IPS_CACHE["ips"]
        if cached_ips and now < _IPS_CACHE["expires"]:
            i = _IP_TURNO["i"] = (_IP_TURNO["i"] + 1) % len(cached_ips)
            return cached_ips[i:] + cached_ips[:i]

    ips = _resolver_todos(_HOST_DB) or _dns_direto(_HOST_DB)
    with _CACHE_LOCK:
        if ips:
            _IPS_CACHE["ips"] = ips
            _IPS_CACHE["expires"] = time.time() + _IP_TTL
        elif _IPS_CACHE["ips"]:
            # Nada resolveu agora: usa os últimos IPs conhecidos mesmo expirados —
            # conectar num IP velho tem chance de funcionar; falhar tem certeza.
            ips = _IPS_CACHE["ips"]
        else:
            raise OSError(f"DNS indisponível: impossível resolver {_HOST_DB}")
        i = _IP_TURNO["i"] = (_IP_TURNO["i"] + 1) % len(ips)
        return ips[i:] + ips[:i]


_parsed_url = urlsplit(SQLALCHEMY_DATABASE_URL)
_HOST_DB = _parsed_url.hostname or DB_HOST
_DB_PORT_NUM = _parsed_url.port or 5432
_DB_USER_URL = _parsed_url.username or DB_USER
_DB_PASS_URL = _parsed_url.password or DB_PASSWORD
_DB_NAME_URL = (_parsed_url.path or "/postgres").lstrip("/") or "postgres"

import psycopg2

# Banco local (Docker, sem SSL) falharia com sslmode=require; 'prefer' tenta SSL
# e cai para conexão plana quando o servidor não suporta. Produção segue 'require'.
_SSLMODE = "prefer" if (_HOST_DB or "") in ("localhost", "127.0.0.1", "::1") else "require"

_PS2_KW = {
    "sslmode": _SSLMODE,
    "prepare_threshold": None,
    "keepalives": 1,
    "keepalives_idle": 10,
    "keepalives_interval": 5,
    "keepalives_count": 3,
    "connect_timeout": 5,
    # Lock-wait no índice único de base_guias derrubava threads presas por
    # tempo indeterminado e esgotava o threadpool (503 de 2026-09-02): com
    # lock_timeout o runner falha rápido e o job vai para quarentena em
    # segundos em vez de congelar o backend.
    "options": "-c lock_timeout=5000 -c idle_in_transaction_session_timeout=15000",
}


def _dispose_pool_seguro():
    """Descarta conexões ociosas antigas (meio-abertas) sem derrubar as que
    estão em uso em outras threads, evitando tempestade de dispose."""
    now = time.monotonic()
    with _CB_LOCK:
        if now - _CB_STATE["last_dispose"] < 2.0:
            return
        _CB_STATE["last_dispose"] = now
    try:
        if "engine" in globals() and engine is not None:
            engine.dispose(close=False)
    except Exception:
        pass


def _abrir_circuito(motivo: str = ""):
    now = time.monotonic()
    with _CB_LOCK:
        _CB_STATE["open_until"] = now + _CB_COOLDOWN_S
        if motivo:
            _CB_STATE["last_error"] = motivo
    _dispose_pool_seguro()


def _fechar_circuito():
    with _CB_LOCK:
        _CB_STATE["open_until"] = 0.0
        _CB_STATE["last_error"] = ""


def _criar_conexao():
    """Creator do pool: conecta por IP tentando os candidatos em até 2 rodadas
    com circuit breaker curto (5s) para não travar threads após queda de rede."""
    with _CB_LOCK:
        open_until = _CB_STATE["open_until"]
        last_error = _CB_STATE["last_error"]
    if time.monotonic() < open_until:
        detalhe = f"; último erro: {last_error}" if last_error else ""
        raise OSError(f"Circuito aberto para o banco {_HOST_DB}:{_DB_PORT_NUM} (aguardando recuperação{detalhe})")

    ultimo = None
    dns_err = None
    for tentativa in range(2):
        try:
            ips = _hosts_do_banco()
        except OSError as exc:
            dns_err = exc
            break
        for host_ip in ips:
            try:
                conn = psycopg2.connect(
                    host=host_ip,
                    port=_DB_PORT_NUM,
                    dbname=_DB_NAME_URL,
                    user=_DB_USER_URL,
                    password=_DB_PASS_URL,
                    **_PS2_KW,
                )
                _fechar_circuito()
                return conn
            except psycopg2.OperationalError as exc:
                ultimo = exc
        # Todos os IPs desta tentativa falharam: invalida cache para re-resolver
        with _CACHE_LOCK:
            _IPS_CACHE["ips"] = None
            _IPS_CACHE["expires"] = 0.0
        if tentativa == 0:
            time.sleep(0.3)

    err_final = ultimo or dns_err or OSError(f"Falha ao conectar ao banco {_HOST_DB}:{_DB_PORT_NUM}")
    _abrir_circuito(str(err_final).strip().splitlines()[0][:200])
    raise err_final


engine = create_engine(
    "postgresql://",  # apenas seleção de dialect; conexão real via creator
    creator=_criar_conexao,
    use_native_hstore=False,
    # Pool limitado com pre_ping substitui o NullPool: NullPool abria conexão
    # nova (TCP+SSL) por request — na rede degradada cada handshake era uma
    # chance a mais de "SSL connection has been closed unexpectedly", além do
    # custo de ~600ms por request. O pool reutiliza conexões saudáveis e o
    # pre_ping descarta as mortas antes de usar.
    poolclass=QueuePool,
    pool_size=15,
    max_overflow=25,
    pool_timeout=30,
    pool_recycle=300,
    pool_pre_ping=True,
)


@event.listens_for(engine, "handle_error")
def _on_db_error(exception_context):
    """Em queda de conexão já aberta, descarta as demais conexões ociosas
    (sockets meio-abertos) do pool sem abrir o circuit breaker para permitir
    retry imediato em quedas pontuais de SSL."""
    if getattr(exception_context, "is_disconnect", False):
        _dispose_pool_seguro()

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

Base = declarative_base()

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

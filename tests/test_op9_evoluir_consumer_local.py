"""QA-E03 (plano_evoluir_implantacao_ops.md §5/§6) — wrapper pytest do teste do
consumer da OP9 contra o banco LOCAL.

O teste real vive em tests/op9_evoluir_consumer_local.py (o original do scratch,
verbatim; fora do padrão test_* do pytest de propósito — `scripts/` é gitignored)
e roda como SUBPROCESSO com ENV_FILE=.env_local — assim não vaza ENV nem conexões
para o resto da suíte pytest. Pula se o banco LOCAL (SUPABASE_DB_HOST do
.env_local não for localhost) ou se ele não estiver no ar.
"""
import os
import socket
import subprocess
import sys

import pytest

BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(BACKEND, "tests", "op9_evoluir_consumer_local.py")


def _env_local(nome, default=None):
    """Lê UMA chave do .env_local sem carregar segredo no processo de teste."""
    with open(os.path.join(BACKEND, ".env_local"), encoding="utf-8") as fh:
        for linha in fh:
            if linha.startswith(nome + "="):
                valor = linha.split("=", 1)[1].strip()
                return valor or default
    return default


# Prefixos de configuração que NÃO podem vazar para o subprocesso: outro teste da
# suíte pode ter setado os.environ (dotenv não sobrescreve env existente) e o
# .env_local do script deixaria de valer → o guard "só banco LOCAL" dispararia.
_PREFIXOS_CONF = ("ENV_FILE", "DATABASE_URL", "SQLALCHEMY", "SUPABASE", "REDIS",
                  "FERNET", "HUB_", "API_PORT", "API_TOKEN", "USE_SUPABASE", "GEMINI")


def _env_limpo():
    return {k: v for k, v in os.environ.items()
            if not k.upper().startswith(_PREFIXOS_CONF)}


def _banco_local_disponivel() -> bool:
    host = _env_local("SUPABASE_DB_HOST")
    if host not in ("localhost", "127.0.0.1"):
        return False
    porta = int(_env_local("SUPABASE_DB_PORT", "5433") or 5433)
    try:
        with socket.create_connection(("127.0.0.1", porta), timeout=1.0):
            return True
    except OSError:
        return False


@pytest.mark.skipif(not _banco_local_disponivel(),
                    reason="banco LOCAL (127.0.0.1:5433) não configurado ou não está no ar")
def test_op9_evoluir_consumer_local():
    r = subprocess.run([sys.executable, SCRIPT], cwd=BACKEND, env=_env_limpo(),
                       capture_output=True, text=True, timeout=600)
    assert r.returncode == 0, (
        f"consumer com falhas ({r.returncode}):\n"
        f"{r.stdout[-4000:]}\n--- stderr ---\n{r.stderr[-2000:]}"
    )

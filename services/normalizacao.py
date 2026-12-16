"""Normalização canônica de texto para matching de entidades.

Fonte única do padrão (upper + NFD strip accents + colapso de espaços + trim),
antes duplicado em guias_sync_service, routes/jobs e amil_faturamento_service.
Plano: docs/plano_estrategia_mapeamento_integracoes.md §5.2.
"""
import re
import unicodedata

_WS_RE = re.compile(r"\s+")


def normalizar_texto(valor) -> str:
    """Upper + remoção de acentos (NFD) + colapso de espaços + trim."""
    if not valor:
        return ""
    s = unicodedata.normalize("NFD", str(valor))
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    return _WS_RE.sub(" ", s).strip().upper()


def normalizar_digits(valor) -> str:
    """Somente dígitos (CPF/documentos) — usado no cascade de profissionais."""
    if not valor:
        return ""
    return "".join(ch for ch in str(valor) if ch.isdigit())

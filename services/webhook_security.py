"""HMAC do canal worker→hub (Fase 3, D9 — webhooks antes sem autenticação).

Endpoints cobertos: /api/jobs/webhook, /api/jobs/{id}/result, /{id}/result/partial,
webhook goiania OP4 e o fallback global.

Esquema (mesma convenção do Local_worker/Worker/hub_sign.py):
  X-Hub-Signature-256: sha256=<hex(hmac_sha256(secret, raw_body))>
  X-Hub-Timestamp: unix segundos (janela ±HUB_WEBHOOK_MAX_SKEW_S, default 300)

Rollout compat (D11 espírito): se HUB_WEBHOOK_HMAC_SECRET não estiver configurado
no hub, a verificação fica DESLIGADA (aceita não-assinado) e avisa 1x — deploy do
código nos dois lados primeiro, depois o MESMO secret nos dois .env liga o
enforcement automaticamente.
"""
import hashlib
import hmac
import os
import time

from fastapi import HTTPException, Request

HEADER_SIG = "X-Hub-Signature-256"
HEADER_TS = "X-Hub-Timestamp"

_warned = False


def secret_configurado() -> bool:
    return bool(os.getenv("HUB_WEBHOOK_HMAC_SECRET", "").strip())


def verificar_assinatura(body: bytes, signature_header, timestamp_header) -> None:
    """401 quando o secret está configurado e a assinatura/timestamp não bate."""
    global _warned
    secret = os.getenv("HUB_WEBHOOK_HMAC_SECRET", "").strip()
    if not secret:
        if not _warned:
            print("[HUB-WEBHOOK] HMAC DESLIGADO — HUB_WEBHOOK_HMAC_SECRET ausente; "
                  "webhooks aceitam chamadas não-assinadas (modo compat).")
            _warned = True
        return
    if not timestamp_header or not signature_header:
        raise HTTPException(status_code=401,
                            detail="Assinatura HMAC obrigatória (X-Hub-Signature-256/X-Hub-Timestamp).")
    try:
        ts = int(str(timestamp_header))
    except (TypeError, ValueError):
        raise HTTPException(status_code=401, detail="X-Hub-Timestamp inválido.")
    skew = int(os.getenv("HUB_WEBHOOK_MAX_SKEW_S", "300") or 300)
    if abs(time.time() - ts) > skew:
        raise HTTPException(status_code=401, detail="Timestamp fora da janela permitida (possível replay).")
    expected = "sha256=" + hmac.new(secret.encode(), body or b"", hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, str(signature_header)):
        raise HTTPException(status_code=401, detail="Assinatura HMAC inválida.")


async def verificar_hmac_hub(request: Request) -> None:
    """Dependency dos endpoints worker→hub: lê o body bruto e verifica a assinatura.

    Lê request.body() antes do parsing dos params Body(...) (FastAPI cacheia)."""
    body = await request.body()
    verificar_assinatura(body, request.headers.get(HEADER_SIG), request.headers.get(HEADER_TS))


def assinar_body(body: bytes, secret: str = None) -> dict:
    """Assina um payload com a mesma convenção (usado em testes/documentação)."""
    secret = (secret or os.getenv("HUB_WEBHOOK_HMAC_SECRET", "")).strip()
    ts = str(int(time.time()))
    sig = "sha256=" + hmac.new(secret.encode(), body or b"", hashlib.sha256).hexdigest()
    return {HEADER_SIG: sig, HEADER_TS: ts}

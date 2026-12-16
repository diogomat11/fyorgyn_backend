"""
solicitacao_externa_service.py — Cadeia TISS idempotente para guias externas (plano E6.1).

Garante, para uma guia autorizada capturada do portal (sem solicitação da
plataforma), a cadeia completa do pipeline canônico (§0.2 do plano):

    solicitacao_pedidos (header do pedido)
        └─ autorizacoes (header, inclusive NEGADA — aqui: AUTORIZADA/PARCIAL)
    base_guias.autorizacao_id / guia_documento_id  (âncoras nas linhas)
    guias (documento TISS por senha×convênio)
    solicitacoes (linha por procedimento, origem=EXTERNA_PORTAL) — só quando
        NÃO existe solicitação da plataforma para a guia (QA_IPASGO_EXT_03).

Idempotência (QA_IPASGO_EXT_01/02): todas as âncoras são get-or-create por
chave de negócio (senha×convênio, guia×convênio, pedido×guia) — reprocessar
o mesmo job/sync não duplica nada.

Integração: chamado por `guias_sync_service.bulk_upsert_guias_from_json`
(após o upsert de cada guia autorizada, antes do commit) e pelo backfill
dedicado (`scripts/backfill_cadeia_externa.py`). Falha em UMA guia não derruba
o job (savepoint por guia + log) — padrão do projeto para metadados.
"""
import logging
from datetime import datetime, timezone

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from models import (
    AutorizacaoHeader,
    BaseGuia,
    GuiaDocumento,
    Solicitacao,
    SolicitacaoPedido,
)

logger = logging.getLogger(__name__)

# Status da autorização-header conforme CHECK da migration 0128
ST_AUTORIZADA = "AUTORIZADA"
ST_PARCIAL = "PARCIAL"


def datas_saneadas_val(dsol, daut):
    """data_solicitacao com cronologia válida para o CHECK 0127 (aut >= sol).

    Evidência F0/D3: o sync do portal grava o dia da CAPTURA como solicitação —
    28/42 itens do job 31718 (2026-12-13) vieram com sol > aut e o consumo foi
    quarentenado por chk_base_guias_cronologia. Regra: sol := min(sol, aut).
    """
    if dsol and daut and daut < dsol:
        return daut
    return dsol


def _datas_saneadas(guia: BaseGuia) -> tuple:
    """(data_solicitacao, data_autorizacao) com cronologia válida.

    Evidência F0/D3: 3.260 guias IPASGO têm data_solicitacao = data_autorizacao
    + 1 dia (o sync do portal grava o dia da CAPTURA como solicitação). O CHECK
    chk_solicitacoes_cronologia (0127, NOT VALID — valida linhas NOVAS) rejeita
    propagar essa inversão: a cadeia nova nasce com data_solicitacao :=
    min(data_solicitacao, data_autorizacao) — no caso típico, a própria data de
    autorização. base_guias histórica é saneada na E8/E9 (VALIDATE).
    """
    return datas_saneadas_val(guia.data_solicitacao, guia.data_autorizacao), guia.data_autorizacao


def _status_autorizacao(guia: BaseGuia) -> str:
    """AUTORIZADA; PARCIAL quando a operadora concedeu menos que o solicitado."""
    solicitada = guia.qtde_solicitada or 0
    autorizada = guia.sessoes_autorizadas or 0
    if solicitada and autorizada and autorizada < solicitada:
        return ST_PARCIAL
    return ST_AUTORIZADA


def _garantir_documento(db: Session, guia: BaseGuia) -> GuiaDocumento:
    """Header `guias` — âncora por senha×convênio (fallback: guia operadora)."""
    doc = None
    if guia.senha:
        doc = (
            db.query(GuiaDocumento)
            .filter(GuiaDocumento.id_convenio == guia.id_convenio,
                    GuiaDocumento.senha == guia.senha)
            .first()
        )
    if doc is None and guia.guia:
        doc = (
            db.query(GuiaDocumento)
            .filter(GuiaDocumento.id_convenio == guia.id_convenio,
                    GuiaDocumento.guia_operadora == guia.guia)
            .first()
        )
    if doc is None:
        doc = GuiaDocumento(
            user_id=guia.user_id,
            id_convenio=guia.id_convenio,
            senha=guia.senha,
            guia_operadora=guia.guia,
            guia_prestador=guia.guia_prestador,
            data_emissao=guia.data_autorizacao,
        )
        db.add(doc)
        db.flush()
    elif not doc.guia_prestador and guia.guia_prestador:
        doc.guia_prestador = guia.guia_prestador
    return doc


def _garantir_pedido(db: Session, guia: BaseGuia, origem: str) -> SolicitacaoPedido:
    """Header `solicitacao_pedidos` — 1 por guia operadora×convênio."""
    pedido = (
        db.query(SolicitacaoPedido)
        .filter(SolicitacaoPedido.id_convenio == guia.id_convenio,
                SolicitacaoPedido.guia_operadora == guia.guia)
        .first()
    )
    if pedido is None:
        dsol, daut = _datas_saneadas(guia)
        pedido = SolicitacaoPedido(
            user_id=guia.user_id,
            id_convenio=guia.id_convenio,
            guia_operadora=guia.guia,
            guia_prestador=guia.guia_prestador,
            senha=guia.senha,
            data_pedido=dsol or daut,
            data_resposta=daut,
            status=_status_autorizacao(guia),
            origem=origem,
        )
        db.add(pedido)
        db.flush()
    return pedido


def _garantir_autorizacao(db: Session, guia: BaseGuia, pedido: SolicitacaoPedido) -> AutorizacaoHeader:
    """Header `autorizacoes` — 1:0..1 por pedido (uq por pedido)."""
    aut = None
    if pedido.id:
        aut = (
            db.query(AutorizacaoHeader)
            .filter(AutorizacaoHeader.pedido_id == pedido.id)
            .first()
        )
    if aut is None and guia.senha:
        aut = (
            db.query(AutorizacaoHeader)
            .filter(AutorizacaoHeader.id_convenio == guia.id_convenio,
                    AutorizacaoHeader.senha == guia.senha)
            .first()
        )
    if aut is None:
        aut = AutorizacaoHeader(
            pedido_id=pedido.id,
            user_id=guia.user_id,
            id_convenio=guia.id_convenio,
            senha=guia.senha,
            guia_operadora=guia.guia,
            guia_prestador=guia.guia_prestador,
            data_autorizacao=guia.data_autorizacao,
            validade=guia.validade,
            status=_status_autorizacao(guia),
        )
        db.add(aut)
        db.flush()
    elif not aut.pedido_id:
        aut.pedido_id = pedido.id
    return aut


def _garantir_solicitacao_externa(db: Session, guia: BaseGuia, pedido, autorizacao) -> Solicitacao | None:
    """Linha `solicitacoes` (item) com origem=EXTERNA_PORTAL — apenas quando a
    guia NÃO tem solicitação da plataforma (QA_IPASGO_EXT_03: nunca duplicar a
    solicitação original; nesse caso apenas vincula as âncoras)."""
    sol = (
        db.query(Solicitacao)
        .filter(Solicitacao.guia == guia.guia,
                Solicitacao.id_convenio == guia.id_convenio,
                Solicitacao.codigo_terapia == guia.codigo_terapia,
                Solicitacao.user_id == guia.user_id)
        .first()
    )
    if sol is not None:
        # Solicitação da plataforma: só completa as âncoras (não cria outra)
        alterado = False
        if not sol.pedido_id:
            sol.pedido_id = pedido.id
            alterado = True
        if not sol.autorizacao_id:
            sol.autorizacao_id = autorizacao.id
            alterado = True
        if sol.origem in (None, "PLATAFORMA") and sol.job_id is None:
            # linha criada pelo sync sem job (marcada EXTERNA_PORTAL na 0125)
            sol.origem = "EXTERNA_PORTAL"
            alterado = True
        elif sol.origem == "PLATAFORMA" and sol.job_id is not None and pedido.origem != "PLATAFORMA":
            # QA_IPASGO_EXT_03: solicitação nascida na plataforma mantém pedido como PLATAFORMA
            pedido.origem = "PLATAFORMA"
        # Saneamento pontual (mesma evidência D3): o CHECK NOT VALID valida
        # QUALQUER UPDATE da linha — linhas legadas com data_solicitacao >
        # data_autorizacao precisam ser saneadas para o vínculo passar.
        dsol = _datas_saneadas(sol)[0]
        if sol.data_solicitacao != dsol:
            sol.data_solicitacao = dsol
            alterado = True
        if alterado:
            sol.updated_at = datetime.now(timezone.utc)
        return sol

    sol = Solicitacao(
        user_id=guia.user_id,
        carteirinha_id=guia.carteirinha_id,
        id_convenio=guia.id_convenio,
        guia=guia.guia,
        guia_prestador=guia.guia_prestador,
        codigo_terapia=guia.codigo_terapia,
        nome_terapia=guia.nome_terapia,
        qtde_solicitada=guia.qtde_solicitada,
        sessoes_autorizadas=guia.sessoes_autorizadas,
        data_solicitacao=_datas_saneadas(guia)[0],
        data_autorizacao=guia.data_autorizacao,
        senha=guia.senha,
        validade=guia.validade,
        status_solicitacao=guia.status_guia or "Autorizado",
        origem="EXTERNA_PORTAL",
        base_guia_id=guia.id,
        pedido_id=pedido.id,
        autorizacao_id=autorizacao.id,
    )
    db.add(sol)
    db.flush()
    return sol


def garantir_cadeia_tiss(db: Session, guia: BaseGuia, origem: str = "EXTERNA_PORTAL") -> dict:
    """Garante a cadeia TISS completa para uma guia autorizada. Idempotente.

    Retorna {documento_id, pedido_id, autorizacao_id, solicitacao_id, criada}.
    Nunca levanta: erro em uma guia é logado e devolve {} (o job segue).
    """
    resultado: dict = {}
    try:
        nested = db.begin_nested()
        try:
            documento = _garantir_documento(db, guia)
            pedido = _garantir_pedido(db, guia, origem)
            autorizacao = _garantir_autorizacao(db, guia, pedido)
            solicitacao = _garantir_solicitacao_externa(db, guia, pedido, autorizacao)

            # âncoras na linha de base_guias
            if guia.autorizacao_id is None or guia.guia_documento_id is None:
                # CHECK NOT VALID (0127) valida QUALQUER UPDATE da linha: guias
                # legadas com data_solicitacao > data_autorizacao (captura do
                # portal — F0/D3) precisam ser saneadas no MESMO UPDATE, senão o
                # vínculo das âncoras viola chk_base_guias_cronologia.
                dsol = _datas_saneadas(guia)[0]
                if guia.data_solicitacao != dsol:
                    guia.data_solicitacao = dsol
                guia.autorizacao_id = autorizacao.id
                guia.guia_documento_id = documento.id
            # espelha a senha no pedido quando veio preenchida depois
            if pedido.senha is None and guia.senha:
                pedido.senha = guia.senha

            nested.commit()
            resultado = {
                "documento_id": documento.id,
                "pedido_id": pedido.id,
                "autorizacao_id": autorizacao.id,
                "solicitacao_id": solicitacao.id if solicitacao else None,
                "criada": True,
            }
        except IntegrityError:
            # corrida/estado inesperado: desfaz só esta guia (savepoint)
            nested.rollback()
            logger.warning(
                "[TISS_EXTERNA] integrity ao garantir cadeia da guia %s (conv %s): pulada",
                guia.guia, guia.id_convenio,
            )
    except Exception as exc:  # noqa: BLE001 — metadado nunca derruba o job
        logger.warning(
            "[TISS_EXTERNA] erro ao garantir cadeia da guia %s (conv %s): %s",
            guia.guia, guia.id_convenio, exc,
        )
    return resultado

"""
xml_tiss_service.py — Geração de XML TISS por adapter de versão (plano E6.4).

O adapter é escolhido pela versão vigente em `config_tiss_convenio` (0125):
    3.05.00 → gerador validado contra XSD oficial (lote 94651, 100% OK),
              reaproveitado de scripts/gerar_xml_tiss_lote.py (única fonte — DRY)
    4.03.00 → estrutural: exige centro de custo e CNPJ alfanumérico; implementado
              quando um convênio real exigir (não há XSD 4.03.00 local para
              validar; registrar o XSD oficial da ANS antes de ativar).

Fluxo: validar_lote_tiss() (checklist) → gerar() (XML) → validar_xsd() (quando
houver XSD local da versão). O registro ANS sai do banco (convenios.registro_ans,
backfilled 424188 p/ IPASGO); CNES de user_convenios.cnes ou parâmetro.
"""
import importlib.util
import logging
import os
from pathlib import Path

from sqlalchemy.orm import Session

from services.validacoes_pre_faturamento import validar_lote_tiss, versao_tiss_vigente

logger = logging.getLogger(__name__)

_BACKEND = Path(__file__).resolve().parents[1]
_SCRIPT = _BACKEND / "scripts" / "gerar_xml_tiss_lote.py"

# XSDs oficiais disponíveis localmente (env, pasta do repo ou espelho FacTiss)
_ADAPTERS_SUPORTADOS = {"3.05.00"}


def _resolver_xsd_305() -> str | None:
    candidatos = [
        os.getenv("TISS_XSD_3_05_00", "").strip(),
        str(_BACKEND / "resources" / "xsd" / "V3_05_00" / "tissV3_05_00.xsd"),
        r"C:\dev\Facil.Saude.FacTiss\bin\Resources\V3_05_00\tissV3_05_00.xsd",
    ]
    for p in candidatos:
        if not p:
            continue
        try:
            if os.path.isfile(p):
                with open(p, "rb") as fh:
                    fh.read(64)
                return p
        except OSError:
            continue
    return None


def _carregar_gerador():
    """Importa scripts/gerar_xml_tiss_lote.py como módulo (fonte única do XML)."""
    spec = importlib.util.spec_from_file_location("gerar_xml_tiss_lote", _SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def registro_ans_do_convenio(db: Session, id_convenio: int, fallback: str) -> str:
    from sqlalchemy import text
    ra = db.execute(text("SELECT COALESCE(registro_ans, '') FROM convenios WHERE id_convenio = :c"),
                    {"c": id_convenio}).scalar()
    return ra or fallback


def cnes_do_prestador(db: Session, user_id: int | None, id_convenio: int, param: str | None) -> str:
    from sqlalchemy import text
    if param:
        return param
    if user_id:
        c = db.execute(text("SELECT COALESCE(cnes, '') FROM user_convenios "
                            "WHERE user_id = :u AND id_convenio = :c"),
                       {"u": user_id, "c": id_convenio}).scalar()
        if c:
            return c
    return "0000000"  # placeholder (validação V3 sinaliza)


def gerar_xml_lote_tiss(db: Session, numero_lote: int, id_convenio: int = 6,
                        cnes: str | None = None, outdir: str | None = None,
                        ignorar_validacoes: bool = False) -> dict:
    """Gera o XML TISS do lote conforme a versão vigente do convênio.

    Retorna {apto, validacoes, arquivos:[{arquivo, guias, valor, hash, xsd_ok}]},
    ou {apto: False, validacoes} quando o checklist reprova (a menos que
    ignorar_validacoes=True — geração de diagnóstico).
    """
    # 1) checklist pré-lote
    chk = validar_lote_tiss(db, numero_lote, id_convenio, cnes=cnes)
    if not chk["apto"] and not ignorar_validacoes:
        return chk

    # 2) versão vigente
    cfg = chk.get("config_tiss") or versao_tiss_vigente(db, id_convenio)
    versao = (cfg or {}).get("versao_tiss") or "3.05.00"
    if versao not in _ADAPTERS_SUPORTADOS:
        return {**chk, "apto": False, "erro": (
            f"Versão TISS {versao} sem adapter/XSD local. Implemente o adapter e "
            "registre o XSD oficial da ANS antes de gerar.")}

    # 3) dados do lote/prestador (mesma query de conexão do gerador)
    from sqlalchemy import text
    lote = db.execute(text("SELECT id_lote, cod_prestador, user_id FROM lotes_convenio "
                           "WHERE numero_lote = :n AND id_convenio = :c"),
                      {"n": numero_lote, "c": id_convenio}).mappings().first()
    if not lote:
        return {**chk, "apto": False, "erro": f"Lote {numero_lote} não encontrado"}

    mod = _carregar_gerador()
    # registro ANS: banco primeiro (backfill), constante do gerador como fallback
    registro_ans = registro_ans_do_convenio(db, id_convenio, mod.REGISTRO_ANS_IPASGO)
    mod.REGISTRO_ANS_IPASGO = registro_ans
    cnes_efetivo = cnes_do_prestador(db, lote["user_id"], id_convenio, cnes)

    # 4) conectar e gerar com o módulo provado (psycopg2 direto — mesmo padrão do script)
    import psycopg2
    from dotenv import load_dotenv
    load_dotenv(_BACKEND / os.getenv("ENV_FILE", ".env"))
    url = os.getenv("DATABASE_URL", "")
    if "pooler.supabase.com" in url:
        url = url.replace(":5432", ":6543")
    elif "localhost" in url or "127.0.0.1" in url:
        url = url  # local: mantém (sslmode tratado abaixo)
    sslmode = "disable" if ("localhost" in url or "127.0.0.1" in url) else "require"
    conn = psycopg2.connect(url, sslmode=sslmode)
    try:
        dados = mod.carregar_dados(conn, numero_lote)
    finally:
        conn.close()

    from datetime import datetime
    out = outdir or str(_BACKEND / "exports")
    arquivos, stats = mod.gerar(dados, cnes_efetivo, out, datetime.now())

    xsd_path = _resolver_xsd_305()
    xsd_disponivel = xsd_path is not None
    if xsd_disponivel:
        mod.XSD_PATH = xsd_path
        try:
            resultado_xsd = mod.validar(arquivos)
        except OSError as exc:
            logger.warning("[XML_TISS] XSD inacessível em runtime (%s); validando XML bem-formado.", exc)
            xsd_disponivel = False

    if not xsd_disponivel:
        from lxml import etree
        resultado_xsd = []
        for caminho, *_ in arquivos:
            try:
                etree.parse(caminho)
                resultado_xsd.append((os.path.basename(caminho), None, []))
            except Exception as exc:  # noqa: BLE001
                resultado_xsd.append((os.path.basename(caminho), False, [str(exc)]))

    arquivos_out = []
    for (caminho, n_g, valor, hash_md5), (nome, ok, erros) in zip(arquivos, resultado_xsd):
        arquivos_out.append({
            "arquivo": os.path.basename(caminho), "guias": n_g,
            "valor": round(valor, 2), "hash_md5": hash_md5,
            "xsd_ok": ok, "xsd_disponivel": xsd_disponivel, "xsd_erros": erros[:3],
        })

    return {
        "apto": chk["apto"],
        "validacoes": chk["validacoes"],
        "resumo_validacoes": chk["resumo"],
        "registro_ans": registro_ans,
        "cnes": cnes_efetivo,
        "versao_tiss": versao,
        "xsd_disponivel": xsd_disponivel,
        "total_guias": stats["total_guias"],
        "total_itens": stats["total_itens"],
        "valor_total": round(stats["valor_total"], 2),
        "arquivos": arquivos_out,
    }

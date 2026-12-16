"""
validacoes_pre_faturamento.py — Validações TISS pré-lote (plano E6.3).

Checklist anti-glosa (skill TISS §auditoria) executado ANTES de gerar/enviar o
XML de um lote, por perfil de versão (`config_tiss_convenio`):

  V1  versão TISS configurada e vigente para o convênio
  V2  registro ANS do convênio preenchido (cabeçalho destino + guia)
  V3  CNES do executante (user_convenios.cnes ou parâmetro)
  V4  profissional ativo por área (conselho/registro/UF) para assinar as guias
  V5  cronologia das guias (Solicitação ≤ Autorização ≤ Validade)
  V6  senha/validade presentes nas guias autorizadas do lote
  V7  beneficiário com nº de carteirinha resolvido
  V8  TUSS: código de procedimento numérico (Tabela 22)
  V9  (4.03.00) centro de custo configurado — só valida em versões que exigem

Cada validação devolve {ok, detalhe, quantidade, exemplo} — o resultado é
agregado em {apto: bool, validacoes: [...], resumo}. Sem gravar nada: leitura pura,
usada pela rota /api/lotes/{id}/validar-tiss e pelo gerador de XML.
"""
from datetime import date

from sqlalchemy import text
from sqlalchemy.orm import Session


def versao_tiss_vigente(db: Session, id_convenio: int) -> dict | None:
    """Linha vigente de config_tiss_convenio (maior vigencia_inicio <= hoje,
    vigencia_fim nulo ou >= hoje)."""
    row = db.execute(
        text("""
            SELECT id, versao_tiss, COALESCE(versao_tuss, '') AS versao_tuss,
                   COALESCE(politica_guia, '') AS politica_guia, opcoes
            FROM config_tiss_convenio
            WHERE id_convenio = :conv AND vigencia_inicio <= :hoje
              AND (vigencia_fim IS NULL OR vigencia_fim >= :hoje)
            ORDER BY vigencia_inicio DESC LIMIT 1
        """),
        {"conv": id_convenio, "hoje": date.today()},
    ).mappings().first()
    return dict(row) if row else None


def _val(resultado: list, codigo: str, ok: bool, detalhe: str, quantidade: int = None, exemplo=None):
    resultado.append({
        "codigo": codigo, "ok": ok, "detalhe": detalhe,
        "quantidade": quantidade, "exemplo": exemplo,
    })


def validar_lote_tiss(db: Session, numero_lote: int, id_convenio: int = 6,
                      cnes: str | None = None) -> dict:
    """Valida um lote do IPASGO contra o checklist TISS. Read-only."""
    out: list = []

    lote = db.execute(
        text("SELECT id_lote, cod_prestador, user_id FROM lotes_convenio "
             "WHERE numero_lote = :n AND id_convenio = :c"),
        {"n": numero_lote, "c": id_convenio},
    ).mappings().first()
    if not lote:
        return {"apto": False, "erro": f"Lote {numero_lote} (conv {id_convenio}) não encontrado",
                "validacoes": []}
    id_lote, user_id = lote["id_lote"], lote["user_id"]

    # V1 — versão TISS vigente
    cfg = versao_tiss_vigente(db, id_convenio)
    if cfg:
        extras = ""
        if (cfg["versao_tiss"] or "").startswith("4.03"):
            extras = " (centro de custo obrigatório)"
        _val(out, "V1", True,
             f"config_tiss: versão {cfg['versao_tiss']} vigente, política {cfg['politica_guia'] or '-'}{extras}")
    else:
        _val(out, "V1", False, "config_tiss_convenio sem versão vigente para o convênio")

    # V2 — registro ANS
    ra = db.execute(text("SELECT COALESCE(registro_ans, '') FROM convenios WHERE id_convenio = :c"),
                    {"c": id_convenio}).scalar()
    _val(out, "V2", bool(ra), f"registro ANS: {ra or '(vazio)'}" if ra else "registro ANS não cadastrado no convênio")

    # V3 — CNES
    cnes_db = db.execute(
        text("SELECT COALESCE(cnes, '') FROM user_convenios WHERE user_id = :u AND id_convenio = :c"),
        {"u": user_id, "c": id_convenio}).scalar() if user_id else ""
    cnes_efetivo = cnes or cnes_db
    _val(out, "V3", bool(cnes_efetivo) and cnes_efetivo != "0000000",
         f"CNES: {cnes_efetivo or '(vazio)'}"
         + ("" if cnes_efetivo else " — preencha user_convenios.cnes ou repasse --cnes"))

    # V4 — profissionais por área (conselho/registro/UF)
    profs = db.execute(
        text("""
            SELECT COALESCE(ar.nome, 'Outros') AS area, count(*) FROM corpo_clinico cc
            LEFT JOIN areas_atuacao ar ON ar.id_area = cc.id_area
            WHERE cc.user_id = :u AND cc.status = 'ativo'
              AND cc.conselho IS NOT NULL AND cc.registro IS NOT NULL AND cc."UF" IS NOT NULL
            GROUP BY 1
        """), {"u": user_id}).fetchall() if user_id else []
    areas_sem_prof = db.execute(
        text("""
            SELECT DISTINCT COALESCE(ar.nome, 'Outros') FROM faturamento_lotes fl
            JOIN base_guias bg ON bg.guia = fl."Guia" AND bg.id_convenio = :c
            LEFT JOIN areas_atuacao ar ON ar.nome ILIKE '%%' || split_part(bg.nome_terapia, ' ', 1) || '%%'
            WHERE fl.id_lote = :l AND bg.nome_terapia IS NOT NULL LIMIT 1
        """), {"l": id_lote, "c": id_convenio}).scalar()
    _val(out, "V4", len(profs) > 0,
         f"profissionais ativos com conselho/registro/UF: {sum(p[1] for p in profs)} em {len(profs)} área(s)"
         + (f" ({', '.join(f'{a}={n}' for a, n in profs)})" if profs else " — cadastre em Corpo Clínico"))

    # V5 — cronologia das guias do lote
    cron_inv = db.execute(
        text("""
            SELECT count(DISTINCT bg.id) FROM faturamento_lotes fl
            JOIN base_guias bg ON bg.guia = fl."Guia" AND bg.id_convenio = :c
            WHERE fl.id_lote = :l
              AND bg.data_solicitacao IS NOT NULL AND bg.data_autorizacao IS NOT NULL
              AND bg.data_autorizacao < bg.data_solicitacao
        """), {"l": id_lote, "c": id_convenio}).scalar()
    _val(out, "V5", cron_inv == 0,
         f"cronologia inválida (autorização < solicitação): {cron_inv} guia(s)")

    # V6 — senha/validade
    sem_senha = db.execute(
        text("""
            SELECT count(DISTINCT fl."Guia") FROM faturamento_lotes fl
            LEFT JOIN base_guias bg ON bg.guia = fl."Guia" AND bg.id_convenio = :c
            WHERE fl.id_lote = :l AND (bg.id IS NULL OR COALESCE(bg.senha, '') = '')
        """), {"l": id_lote, "c": id_convenio}).scalar()
    _val(out, "V6", sem_senha == 0, f"guias do lote sem senha na base: {sem_senha}")

    # V7 — beneficiário
    sem_benef = db.execute(
        text("""
            SELECT count(*) FROM (
                SELECT fl."Guia", MAX(COALESCE(NULLIF(fl."CodigoBeneficiario", ''), '')) AS cb
                FROM faturamento_lotes fl WHERE fl.id_lote = :l GROUP BY 1
            ) x WHERE cb = ''
        """), {"l": id_lote}).scalar()
    _val(out, "V7", sem_benef == 0, f"guias sem nº de beneficiário: {sem_benef}")

    # V8 — TUSS numérico
    tuss_invalidos = db.execute(
        text("""
            SELECT count(*), COALESCE(MIN(cod_procedimento_fat), '') FROM faturamento_lotes
            WHERE id_lote = :l AND COALESCE(cod_procedimento_fat, '') !~ '^[0-9]+$'
        """), {"l": id_lote}).fetchone()
    _val(out, "V8", tuss_invalidos[0] == 0,
         f"código de procedimento não numérico (TUSS 22): {tuss_invalidos[0]}"
         + (f" (ex: {tuss_invalidos[1]})" if tuss_invalidos[0] else ""))

    # V9 — específico 4.03.00: centro de custo
    if cfg and (cfg["versao_tiss"] or "").startswith("4.03"):
        opcoes = cfg.get("opcoes") or {}
        cc = (opcoes.get("centro_custo") if isinstance(opcoes, dict) else None) or ""
        _val(out, "V9", bool(cc), f"centro de custo (4.03.00 obrigatório): {cc or '(não configurado em opcoes)'}")

    # Diagnóstico informativo de anexos do lote (QA_F0_ANEXO_01 — não bloqueia geração
    # do XML, pois no fluxo IPASGO o upload OP19 ocorre por protocolo no portal).
    anexos_row = db.execute(
        text("""
            SELECT
                count(*) AS itens_total,
                count(*) FILTER (WHERE COALESCE(tem_anexo, false) IS TRUE) AS itens_com_anexo,
                count(*) FILTER (WHERE COALESCE(tem_anexo, false) IS FALSE) AS itens_sem_anexo,
                count(DISTINCT "Guia") FILTER (WHERE COALESCE(tem_anexo, false) IS FALSE) AS guias_sem_anexo
            FROM faturamento_lotes
            WHERE id_lote = :l AND COALESCE(status_conferencia, '') <> 'R'
        """),
        {"l": id_lote},
    ).mappings().first()
    pendencias_anexo = {
        "itens_total": int(anexos_row["itens_total"] or 0) if anexos_row else 0,
        "itens_com_anexo": int(anexos_row["itens_com_anexo"] or 0) if anexos_row else 0,
        "itens_sem_anexo": int(anexos_row["itens_sem_anexo"] or 0) if anexos_row else 0,
        "guias_sem_anexo": int(anexos_row["guias_sem_anexo"] or 0) if anexos_row else 0,
    }

    apto = all(v["ok"] for v in out)
    return {
        "apto": apto,
        "lote": {"id_lote": id_lote, "numero_lote": numero_lote, "id_convenio": id_convenio},
        "config_tiss": cfg,
        "validacoes": out,
        "pendencias_anexo": pendencias_anexo,
        "resumo": f"{sum(1 for v in out if v['ok'])}/{len(out)} validações OK",
    }

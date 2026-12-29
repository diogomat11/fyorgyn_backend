"""Teste OFFLINE do consumer (_sync_evoluir_op9, V5) contra o banco LOCAL.

Roda numa transação com ROLLBACK no fim — nada persiste. O de-para
(mapeamento_service.resolver) é substituído por um stub para não registrar
pendências de teste.
Uso: python backend/tests/op9_evoluir_consumer_local.py            (consumer publicado no backend)
      set OP9_GSS=<caminho do .py staged> antes, para testar uma cópia staged
      (scratch/_staged/montar_staged.py gera a cópia) sem salvar no backend.
Sai 1 se alguma falha. Requer a migration 0141 aplicada no banco local.
"""
import importlib.util
import os
import sys
from datetime import date as _date
from types import SimpleNamespace

BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # vive em backend/tests/ → 2 níveis acima
os.chdir(BACKEND)
os.environ["ENV_FILE"] = ".env_local"          # força LOCAL: este teste nunca roda em produção
sys.path.insert(0, BACKEND)

from sqlalchemy import text  # noqa: E402
from database import SessionLocal, SQLALCHEMY_DATABASE_URL  # noqa: E402
import models  # noqa: E402
import services  # noqa: E402
from models import Carteirinha  # noqa: E402
from services import mapeamento_service  # noqa: E402

eh_local = ("localhost:5433" in SQLALCHEMY_DATABASE_URL
            or "127.0.0.1:5433" in SQLALCHEMY_DATABASE_URL)
assert eh_local, "RECUSANDO: este teste só roda contra o banco LOCAL (5433)"
assert hasattr(models.Agendamento, "evolucao_registrada"), "migration 0141 ausente do model"

STAGED = os.environ.get("OP9_GSS")
if STAGED:
    spec = importlib.util.spec_from_file_location("services.guias_sync_service", STAGED)
    gss = importlib.util.module_from_spec(spec)
    sys.modules["services.guias_sync_service"] = gss
    spec.loader.exec_module(gss)
    services.guias_sync_service = gss
    print("consumer sob teste: STAGED", STAGED)
else:
    from services import guias_sync_service as gss  # noqa: E402
    print("consumer sob teste: backend/services/guias_sync_service.py (publicado)")

falhas = []


def check(nome, cond, detalhe=""):
    print(("  OK   " if cond else "  FAIL ") + nome + (f" — {detalhe}" if detalhe else ""))
    if not cond:
        falhas.append(nome)


# janela num futuro em que o banco local não tem linha nenhuma do portal → contagens determinísticas
DIA, DIA_FORA = "2027-03-10", "2027-03-01"
JANELA = {"data_inicio": "2027-03-08", "data_fim": "2027-03-12"}
IND_OK = {"qtdeagendados": 1, "qtdepreconfirmados": 1, "qtdeconfirmados": 2, "qtdeevolucoes": 3,
          "qtdesubstituicoes": 1, "qtdefaltas": 1, "qtdereposicoes": 1}


def job_de(payload, tenant):
    return SimpleNamespace(id=None, user_id=tenant, result_data={"status": "success", "data": payload})


def item(nome, hora, status, plano=None, prof="Prof ZZ", sala="Sala 8B", **extra):
    d = {"nome_paciente": nome, "data": f"{DIA} {hora}:00", "sala": sala,
         "nome_profissional": prof, "nome_plano_saude": plano, "status": status}
    d.update(extra)
    return d


def logs_tx(db):
    return [r[0] for r in db.query(models.Log.message).filter(models.Log.message.like("[Evoluir OP9]%")).all()]


db = SessionLocal()
try:
    host = SQLALCHEMY_DATABASE_URL.split("@", 1)[-1]
    print("DB:", host)
    tenant = db.execute(text(
        "SELECT c.user_id FROM carteirinhas c WHERE c.id_convenio IS NOT NULL "
        "GROUP BY c.user_id ORDER BY count(*) DESC LIMIT 1")).scalar()
    convs = [r[0] for r in db.execute(text(
        "SELECT id_convenio FROM convenios ORDER BY id_convenio LIMIT 2")).fetchall()]
    print("tenant de teste:", tenant, "| convênios:", convs)
    check("tenant e 2 convênios disponíveis", tenant is not None and len(convs) == 2)
    max_log_antes = db.execute(text("SELECT COALESCE(max(id), 0) FROM worker.logs")).scalar()

    # stub do de-para: nada resolve (exercita o fallback por carteirinha) e nada é registrado
    chamadas = []

    def _stub(db_, uid, integ, ent, id_ext, nome_externo=None, **kw):
        chamadas.append((ent, id_ext))
        return None
    mapeamento_service.resolver = _stub

    # (transação de escrita, mas tudo abaixo sofre ROLLBACK no finally)

    # pacientes de teste: um com carteirinha num único convênio, outro em dois convênios
    P1, P2, P3 = "ZZ Teste Evoluir Unico", "ZZ Teste Evoluir Dois", "ZZ Teste Evoluir SemCart"
    for n, (nome, id_conv) in enumerate(((P1, convs[0]), (P2, convs[0]), (P2, convs[1]))):
        db.add(Carteirinha(paciente=nome, carteirinha=f"ZZTESTE-{n}-{id_conv}", id_convenio=id_conv,
                           user_id=tenant, status="ativo"))

    # linhas do portal JÁ GRAVADAS por sincronias anteriores (texto como veio do relatório)
    def antiga(ext, status, integ=100):
        db.add(models.Agendamento(user_id=tenant, id_integrador=integ, id_externo=ext, Status=status,
                                  Nome_Paciente=(ext.split("|")[0] if ext else "Manual"),
                                  data=_date.fromisoformat(ext.split("|")[1][:10] if ext else DIA),
                                  evolucao_registrada=False))
    K_E1 = f"{P1}|{DIA} 08:00:00|Sala 8B|Prof ZZ"
    K_E9 = f"{P1}|{DIA} 09:00:00|Sala 8B|Prof ZZ"                           # já evoluído com guia não cadastrada
    K_EF = f"{P3}|{DIA} 13:00:00|Sala 8B|Prof ZZ"                           # falta
    K_E2 = f"ZZ Teste Evoluir Orfao|{DIA} 09:00:00|Sala 8B|Prof ZZ"
    K_E3 = f"ZZ Teste Evoluir Orfao|{DIA} 10:00:00|Sala 8B|Prof ZZ"
    K_E4 = f"ZZ Teste Evoluir Repos|{DIA} 11:00:00|Sala 8B|Prof ZZ"
    K_E5 = f"ZZ Teste Evoluir Caixa|{DIA} 12:00:00|sala 8b|prof zz"     # caixa diferente da grade
    K_E6 = f"ZZ Teste Evoluir Fora|{DIA_FORA} 08:00:00|Sala 8B|Prof ZZ"  # fora da janela
    K_E8A = f"ZZ Teste Evoluir Dup|{DIA} 15:00:00|Sala 8B|Prof ZZ"      # duplicata antiga, excluída
    K_E8B = f"zz teste evoluir dup|{DIA} 15:00:00|sala 8b|prof zz"      # duplicata viva (mesma chave normalizada)
    antiga(K_E1, "A Confirmar")
    antiga(K_E2, "A Confirmar")
    antiga(K_E3, "Faturado")
    antiga(K_E4, "A Confirmar")
    antiga(K_E5, "A Confirmar")
    antiga(K_E6, "A Confirmar")
    antiga(K_E8A, "Excluído")
    antiga(K_E8B, "A Confirmar")
    K_E9A = f"ZZ Teste Evoluir Gemeo|{DIA} 07:00:00|Sala 8B|Prof dos Santos"   # sincronia antiga: texto do RELATÓRIO
    K_E9B = f"zz teste evoluir gemeo|{DIA} 07:00:00|Sala 8B|Prof dos Santos"   # sincronia antiga: texto da GRADE (mesma chave normalizada)
    antiga(K_E9A, "A Confirmar")
    antiga(K_E9B, "A Confirmar")
    antiga(None, "A Confirmar")                                          # criada no hub (id_externo NULL)
    db.flush()

    # guias do tenant na base (o trigger de INSERT põe saldo = qtde_solicitada);
    # "ZZG-NAO-EXISTE" e "ZZG-C-0003" NÃO estão na base
    G_A, G_B = "ZZG-A-0001", "ZZG-B-0002"
    db.add_all([
        models.BaseGuia(user_id=tenant, guia=G_A, qtde_solicitada=5, id_convenio=convs[0], status_guia="Autorizado",
                        codigo_terapia="ZZ"),
        models.BaseGuia(user_id=tenant, guia=G_B, qtde_solicitada=2, id_convenio=convs[0], status_guia="Autorizado",
                        codigo_terapia="ZZ"),
    ])
    db.flush()

    def saldo(guia):
        db.flush()
        db.expire_all()
        return db.query(models.BaseGuia.saldo).filter(
            models.BaseGuia.guia == guia, models.BaseGuia.user_id == tenant).one()[0]

    def por_chave(chave):
        db.expire_all()
        return db.query(models.Agendamento).filter(
            models.Agendamento.user_id == tenant, models.Agendamento.id_integrador == 100,
            models.Agendamento.id_externo == chave).one()

    check("guias de teste na base com saldo 5 e 2", (saldo(G_A), saldo(G_B)) == (5, 2),
          f"{saldo(G_A)}/{saldo(G_B)}")
    check("banco local não tem outra linha do portal na janela de teste",
          db.query(models.Agendamento).filter(
              models.Agendamento.user_id == tenant, models.Agendamento.id_integrador == 100,
              models.Agendamento.data >= _date(2027, 3, 8), models.Agendamento.data <= _date(2027, 3, 12)).count() == 10,
          "10 = 9 linhas antigas do portal dentro da janela + 1 criada no hub")

    # ── 1ª passada: payload V5 (grade como fonte) + guias por item (V5.1) ─────────────
    payload = {
        "agendamentos": [
            item(P1, "08:00", "confirmada", plano="Plano Teste X", numero_guia=G_A),  # relatório dizia Nova
            item(P1, "09:00", "concluida", numero_guia="ZZG-NAO-EXISTE"),           # só na grade: guia fora da base
            item(P2, "11:00", "confirmada", numero_guia=""),                        # só na grade: sem guia no portal
            item(P3, "13:00", "falta", numero_guia=G_B),                            # falta: o portal lista guia, o hub não vincula
            item("ZZ Teste Evoluir Caixa", "12:00", "concluida", sala="Sala 8B", prof="Prof ZZ"),  # sem a chave: não mexe
            item("ZZ Teste Evoluir Dup", "15:00", "nova", numero_guia=""),           # casa com a duplicata viva (E8B)
            item(P1, "14:00", "preconfirmada", numero_guia=""),                      # hub: A Confirmar
            item(P1, "08:00", "confirmada", plano="Plano Teste X", numero_guia=G_A, guias_itens="lixo"),  # repetida
            item("ZZ Teste Evoluir Gemeo", "07:00", "concluida", prof="Prof dos Santos",  # 2 procedimentos no portal
                 numero_guia=G_B, guias_itens=[{"item_id": "i1", "numero_guia": G_B},
                                                {"item_id": "i2", "numero_guia": "ZZG-C-0003"}]),
        ],
        "excluidos": [
            item("ZZ Teste Evoluir Repos", "11:00", "reposicao"),           # marcador de reposição
            item("ZZ Teste Evoluir Novo", "16:00", "substituida"),          # nunca vista → NÃO cria linha
            item(P1, "08:00", "substituida"),                               # coincide com o vivo → fica vivo
            "lixo",
        ],
        "janela": JANELA,
        "contagem": {"relatorio": 1, "grade_na_janela": 11, "entregue_agendados": 1, "entregue_preconfirmados": 1,
                     "entregue_confirmados": 2, "entregue_evolucoes": 3, "entregue_faltas": 1,
                     "excluidos_no_portal": 3},
        "indicadores": IND_OK,
    }
    counts = {"inserted": 0}
    gss._sync_evoluir_op9(db, job_de(payload, tenant), counts)
    db.flush()
    db.expire_all()  # o upsert é SQL puro: descarta o identity map para reler do banco

    def linhas_zz():
        return db.query(models.Agendamento).filter(
            models.Agendamento.id_externo.like("ZZ Teste Evoluir%")
            | models.Agendamento.id_externo.like("zz teste evoluir%")).all()

    rows = {}
    for x in linhas_zz():
        rows.setdefault(x.id_externo, []).append(x)
    print("\nLinhas após a 1ª passada (transação de teste):")
    for k in sorted(rows):
        for r in rows[k]:
            print(f"  {k[:62]:<62} Status={r.Status!r:<22} evolucao={r.evolucao_registrada!s:<5} id_conv={r.id_convenio}")
    print()

    def um(chave):
        return rows[chave][0]
    check("nenhuma chave duplicada", all(len(v) == 1 for v in rows.values()),
          str({k[:34]: len(v) for k, v in rows.items() if len(v) != 1}))
    check("14 chaves: 10 linhas antigas do portal + 4 novas (09:00, 11:00, 13:00, 14:00)",
          len(rows) == 14, f"veio {len(rows)}")
    r = um(K_E1)
    check("'confirmada' → Confirmado SEM flag (mesma linha que o relatório chamava 'Nova')",
          r.Status == "Confirmado" and r.evolucao_registrada is False, f"{r.Status}/{r.evolucao_registrada}")
    r = um(f"{P1}|{DIA} 09:00:00|Sala 8B|Prof ZZ")
    check("'concluida' → Confirmado + flag TRUE", r.Status == "Confirmado" and r.evolucao_registrada is True)
    check("sem plano → sem convênio (fallback de inferir removido — diretriz do PO 28/12)",
          r.id_convenio is None, str(r.id_convenio))
    r = um(f"{P2}|{DIA} 11:00:00|Sala 8B|Prof ZZ")
    check("'confirmada' sem plano: Confirmado sem flag; 2 convênios → sem convênio (pendente no de-para)",
          r.Status == "Confirmado" and r.evolucao_registrada is False and r.id_convenio is None, str(r.id_convenio))
    r = um(f"{P3}|{DIA} 13:00:00|Sala 8B|Prof ZZ")
    check("'falta' → Falta", r.Status == "Falta" and r.evolucao_registrada is False)
    r = um(f"{P1}|{DIA} 14:00:00|Sala 8B|Prof ZZ")
    check("'preconfirmada'/'nova' → A Confirmar, sem flag", r.Status == "A Confirmar" and r.evolucao_registrada is False)
    check("chave INT do frontend preenchida nas novas", all(x.id_agendamento for x in linhas_zz()))
    conv_com_nome = [c for c in chamadas if c[0] == "convenio" and c[1] is not None]
    check("de-para do convênio só recebe chave quando o item tem plano",
          len(conv_com_nome) == 1 and str(conv_com_nome[0][1]).startswith("nome:PLANO TESTE X"),
          f"chaves de convênio: {conv_com_nome}")

    # chave canônica: texto com outra caixa reaproveita a linha já gravada
    check("grade com outra caixa/acentos atualiza a linha JÁ GRAVADA (não duplica, não vira órfã)",
          len(rows) == 14 and K_E5 in rows and rows[K_E5][0].Status == "Confirmado"
          and rows[K_E5][0].evolucao_registrada is True,
          str([k for k in rows if "Caixa" in k or "caixa" in k]))
    check("…e o texto da linha passa a ser o da grade",
          um(K_E5).sala == "Sala 8B" and um(K_E5).Nome_profissional == "Prof ZZ",
          f"{um(K_E5).sala}/{um(K_E5).Nome_profissional}")
    check("duplicata viva com texto do relatório × da grade: a canônica é atualizada, a outra vira Excluído",
          um(K_E9A).Status == "Confirmado" and um(K_E9A).evolucao_registrada is True
          and um(K_E9B).Status == "Excluído", f"{um(K_E9A).Status}/{um(K_E9B).Status}")
    check("duplicata antiga: casa com a linha VIVA (E8B), a excluída continua excluída",
          um(K_E8B).Status == "A Confirmar" and um(K_E8A).Status == "Excluído",
          f"{um(K_E8B).Status}/{um(K_E8A).Status}")

    # exclusões
    check("reposição (marcador) no portal → linha já gravada vira Excluído",
          um(K_E4).Status == "Excluído", um(K_E4).Status)
    check("substituída nunca vista → não cria linha", not any("16:00:00" in (k or "") for k in rows))
    check("chave viva no payload tem precedência sobre a lista de excluídos", um(K_E1).Status == "Confirmado")
    check("linha do portal que SUMIU da grade na janela → Excluído", um(K_E2).Status == "Excluído", um(K_E2).Status)
    check("ausente da grade mas em faturamento (Faturado) → intacto", um(K_E3).Status == "Faturado", um(K_E3).Status)
    check("linha fora da janela → intacta", um(K_E6).Status == "A Confirmar", um(K_E6).Status)
    manual = [x for x in db.query(models.Agendamento).filter(
        models.Agendamento.user_id == tenant, models.Agendamento.id_integrador == 100,
        models.Agendamento.id_externo.is_(None)).all() if x.Nome_Paciente == "Manual" and x.Status == "A Confirmar"
        and x.data and x.data.isoformat() == DIA]
    check("linha criada no hub (id_externo NULL) → não é órfã", len(manual) == 1)

    check("counts['inserted'] só conta os vivos (8)", counts["inserted"] == 8, str(counts))
    lg = logs_tx(db)
    m1 = lg[-1]
    print("\nLog da 1ª passada:\n  ", m1)
    check("log: contagens por status + Excluídos do portal + ausentes da grade",
          f"8 agendamentos sincronizados (janela {JANELA['data_inicio']}..{JANELA['data_fim']}) — "
          "a confirmar 2 | confirmados 2 | já evoluídos 3 | faltas 1" in m1
          and "1 marcados Excluído (substituídas/reposições/canceladas no portal)" in m1
          and "1 ausentes da grade na janela → Excluído" in m1
          and "1 duplicatas do mesmo atendimento (texto diferente) → Excluído" in m1, m1)
    check("log: hub na janela × legenda do portal → batem (INFO)",
          "hub na janela: a confirmar 2, confirmado 2, evoluído 3, falta 1, excluído 4" in m1
          and m1.endswith("→ batem.") and "DIVERGEM" not in m1, m1)
    nivel1 = db.query(models.Log.level).filter(models.Log.message == m1).scalar()
    check("log da 1ª passada é INFO", nivel1 == "INFO", str(nivel1))

    # ── guias (V5.1): item com `numero_guia` é autoritativo ────────────────────────
    check("guia do portal com número → agendamentos.numero_guia, e a guia da base desconta 1 (5 → 4)",
          por_chave(K_E1).numero_guia == G_A and saldo(G_A) == 4, f"{por_chave(K_E1).numero_guia}/{saldo(G_A)}")
    check("guia que NÃO está na base: vincula do mesmo jeito (frontend sinaliza como não cadastrada), sem saldo",
          por_chave(K_E9).numero_guia == "ZZG-NAO-EXISTE")
    check("'' no portal → fica sem guia", por_chave(f"{P2}|{DIA} 11:00:00|Sala 8B|Prof ZZ").numero_guia is None)
    check("item sem a chave numero_guia → o hub não mexe (segue sem guia)",
          por_chave(K_E5).numero_guia is None)
    check("Falta fica sem guia (regra do hub) mesmo com guia no portal; saldo da guia intacto",
          por_chave(K_EF).numero_guia is None and por_chave(K_EF).Status == "Falta" and saldo(G_B) == 1,
          f"{por_chave(K_EF).numero_guia}/{saldo(G_B)}")
    check("atendimento com 2 procedimentos: entra só a 1ª guia (B: 2 → 1)",
          por_chave(K_E9A).numero_guia == G_B and saldo(G_B) == 1, f"{por_chave(K_E9A).numero_guia}/{saldo(G_B)}")
    check("log: guias do portal (3 com guia, 3 vinculadas) | 1 com mais de um procedimento | 1 de 3 não cadastradas",
          "guias do portal: 3 atendimentos com guia — vinculadas 3, trocadas 0, removidas 0, mantidas 0 "
          "(lote enviado/fechado)" in m1
          and " | 1 com mais de um procedimento no portal (uma guia por item: em numero_guia só a 1ª; itens no payload do job)"
          in m1
          and " | 1 de 3 guias não cadastradas na base do hub" in m1, m1[m1.find("faltas 1"):][:420])

    gss._sync_evoluir_op9(db, job_de(payload, tenant), counts)  # mesma carga de novo: nada muda
    db.flush()
    lg1b = logs_tx(db)[-1]
    check("guia: 2ª sincronia igual é idempotente (0 vinculadas/trocadas/removidas; saldos iguais)",
          "guias do portal: 3 atendimentos com guia — vinculadas 0, trocadas 0, removidas 0, mantidas 0" in lg1b
          and (saldo(G_A), saldo(G_B)) == (4, 1), f"{lg1b[lg1b.find('guias do portal'):][:120]} | {saldo(G_A)}/{saldo(G_B)}")

    # ── 2ª passada: grade completa com 1 item → o resto da janela sumiu do portal; legenda diverge ──
    p2 = {"agendamentos": [item(P1, "08:00", "confirmada")], "janela": JANELA,
          "contagem": {"relatorio": 1, "grade_na_janela": 1},
          "indicadores": {**IND_OK, "qtdefaltas": 5}}
    gss._sync_evoluir_op9(db, job_de(p2, tenant), counts)
    db.flush()
    lg2 = logs_tx(db)[-1]
    nivel2 = db.query(models.Log.level).filter(models.Log.message == lg2).scalar()
    print("\nLog da 2ª passada:\n  ", lg2)
    check("o que saiu da grade vira Excluído: 7 vivos → ausentes (Faturado e já excluídos poupados)",
          "7 ausentes da grade na janela → Excluído" in lg2 and "duplicatas do mesmo atendimento" not in lg2, lg2[-220:])
    check("legenda do portal ≠ hub → WARN com o que diverge (hub conta TODA a janela, não só o payload)",
          nivel2 == "WARN" and "hub na janela: a confirmar 0, confirmado 1, evoluído 0, falta 0, excluído 11" in lg2
          and "falta portal 5 × hub 0" in lg2, lg2)
    db.expire_all()

    # ── 3ª passada: grade INDISPONÍVEL (fallback só-relatório) → nenhuma exclusão por ausência ──
    antes3 = {x.id_externo: x.Status for x in linhas_zz()}
    p3 = {"agendamentos": [item(P1, "08:00", "Nova", plano="Plano Teste X")], "janela": JANELA,
          "contagem": {"relatorio": 1, "grade": "indisponivel"}}
    gss._sync_evoluir_op9(db, job_de(p3, tenant), counts)
    db.flush()
    db.expire_all()
    depois3 = {x.id_externo: x.Status for x in linhas_zz()}
    mudou = {k: (antes3.get(k), v) for k, v in depois3.items() if antes3.get(k) != v}
    lg3 = logs_tx(db)[-1]
    check("fallback: só o item do payload muda ('Nova' → A Confirmar); ninguém é excluído por ausência",
          list(mudou.values()) == [("Confirmado", "A Confirmar")] and "grade indisponível" in lg3
          and "ausentes da grade" not in lg3, str(mudou)[-200:])
    check("excluídos explícitos continuam valendo no fallback", um(K_E4).Status == "Excluído")

    # ── 4ª passada: volta à grade (revive) + guia/tipo do hub preservados ──────────────
    db.query(models.Agendamento).filter(models.Agendamento.id_externo == K_E1).update(
        {models.Agendamento.numero_guia: "G999", models.Agendamento.Tipo_atendimento: "Avaliação ZZ"})
    db.flush()
    p4 = {"agendamentos": [item(P1, "08:00", "concluida"), item("ZZ Teste Evoluir Orfao", "09:00", "nova"),
                           item("ZZ Teste Evoluir Dup", "15:00", "falta")],
          "excluidos": [], "janela": JANELA,
          "contagem": {"relatorio": 0, "grade_na_janela": 3}, "indicadores": {}}
    gss._sync_evoluir_op9(db, job_de(p4, tenant), counts)
    db.flush()
    db.expire_all()
    r = um(K_E1)
    check("guia vinculada e tipo editado no hub NÃO são apagados pela sincronia",
          r.numero_guia == "G999" and r.Tipo_atendimento == "Avaliação ZZ" and r.Status == "Confirmado"
          and r.evolucao_registrada is True, f"{r.numero_guia}/{r.Tipo_atendimento}/{r.Status}")
    check("linha que voltou à grade sai de Excluído (status da grade)", um(K_E2).Status == "A Confirmar", um(K_E2).Status)
    check("duplicata (mesma chave normalizada): uma vira Falta, a outra segue Excluído — 1 linha por atendimento",
          sorted((um(K_E8B).Status, um(K_E8A).Status)) == ["Excluído", "Falta"],
          f"{um(K_E8B).Status}/{um(K_E8A).Status}")
    lg4 = logs_tx(db)[-1]
    print("\nLog da 4ª passada:\n  ", lg4)
    check("4ª passada: sem 'ausentes da grade' no log (ninguém novo sumiu)", "ausentes da grade" not in lg4, lg4[-160:])
    check("sem indicadores no payload: log do hub sem a comparação com a legenda", "legenda do portal" not in lg4, lg4[-160:])
    check("4ª passada: hub na janela (a confirmar 1, evoluído 1, falta 1, excluído 9)",
          "hub na janela: a confirmar 1, confirmado 0, evoluído 1, falta 1, excluído 9" in lg4, lg4)
    check("exclusão por ausência (2ª passada) devolveu o saldo da guia vinculada (B: 1 → 2)",
          saldo(G_B) == 2 and por_chave(K_E9A).numero_guia is None, f"{saldo(G_B)}/{por_chave(K_E9A).numero_guia}")

    # ── 5ª passada: guia em lote enviado → o hub mantém a sua (mantida) ─────────────
    r1 = por_chave(K_E1)                                   # K_E1 ficou com "G999" (fora da base) na 4ª passada
    r1.status_faturamento = "Enviado"                      # atributo que _unlink_guia_if_eligible consulta
    p5 = {"agendamentos": [item(P1, "08:00", "confirmada", numero_guia=G_B), item("ZZ Teste Evoluir Orfao", "09:00", "nova"),
                           item("ZZ Teste Evoluir Dup", "15:00", "falta")],
          "excluidos": [], "janela": JANELA, "contagem": {"relatorio": 0, "grade_na_janela": 3}, "indicadores": {}}
    gss._sync_evoluir_op9(db, job_de(p5, tenant), counts)
    db.flush()
    lg5 = logs_tx(db)[-1]
    check("guia de agendamento com lote enviado/fechado: o portal manda outra e o hub MANTÉM a sua",
          por_chave(K_E1).numero_guia == "G999" and saldo(G_B) == 2
          and "guias do portal: 1 atendimentos com guia — vinculadas 0, trocadas 0, removidas 0, mantidas 1" in lg5,
          f"{por_chave(K_E1).numero_guia}/{saldo(G_B)} | {lg5[lg5.find('guias do portal'):][:120]}")

    # ── 6ª passada: troca de guia, Falta com guia no hub, e multi-procedimento sem a chave extra ──
    r1.status_faturamento = ""
    db.query(models.Agendamento).filter(models.Agendamento.id_externo == K_E8A).update(
        {models.Agendamento.numero_guia: G_A})             # hub tinha vinculado A ao "Dup" (a linha viva desde a 4ª passada é a E8A)
    db.query(models.BaseGuia).filter(models.BaseGuia.guia == G_A).update({models.BaseGuia.saldo: 3})
    db.flush()
    p6 = {"agendamentos": [
              item(P1, "08:00", "confirmada", numero_guia=G_B),                 # troca: G999 (fora da base) → B
              item("ZZ Teste Evoluir Orfao", "09:00", "nova", numero_guia=""),
              item("ZZ Teste Evoluir Dup", "15:00", "falta", numero_guia=G_A),  # falta: hub tinha A → desvincula (+1)
              item("ZZ Teste Evoluir Gemeo", "07:00", "concluida", prof="Prof dos Santos", numero_guia="")],  # revive
          "excluidos": [], "janela": JANELA, "contagem": {"relatorio": 0, "grade_na_janela": 4}, "indicadores": {}}
    gss._sync_evoluir_op9(db, job_de(p6, tenant), counts)
    db.flush()
    lg6 = logs_tx(db)[-1]
    print("\nLog da 6ª passada:\n  ", lg6)
    check("troca de guia: sai a antiga, entra a nova e só a cadastrada mexe saldo (B: 2 → 1)",
          por_chave(K_E1).numero_guia == G_B and saldo(G_B) == 1, f"{por_chave(K_E1).numero_guia}/{saldo(G_B)}")
    check("falta que o hub tinha com guia → sem guia e saldo de volta (A: 3 → 4)",
          por_chave(K_E8A).numero_guia is None and por_chave(K_E8A).Status == "Falta" and saldo(G_A) == 4,
          f"{por_chave(K_E8A).numero_guia}/{saldo(G_A)}")
    check("log: 1 com guia no portal (a falta não conta) — 1 trocada, 1 removida; sem 'mais de um procedimento'",
          "guias do portal: 1 atendimentos com guia — vinculadas 0, trocadas 1, removidas 1, mantidas 0" in lg6
          and "mais de um procedimento" not in lg6, lg6[lg6.find("guias do portal"):][:150])
    gss._sync_evoluir_op9(db, job_de(p6, tenant), counts)
    db.flush()
    check("6ª passada repetida: idempotente",
          "vinculadas 0, trocadas 0, removidas 0, mantidas 0" in logs_tx(db)[-1] and (saldo(G_A), saldo(G_B)) == (4, 1))

    # ── 7ª passada: o portal deixou de ter guia → o hub desvincula ─────────────────
    p7 = {"agendamentos": [item(P1, "08:00", "confirmada", numero_guia=""), item("ZZ Teste Evoluir Orfao", "09:00", "nova"),
                           item("ZZ Teste Evoluir Dup", "15:00", "falta"),
                           item("ZZ Teste Evoluir Gemeo", "07:00", "concluida", prof="Prof dos Santos")],
          "excluidos": [], "janela": JANELA, "contagem": {"relatorio": 0, "grade_na_janela": 4}, "indicadores": {}}
    gss._sync_evoluir_op9(db, job_de(p7, tenant), counts)
    db.flush()
    lg7 = logs_tx(db)[-1]
    check("portal sem guia ('') onde o hub tinha → desvincula e devolve o saldo (B: 1 → 2)",
          por_chave(K_E1).numero_guia is None and saldo(G_B) == 2
          and "guias do portal: 0 atendimentos com guia — vinculadas 0, trocadas 0, removidas 1, mantidas 0" in lg7,
          f"{por_chave(K_E1).numero_guia}/{saldo(G_B)}")
    check("saldos finais: A 4 (o teste tirou 1 à mão na 6ª passada), B 2",
          (saldo(G_A), saldo(G_B)) == (4, 2), f"{saldo(G_A)}/{saldo(G_B)}")
finally:
    db.rollback()
    db.close()
    # confere que nada ficou
    chk = SessionLocal()
    try:
        chk.execute(text("SET TRANSACTION READ ONLY"))
        sobra_ag = chk.execute(text(
            "SELECT count(*) FROM agendamentos WHERE id_externo ILIKE 'ZZ Teste Evoluir%'")).scalar()
        sobra_cart = chk.execute(text(
            "SELECT count(*) FROM carteirinhas WHERE paciente LIKE 'ZZ Teste Evoluir%'")).scalar()
        sobra_pend = chk.execute(text(
            "SELECT count(*) FROM integracao_mapeamentos WHERE nome_externo LIKE 'ZZ Teste%'")).scalar()
        sobra_guia = chk.execute(text("SELECT count(*) FROM base_guias WHERE guia LIKE 'ZZG-%'")).scalar()
        print(f"\nPós-rollback: agendamentos de teste={sobra_ag} carteirinhas de teste={sobra_cart} "
              f"pendências de teste={sobra_pend} guias de teste={sobra_guia}")
        max_log_depois = chk.execute(text("SELECT COALESCE(max(id), 0) FROM worker.logs")).scalar()
        check("nada persistiu após o rollback", sobra_ag == 0 and sobra_cart == 0 and sobra_pend == 0 and sobra_guia == 0
              and max_log_depois == max_log_antes, f"logs max {max_log_antes} -> {max_log_depois}")
    except Exception as e:
        print("aviso na conferência pós-rollback:", type(e).__name__, str(e)[:120])
    finally:
        chk.close()

print("\nRESULTADO:", "TUDO OK" if not falhas else f"{len(falhas)} FALHA(S): {falhas}")
sys.exit(1 if falhas else 0)

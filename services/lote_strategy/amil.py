"""
AmilPeriodoLoteStrategy — formato PERÍODO para AMIL (convênio 9).

Reutiliza a lógica de criação de lote por período (data_inicio + data_fim),
definindo rotina_sync = 'op5_importar_faturamento' e cancelamento_local = True.
"""
from fastapi import HTTPException

from .base import LoteStrategy


class AmilPeriodoLoteStrategy(LoteStrategy):

    tipo_formulario = "periodo"
    rotina_sync = "op5_importar_faturamento"
    requer_protocolo = False
    cancelamento_local = True

    def criar_lote(self, db, current_user, request) -> dict:
        from models import Convenio, LoteConvenio

        convenio = db.query(Convenio).filter(Convenio.id_convenio == request.id_convenio).first()
        if not convenio:
            raise HTTPException(status_code=404, detail="Convênio não encontrado.")

        data_inicio = getattr(request, "data_inicio", None)
        data_fim = request.data_fim
        if not data_inicio:
            raise HTTPException(status_code=400, detail="Informe a data de início do lote (período).")
        if data_inicio > data_fim:
            raise HTTPException(status_code=400, detail="Data de início do lote é posterior à data fim.")

        novo_lote = LoteConvenio(
            id_convenio=request.id_convenio,
            cod_prestador=request.cod_prestador,
            data_inicio=data_inicio,
            data_fim=data_fim,
            status="Aberto",
            numero_lote=None,
            user_id=current_user.id,
        )
        db.add(novo_lote)
        db.commit()

        return {
            "message": (
                f"Lote AMIL criado (período {data_inicio.strftime('%d/%m/%Y')} a "
                f"{data_fim.strftime('%d/%m/%Y')}). Clique em Sincronizar para importar "
                f"os itens (Em digitação / Digitação Concluída)."
            ),
            "id_lote": novo_lote.id_lote,
        }

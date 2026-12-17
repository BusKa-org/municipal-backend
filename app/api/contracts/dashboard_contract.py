"""Dashboard endpoint documentation models."""

from flask_restx import fields


def register_models(api):
    """Register dashboard models with the API namespace."""

    ponto_progresso = api.model(
        "PontoProgresso",
        {
            "ponto_id": fields.String(description="ID do ponto"),
            "apelido": fields.String(description="Nome/Apelido do ponto"),
            "horario_passagem": fields.String(description="Horário real da passagem (ISO)"),
        },
    )

    relatorio_estatisticas = api.model(
        "RelatorioEstatisticas",
        {
            "periodo": fields.String(description="Período analisado"),
            "viagens_realizadas": fields.Integer(description="Total de viagens finalizadas"),
            "alunos_transportados": fields.Integer(description="Total de embarques reais"),
            "vagas_desperdicadas": fields.Integer(
                description="Alunos que confirmaram mas não embarcaram"
            ),
            "km_total_rodado": fields.Float(description="Quilometragem total gasta"),
            "media_alunos_por_km": fields.Float(description="Eficiência da operação"),
        },
    )

    ponto_telemetria = api.model(
        "PontoTelemetria",
        {
            "latitude": fields.Float(description="Latitude"),
            "longitude": fields.Float(description="Longitude"),
            "timestamp": fields.String(description="Horário exato do registro (ISO)"),
        },
    )

    resumo_do_dia = api.model(
        "ResumoDoDia",
        {
            "data": fields.String(description="Dia consultado (YYYY-MM-DD)"),
            "viagens": fields.Integer(description="Total de viagens do dia"),
            "agendadas": fields.Integer(),
            "em_andamento": fields.Integer(),
            "finalizadas": fields.Integer(),
            "canceladas": fields.Integer(),
            "confirmados": fields.Integer(description="Presenças confirmadas, sem as canceladas"),
            "lugares": fields.Integer(description="Lugares das viagens que têm veículo"),
            "confirmados_com_lugar": fields.Integer(
                description="Confirmados das viagens que têm veículo (ocupação = este / lugares)"
            ),
            "iniciadas": fields.Integer(description="Viagens iniciadas por um motorista"),
            "no_horario": fields.Integer(
                description="Iniciadas até 10 minutos depois do horário previsto"
            ),
            "viagens_sem_motorista": fields.Integer(description="Agendadas e sem motorista"),
            "ocorrencias_abertas": fields.Integer(),
            "cadastros_em_analise": fields.Integer(description="Alunos que aguardam aprovação"),
        },
    )

    viagem_do_dia = api.model(
        "ViagemDoDia",
        {
            "id": fields.String(description="UUID da viagem"),
            "horario": fields.String(description="Saída prevista (HH:MM)"),
            "sentido": fields.String(description="IDA, VOLTA ou CIRCULAR"),
            "rota": fields.String(),
            "motorista": fields.String(description="Nome ou null"),
            "placa": fields.String(description="Placa do veículo ou null"),
            "confirmados": fields.Integer(),
            "lugares": fields.Integer(description="Capacidade do veículo ou null"),
            "status": fields.String(description="AGENDADA, EM_ANDAMENTO, FINALIZADA ou CANCELADA"),
        },
    )

    viagens_do_dia = api.model(
        "ViagensDoDia",
        {
            "items": fields.List(fields.Nested(viagem_do_dia)),
            "total": fields.Integer(description="Total com os filtros, em todas as páginas"),
        },
    )

    return {
        "resumo_do_dia": resumo_do_dia,
        "viagens_do_dia": viagens_do_dia,
        "ponto_progresso": ponto_progresso,
        "relatorio_estatisticas": relatorio_estatisticas,
        "ponto_telemetria": ponto_telemetria,
    }

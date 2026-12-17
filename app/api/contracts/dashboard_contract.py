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

    texto, inteiro = fields.String(), fields.Integer()

    def pagina(nome, campos):
        """Envelope de uma lista paginada. `total` conta todas as páginas, com os filtros."""
        item = api.model(nome, campos)
        return api.model(
            f"Pagina{nome}", {"items": fields.List(fields.Nested(item)), "total": inteiro}
        )

    pagina_viagens = pagina(
        "ViagemDoPainel",
        {
            "id": texto,
            "data": texto,
            "horario": fields.String(description="Saída prevista (HH:MM)"),
            "sentido": fields.String(description="IDA, VOLTA ou CIRCULAR"),
            "rota": texto,
            "motorista": fields.String(description="Nome ou null"),
            "placa": fields.String(description="Placa do veículo ou null"),
            "confirmados": inteiro,
            "lugares": fields.Integer(description="Capacidade do veículo ou null"),
            "status": fields.String(description="Nome de StatusViagem"),
            "motivo_cancelamento": texto,
        },
    )
    pagina_rotas = pagina(
        "RotaDoPainel",
        {
            "id": texto,
            "nome": texto,
            "versao": fields.Integer(description="Mande de volta ao editar"),
            "motorista_id": texto,
            "veiculo_id": texto,
            "motorista": texto,
            "placa": texto,
            "paradas": inteiro,
            "alunos": inteiro,
            "horarios": inteiro,
        },
    )
    pagina_alunos = pagina(
        "AlunoDoPainel",
        {
            "id": texto,
            "nome": texto,
            "email": texto,
            "telefone": texto,
            "status": fields.String(description="Nome de UserStatus"),
            "instituicao": texto,
            "rotas": inteiro,
            "cadastrado_em": texto,
        },
    )
    pagina_motoristas = pagina(
        "MotoristaDoPainel",
        {"id": texto, "nome": texto, "email": texto, "telefone": texto, "rotas": inteiro},
    )
    pagina_veiculos = pagina(
        "VeiculoDoPainel",
        {
            "id": texto,
            "placa": texto,
            "modelo": texto,
            "capacidade": inteiro,
            "versao": fields.Integer(description="Mande de volta ao editar"),
            "rotas": inteiro,
        },
    )
    pagina_ocorrencias = pagina(
        "OcorrenciaDoPainel",
        {
            "id": texto,
            "tipo": texto,
            "descricao": texto,
            "status": texto,
            "criada_em": texto,
            "autor": texto,
            "rota": texto,
        },
    )
    somas = {
        "previstas": fields.Integer(description="Viagens do período, até hoje"),
        "realizadas": inteiro,
        "canceladas": inteiro,
        "km": fields.Float(description="Medido pelo GPS das realizadas"),
        "presencas": fields.Integer(description="Confirmações nas viagens realizadas"),
        "presencas_com_lugar": fields.Integer(description="Só de viagens com veículo"),
        "lugares": fields.Integer(description="Ocupação = presencas_com_lugar / lugares"),
        "iniciadas": fields.Integer(description="Iniciadas por um motorista"),
        "no_horario": fields.Integer(description="Saíram até 10 minutos depois do previsto"),
    }
    pagina_relatorio_rotas = pagina("RelatorioDaRota", {"id": texto, "rota": texto, **somas})
    relatorio_do_painel = api.model(
        "RelatorioDoPainel",
        {
            "totais": fields.Nested(api.model("TotaisDoRelatorio", somas)),
            "por_dia": fields.List(
                fields.Nested(
                    api.model(
                        "DiaDoRelatorio",
                        {"data": texto, "presencas": inteiro, "canceladas": inteiro},
                    )
                )
            ),
            "ocorrencias": fields.List(
                fields.Nested(
                    api.model(
                        "OcorrenciasPorTipo", {"tipo": texto, "total": inteiro, "abertas": inteiro}
                    )
                )
            ),
        },
    )

    pagina_relatorio_alunos = pagina(
        "FrequenciaDoAluno",
        {
            "id": texto,
            "nome": texto,
            "instituicao": texto,
            "viagens": fields.Integer(description="Realizadas nas rotas em que está inscrito"),
            "presencas": fields.Integer(description="Viagens em que confirmou presença"),
            "dias": fields.Integer(description="Dias com ao menos uma presença"),
            "ultima": fields.String(description="Data da última presença ou null"),
        },
    )
    posicao = {
        "latitude": fields.Float(default=None),
        "longitude": fields.Float(default=None),
        "atualizado_em": fields.String(description="Hora da posição (ISO) ou null"),
    }
    onibus_em_andamento = pagina(
        "OnibusEmAndamento",
        {
            "id": fields.String(description="ID da viagem"),
            "rota": texto,
            "horario": texto,
            "sentido": texto,
            "motorista": texto,
            "placa": texto,
            **posicao,
        },
    )
    parada_no_mapa = api.model(
        "ParadaNoMapa",
        {
            "id": texto,
            "apelido": texto,
            "latitude": fields.Float,
            "longitude": fields.Float,
            "visitado": fields.Boolean,
        },
    )
    mapa_da_viagem = api.model(
        "MapaDaViagem",
        {
            "rota": texto,
            "horario": texto,
            "status": texto,
            "onibus": fields.Nested(api.model("PosicaoDoOnibus", posicao), allow_null=True),
            "paradas": fields.List(fields.Nested(parada_no_mapa)),
        },
    )

    return {
        "onibus_em_andamento": onibus_em_andamento,
        "mapa_da_viagem": mapa_da_viagem,
        "pagina_relatorio_alunos": pagina_relatorio_alunos,
        "resumo_do_dia": resumo_do_dia,
        "pagina_viagens": pagina_viagens,
        "pagina_rotas": pagina_rotas,
        "pagina_alunos": pagina_alunos,
        "pagina_motoristas": pagina_motoristas,
        "pagina_veiculos": pagina_veiculos,
        "pagina_ocorrencias": pagina_ocorrencias,
        "pagina_relatorio_rotas": pagina_relatorio_rotas,
        "relatorio_do_painel": relatorio_do_painel,
        "ponto_progresso": ponto_progresso,
        "relatorio_estatisticas": relatorio_estatisticas,
        "ponto_telemetria": ponto_telemetria,
    }

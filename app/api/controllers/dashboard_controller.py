from http import HTTPStatus

from flask import request
from flask_jwt_extended import get_jwt_identity, jwt_required
from flask_restx import Namespace, Resource, reqparse

from app.api.contracts import dashboard_contract
from app.schemas.dashboard_schema import (
    AlunosQuerySchema,
    OcorrenciasQuerySchema,
    PaginaQuerySchema,
    RelatorioQuerySchema,
    ViagensQuerySchema,
)
from app.services import operacao_dia_service, painel_gestor_service
from app.services.dashboard_service import (
    obter_progresso_viagem,
    obter_telemetria_viagem,
    relatorio_periodo_gestor,
)

api = Namespace("dashboard", description="Métricas e Relatórios para o Gestor")

models = dashboard_contract.register_models(api)

pagina_query_schema = PaginaQuerySchema()
viagens_query_schema = ViagensQuerySchema()
alunos_query_schema = AlunosQuerySchema()
ocorrencias_query_schema = OcorrenciasQuerySchema()
relatorio_query_schema = RelatorioQuerySchema()

PAGINA = {
    "limit": "Itens por página, de 1 a 100 (padrão 8)",
    "offset": "Quantos pular",
    "q": "Texto da busca",
}
PERIODO = {"data_inicio": "YYYY-MM-DD", "data_fim": "YYYY-MM-DD, até um ano depois"}

relatorio_parser = reqparse.RequestParser()
relatorio_parser.add_argument(
    "data_inicio", type=str, required=True, help="Data de início do relatório (YYYY-MM-DD)"
)
relatorio_parser.add_argument(
    "data_fim", type=str, required=True, help="Data de fim do relatório (YYYY-MM-DD)"
)


@api.route("/dia")
class ResumoDoDiaResource(Resource):
    @api.doc("resumo_do_dia")
    @api.marshal_with(models["resumo_do_dia"], code=HTTPStatus.OK)
    @jwt_required()
    def get(self):
        """Números e pendências de hoje."""
        return operacao_dia_service.resumo(get_jwt_identity()), 200


@api.route("/dia/onibus")
class OnibusEmAndamentoResource(Resource):
    @api.doc("onibus_em_andamento")
    @api.marshal_with(models["onibus_em_andamento"], code=HTTPStatus.OK)
    @jwt_required()
    def get(self):
        """Posição de cada ônibus com viagem em andamento."""
        return operacao_dia_service.onibus_em_andamento(get_jwt_identity()), 200


@api.route("/viagens/<uuid:viagem_id>/mapa")
class MapaDaViagemResource(Resource):
    @api.doc("mapa_da_viagem")
    @api.marshal_with(models["mapa_da_viagem"], code=HTTPStatus.OK)
    @jwt_required()
    def get(self, viagem_id):
        """Paradas e posição do ônibus. Durante a viagem, a posição passa a vir mais vezes."""
        return operacao_dia_service.mapa_da_viagem(get_jwt_identity(), viagem_id), 200


# /dia/viagens é o caminho que a primeira versão do painel usa.
@api.route("/viagens", "/dia/viagens")
class ViagensDoPainelResource(Resource):
    @api.doc("painel_viagens", params={**PAGINA, **PERIODO, "status": "Nome de StatusViagem"})
    @api.marshal_with(models["pagina_viagens"], code=HTTPStatus.OK)
    @jwt_required()
    def get(self):
        """Viagens do período (hoje, sem datas), por página."""
        filtros = viagens_query_schema.load(request.args.to_dict())
        return painel_gestor_service.viagens(get_jwt_identity(), filtros), 200


@api.route("/rotas")
class RotasDoPainelResource(Resource):
    @api.doc("painel_rotas", params=PAGINA)
    @api.marshal_with(models["pagina_rotas"], code=HTTPStatus.OK)
    @jwt_required()
    def get(self):
        """Rotas da prefeitura com motorista, veículo e contagens, por página."""
        filtros = pagina_query_schema.load(request.args.to_dict())
        return painel_gestor_service.rotas(get_jwt_identity(), filtros), 200


@api.route("/alunos")
class AlunosDoPainelResource(Resource):
    @api.doc("painel_alunos", params={**PAGINA, "status": "Nome de UserStatus"})
    @api.marshal_with(models["pagina_alunos"], code=HTTPStatus.OK)
    @jwt_required()
    def get(self):
        """Alunos da prefeitura, por página. Sem CPF nem endereço."""
        filtros = alunos_query_schema.load(request.args.to_dict())
        return painel_gestor_service.alunos(get_jwt_identity(), filtros), 200


@api.route("/motoristas")
class MotoristasDoPainelResource(Resource):
    @api.doc("painel_motoristas", params=PAGINA)
    @api.marshal_with(models["pagina_motoristas"], code=HTTPStatus.OK)
    @jwt_required()
    def get(self):
        """Motoristas da prefeitura, por página."""
        filtros = pagina_query_schema.load(request.args.to_dict())
        return painel_gestor_service.motoristas(get_jwt_identity(), filtros), 200


@api.route("/veiculos")
class VeiculosDoPainelResource(Resource):
    @api.doc("painel_veiculos", params=PAGINA)
    @api.marshal_with(models["pagina_veiculos"], code=HTTPStatus.OK)
    @jwt_required()
    def get(self):
        """Veículos da prefeitura, por página."""
        filtros = pagina_query_schema.load(request.args.to_dict())
        return painel_gestor_service.veiculos(get_jwt_identity(), filtros), 200


@api.route("/ocorrencias")
class OcorrenciasDoPainelResource(Resource):
    @api.doc(
        "painel_ocorrencias",
        params={**PAGINA, "status": "ABERTA ou RESOLVIDA", "tipo": "Nome de TipoOcorrencia"},
    )
    @api.marshal_with(models["pagina_ocorrencias"], code=HTTPStatus.OK)
    @jwt_required()
    def get(self):
        """Ocorrências da prefeitura e das rotas dela, por página."""
        filtros = ocorrencias_query_schema.load(request.args.to_dict())
        return painel_gestor_service.ocorrencias(get_jwt_identity(), filtros), 200


def _filtros_do_relatorio():
    argumentos = request.args.to_dict()
    argumentos["rota_id"] = request.args.getlist("rota_id")
    return relatorio_query_schema.load(argumentos)


@api.route("/relatorio")
class RelatorioDoPainelResource(Resource):
    @api.doc("painel_relatorio", params={**PERIODO, "rota_id": "Pode repetir; vazio são todas"})
    @api.marshal_with(models["relatorio_do_painel"], code=HTTPStatus.OK)
    @jwt_required()
    def get(self):
        """Totais, presenças por dia e ocorrências por tipo no período."""
        return painel_gestor_service.relatorio(get_jwt_identity(), _filtros_do_relatorio()), 200


@api.route("/relatorio/rotas")
class RelatorioPorRotaResource(Resource):
    @api.doc("painel_relatorio_rotas", params={**PAGINA, **PERIODO, "rota_id": "Pode repetir"})
    @api.marshal_with(models["pagina_relatorio_rotas"], code=HTTPStatus.OK)
    @jwt_required()
    def get(self):
        """Desempenho de cada rota no período, por página."""
        filtros = _filtros_do_relatorio()
        return painel_gestor_service.relatorio_por_rota(get_jwt_identity(), filtros), 200


@api.route("/relatorio/alunos")
class RelatorioPorAlunoResource(Resource):
    @api.doc("painel_relatorio_alunos", params={**PAGINA, **PERIODO, "rota_id": "Pode repetir"})
    @api.marshal_with(models["pagina_relatorio_alunos"], code=HTTPStatus.OK)
    @jwt_required()
    def get(self):
        """Frequência de cada aluno no período, por página."""
        filtros = _filtros_do_relatorio()
        return painel_gestor_service.relatorio_por_aluno(get_jwt_identity(), filtros), 200


@api.route("/viagens/<string:viagem_id>/progresso")
class ProgressoViagemResource(Resource):
    @api.doc("progresso_viagem")
    @api.marshal_list_with(models["ponto_progresso"], code=HTTPStatus.OK)
    @jwt_required()
    def get(self, viagem_id):
        """Obtém o progresso de uma viagem (os pontos fixos visitados)."""
        current_user_id = get_jwt_identity()
        progresso = obter_progresso_viagem(gestor_id=current_user_id, viagem_id=viagem_id)
        return progresso, 200


@api.route("/relatorios/periodo")
class RelatorioPeriodoResource(Resource):
    @api.doc("relatorio_periodo")
    @api.expect(relatorio_parser, validate=True)
    @api.marshal_with(models["relatorio_estatisticas"], code=HTTPStatus.OK)
    @jwt_required()
    def get(self):
        """Gera o relatório operacional de um período."""
        args = relatorio_parser.parse_args()
        current_user_id = get_jwt_identity()

        relatorio = relatorio_periodo_gestor(
            gestor_id=current_user_id, data_inicio=args["data_inicio"], data_fim=args["data_fim"]
        )
        return relatorio, 200


@api.route("/viagens/<string:viagem_id>/trajeto-real")
class TrajetoRealViagemResource(Resource):
    @api.doc("trajeto_real_viagem")
    @api.marshal_list_with(models["ponto_telemetria"], code=200)
    @jwt_required()
    def get(self, viagem_id):
        """Obtém o rastro GPS completo (trajeto real) de uma viagem."""
        current_user_id = get_jwt_identity()
        rastros = obter_telemetria_viagem(gestor_id=current_user_id, viagem_id=viagem_id)
        return rastros, 200

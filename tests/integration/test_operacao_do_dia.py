from datetime import datetime, time, timedelta

import pytest

from app.models.enum import (
    SentidoViagem,
    StatusOcorrencia,
    StatusViagem,
    TipoOcorrencia,
    UserStatus,
)
from app.models.ocorrencia import Ocorrencia
from app.models.rota import HorarioRota
from app.services.operacao_dia_service import FUSO
from tests.factories.rota_factory import RotaFactory
from tests.factories.user_factory import AlunoFactory
from tests.factories.viagem_factory import AlunosConfirmadosFactory, ViagemFactory

HOJE = datetime.now(FUSO).date()


@pytest.fixture()
def criar_viagem(_db, rota):
    def criar(hora, status=StatusViagem.AGENDADA, da_rota=rota, dia=HOJE, atraso=None, **campos):
        horario = HorarioRota(
            rota_id=da_rota.id, horario_saida=time(hora, 0), sentido=SentidoViagem.IDA
        )
        _db.session.add(horario)
        _db.session.flush()
        if atraso is not None:
            saida = datetime.combine(dia, time(hora, 0), tzinfo=FUSO)
            campos["inicio_real"] = saida + timedelta(minutes=atraso)
        viagem = ViagemFactory(horario_rota_id=horario.id, data=dia, status=status, **campos)
        _db.session.add(viagem)
        _db.session.commit()
        return viagem

    return criar


def _confirmar(_db, viagem, prefeitura, quantos, confirmacao=True):
    for _ in range(quantos):
        aluno = AlunoFactory(prefeitura_id=prefeitura.id)
        _db.session.add(aluno)
        _db.session.flush()
        _db.session.add(
            AlunosConfirmadosFactory(
                viagem_id=viagem.id, aluno_id=aluno.id, confirmacao=confirmacao
            )
        )
    _db.session.commit()


def test_resumo_soma_o_dia(_db, gestor, prefeitura, motorista, onibus, criar_viagem):
    completo = {"motorista_id": motorista.user.id, "veiculo_id": onibus.id}
    onibus.capacidade = 40
    pontual = criar_viagem(5, StatusViagem.FINALIZADA, atraso=10, **completo)
    criar_viagem(6, StatusViagem.EM_ANDAMENTO, atraso=11, **completo)
    sem_nada = criar_viagem(12)
    cancelada = criar_viagem(17, StatusViagem.CANCELADA, **completo)
    criar_viagem(7, dia=HOJE - timedelta(days=1), **completo)
    _confirmar(_db, pontual, prefeitura, 3)
    _confirmar(_db, pontual, prefeitura, 1, confirmacao=False)
    _confirmar(_db, sem_nada, prefeitura, 2)
    _confirmar(_db, cancelada, prefeitura, 1)

    resposta = gestor.client.get("/v1/dashboard/dia")

    assert resposta.status_code == 200
    dados = resposta.get_json()
    assert dados["data"] == HOJE.isoformat()
    assert (dados["viagens"], dados["agendadas"], dados["em_andamento"]) == (4, 1, 1)
    assert (dados["finalizadas"], dados["canceladas"]) == (1, 1)
    assert dados["confirmados"] == 5
    assert (dados["confirmados_com_lugar"], dados["lugares"]) == (3, 80)
    assert (dados["no_horario"], dados["iniciadas"]) == (1, 2)
    assert dados["viagens_sem_motorista"] == 1


def test_inicio_sem_motorista_nao_conta_na_pontualidade(gestor, criar_viagem):
    criar_viagem(5, StatusViagem.EM_ANDAMENTO, atraso=57)

    dados = gestor.client.get("/v1/dashboard/dia").get_json()

    assert (dados["iniciadas"], dados["no_horario"]) == (0, 0)


def test_pendencias_de_ocorrencia_e_cadastro(_db, gestor, aluno, other_aluno, prefeitura):
    _db.session.add(AlunoFactory(prefeitura_id=prefeitura.id, status=UserStatus.PENDING_APPROVAL))
    for autor, status in [
        (aluno, StatusOcorrencia.ABERTA),
        (aluno, StatusOcorrencia.RESOLVIDA),
        (other_aluno, StatusOcorrencia.ABERTA),
    ]:
        _db.session.add(
            Ocorrencia(autor_id=autor.user.id, tipo=TipoOcorrencia.ATRASO, status=status)
        )
    _db.session.commit()

    dados = gestor.client.get("/v1/dashboard/dia").get_json()

    assert (dados["ocorrencias_abertas"], dados["cadastros_em_analise"]) == (1, 1)


def test_outra_prefeitura_nao_ve_as_viagens(other_gestor, criar_viagem):
    criar_viagem(5)

    assert other_gestor.client.get("/v1/dashboard/dia").get_json()["viagens"] == 0
    lista = other_gestor.client.get("/v1/dashboard/dia/viagens").get_json()
    assert lista == {"items": [], "total": 0}


@pytest.mark.parametrize("caminho", ["/v1/dashboard/dia", "/v1/dashboard/dia/viagens"])
def test_so_gestor_acessa(aluno, motorista, client, caminho):
    assert aluno.client.get(caminho).status_code == 403
    assert motorista.client.get(caminho).status_code == 403
    assert client.get(caminho).status_code == 401


def test_lista_em_paginas_com_andamento_primeiro(gestor, criar_viagem):
    criar_viagem(5, StatusViagem.FINALIZADA)
    criar_viagem(12)
    criar_viagem(11)
    criar_viagem(13, StatusViagem.EM_ANDAMENTO)

    primeira = gestor.client.get("/v1/dashboard/dia/viagens?limit=3").get_json()
    segunda = gestor.client.get("/v1/dashboard/dia/viagens?limit=3&offset=3").get_json()

    assert [v["horario"] for v in primeira["items"]] == ["13:00", "11:00", "12:00"]
    assert [v["horario"] for v in segunda["items"]] == ["05:00"]
    assert primeira["total"] == segunda["total"] == 4
    assert primeira["items"][0]["motorista"] is None
    assert primeira["items"][0]["lugares"] is None


def test_lista_filtra_por_situacao_rota_e_motorista(
    _db, gestor, motorista, prefeitura, criar_viagem
):
    motorista.user.nome = "Carlos 100% Lima"
    sul = RotaFactory(
        prefeitura_id=prefeitura.id,
        nome="Zona Rural Sul",
        motorista_padrao_id=None,
        veiculo_padrao_id=None,
    )
    _db.session.add(sul)
    _db.session.commit()
    criar_viagem(5, da_rota=sul)
    criar_viagem(6, StatusViagem.FINALIZADA, motorista_id=motorista.user.id)

    def horarios(filtro):
        dados = gestor.client.get("/v1/dashboard/dia/viagens", query_string=filtro).get_json()
        assert dados["total"] == len(dados["items"])
        return [v["horario"] for v in dados["items"]]

    assert horarios({"q": "rural sul"}) == ["05:00"]
    assert horarios({"q": "carlos"}) == ["06:00"]
    assert horarios({"status": "FINALIZADA"}) == ["06:00"]
    # O % digitado é texto, sem virar curinga.
    assert horarios({"q": "%"}) == ["06:00"]


@pytest.mark.parametrize("filtro", ["limit=0", "limit=101", "offset=-1", "status=VOANDO"])
def test_filtro_invalido_da_400(gestor, filtro):
    assert gestor.client.get(f"/v1/dashboard/dia/viagens?{filtro}").status_code == 400


def test_lista_nao_faz_consulta_por_viagem(gestor, criar_viagem, query_counter):
    for hora in range(5, 13):
        criar_viagem(hora)

    with query_counter() as consultas:
        assert gestor.client.get("/v1/dashboard/dia/viagens").status_code == 200

    consultas.assert_at_most(6)

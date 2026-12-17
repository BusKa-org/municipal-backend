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
from app.services.painel_gestor_service import FUSO
from tests.factories.rota_factory import RotaFactory
from tests.factories.user_factory import AlunoFactory
from tests.factories.viagem_factory import AlunosConfirmadosFactory, ViagemFactory

HOJE = datetime.now(FUSO).date()
ONTEM = HOJE - timedelta(days=1)
PERIODO = f"data_inicio={HOJE - timedelta(days=30)}&data_fim={HOJE + timedelta(days=30)}"
LISTAS = ["viagens", "rotas", "alunos", "motoristas", "veiculos", "ocorrencias"]
RELATORIOS = [f"relatorio?{PERIODO}", f"relatorio/rotas?{PERIODO}"]


@pytest.fixture()
def criar_viagem(_db, motorista, onibus):
    """Viagem feita por padrão: com motorista, veículo, 10 km e saída no horário."""

    def criar(da_rota, dia=ONTEM, hora=6, status=StatusViagem.FINALIZADA, atraso=0, **campos):
        horario = HorarioRota(
            rota_id=da_rota.id, horario_saida=time(hora), sentido=SentidoViagem.IDA
        )
        _db.session.add(horario)
        _db.session.flush()
        saida = datetime.combine(dia, time(hora), tzinfo=FUSO)
        dados = {
            "motorista_id": motorista.user.id,
            "veiculo_id": onibus.id,
            "km_real": 10,
            "inicio_real": saida + timedelta(minutes=atraso),
        } | campos
        viagem = ViagemFactory(horario_rota_id=horario.id, data=dia, status=status, **dados)
        _db.session.add(viagem)
        _db.session.commit()
        return viagem

    return criar


@pytest.fixture()
def rota_sul(_db, prefeitura):
    rota = RotaFactory(
        prefeitura_id=prefeitura.id,
        nome="Zona Rural Sul",
        motorista_padrao_id=None,
        veiculo_padrao_id=None,
    )
    _db.session.add(rota)
    _db.session.commit()
    return rota


def _confirmar(_db, viagem, aluno):
    _db.session.add(
        AlunosConfirmadosFactory(viagem_id=viagem.id, aluno_id=aluno.user.id, confirmacao=True)
    )
    _db.session.commit()


@pytest.mark.parametrize("caminho", LISTAS + RELATORIOS)
def test_so_gestor_acessa(aluno, motorista, client, caminho):
    url = f"/v1/dashboard/{caminho}"
    assert aluno.client.get(url).status_code == 403
    assert motorista.client.get(url).status_code == 403
    assert client.get(url).status_code == 401


@pytest.mark.parametrize("caminho", LISTAS + RELATORIOS)
def test_outra_prefeitura_nao_aparece(_db, other_gestor, rota, aluno, criar_viagem, caminho):
    viagem = criar_viagem(rota, dia=HOJE)
    _db.session.add(
        Ocorrencia(autor_id=aluno.user.id, viagem_id=viagem.id, tipo=TipoOcorrencia.ATRASO)
    )
    _db.session.commit()

    dados = other_gestor.client.get(f"/v1/dashboard/{caminho}").get_json()

    if "totais" in dados:
        assert dados["totais"]["previstas"] == 0
        assert dados["por_dia"] == dados["ocorrencias"] == []
    else:
        assert dados == {"items": [], "total": 0}


@pytest.mark.parametrize("caminho", LISTAS)
def test_paginas_invalidas_dao_400(gestor, caminho):
    assert gestor.client.get(f"/v1/dashboard/{caminho}?limit=101").status_code == 400
    assert gestor.client.get(f"/v1/dashboard/{caminho}?offset=-1").status_code == 400


def test_viagens_do_periodo_em_ordem(gestor, rota, criar_viagem):
    criar_viagem(rota, dia=HOJE, hora=12)
    criar_viagem(rota, dia=ONTEM, hora=17)
    criar_viagem(rota, dia=ONTEM, hora=6)
    criar_viagem(rota, dia=ONTEM - timedelta(days=1))

    dados = gestor.client.get(
        f"/v1/dashboard/viagens?data_inicio={ONTEM}&data_fim={HOJE}"
    ).get_json()

    assert [(v["data"], v["horario"]) for v in dados["items"]] == [
        (ONTEM.isoformat(), "06:00"),
        (ONTEM.isoformat(), "17:00"),
        (HOJE.isoformat(), "12:00"),
    ]


@pytest.mark.parametrize(
    "periodo",
    [
        "data_inicio=2026-12-10&data_fim=2026-12-09",
        "data_inicio=2025-01-01&data_fim=2026-12-09",
        "data_inicio=ontem&data_fim=2026-12-09",
    ],
)
def test_periodo_invalido_da_400(gestor, periodo):
    assert gestor.client.get(f"/v1/dashboard/viagens?{periodo}").status_code == 400
    assert gestor.client.get(f"/v1/dashboard/relatorio?{periodo}").status_code == 400


def test_rotas_com_contagens_e_busca(gestor, rota, rota_sul, rota_aluno, horario_rota, rota_ponto):
    dados = gestor.client.get("/v1/dashboard/rotas").get_json()
    por_id = {r["id"]: r for r in dados["items"]}
    completa = por_id[str(rota.id)]
    assert (completa["alunos"], completa["horarios"], completa["paradas"]) == (1, 1, 1)
    assert completa["motorista"] and completa["placa"]
    assert por_id[str(rota_sul.id)]["motorista"] is None

    achadas = gestor.client.get("/v1/dashboard/rotas?q=rural").get_json()
    assert [r["nome"] for r in achadas["items"]] == ["Zona Rural Sul"]


def test_alunos_em_analise_primeiro_e_sem_dados_sensiveis(_db, gestor, prefeitura):
    for nome, status in [("Ana", UserStatus.ACTIVE), ("Zeca", UserStatus.PENDING_APPROVAL)]:
        _db.session.add(AlunoFactory(prefeitura_id=prefeitura.id, nome=nome, status=status))
    _db.session.commit()

    itens = gestor.client.get("/v1/dashboard/alunos").get_json()["items"]

    assert [a["nome"] for a in itens] == ["Zeca", "Ana"]
    assert not {"cpf", "endereco", "cpf_responsavel"} & set(itens[0])
    so_ativos = gestor.client.get("/v1/dashboard/alunos?status=ACTIVE").get_json()
    assert [a["nome"] for a in so_ativos["items"]] == ["Ana"]


def test_ocorrencia_de_aluno_de_fora_chega_ao_dono_da_rota_sem_o_nome(
    _db, gestor, other_aluno, rota, criar_viagem
):
    viagem = criar_viagem(rota)
    _db.session.add(
        Ocorrencia(
            autor_id=other_aluno.user.id,
            viagem_id=viagem.id,
            tipo=TipoOcorrencia.SUPERLOTACAO,
            descricao="Ônibus cheio",
        )
    )
    _db.session.commit()

    dados = gestor.client.get("/v1/dashboard/ocorrencias?tipo=SUPERLOTACAO").get_json()

    assert dados["total"] == 1
    assert dados["items"][0]["autor"] == "Aluno de outro município"
    assert dados["items"][0]["rota"] == rota.nome
    assert gestor.client.get("/v1/dashboard/dia").get_json()["ocorrencias_abertas"] == 1


def test_relatorio_soma_e_separa_por_rota(_db, gestor, aluno, rota, rota_sul, onibus, criar_viagem):
    onibus.capacidade = 20
    feita = criar_viagem(rota, atraso=10)
    _confirmar(_db, feita, aluno)
    criar_viagem(rota, hora=12, atraso=11)
    sem_veiculo = criar_viagem(rota_sul, motorista_id=None, veiculo_id=None, km_real=5.5)
    _confirmar(_db, sem_veiculo, aluno)
    cancelada = criar_viagem(
        rota_sul, hora=12, status=StatusViagem.CANCELADA, inicio_real=None, km_real=None
    )
    _confirmar(_db, cancelada, aluno)
    # Amanhã ainda não é previsão cumprida nem descumprida.
    criar_viagem(rota, dia=HOJE + timedelta(days=1), status=StatusViagem.AGENDADA)
    _db.session.add(
        Ocorrencia(
            autor_id=aluno.user.id, tipo=TipoOcorrencia.ATRASO, status=StatusOcorrencia.RESOLVIDA
        )
    )
    _db.session.commit()

    dados = gestor.client.get(f"/v1/dashboard/relatorio?{PERIODO}").get_json()

    assert dados["totais"] == {
        "previstas": 4,
        "realizadas": 3,
        "canceladas": 1,
        "km": 25.5,
        "presencas": 2,
        "presencas_com_lugar": 1,
        "lugares": 40,
        "iniciadas": 2,
        "no_horario": 1,
    }
    assert dados["por_dia"] == [{"data": ONTEM.isoformat(), "presencas": 2, "canceladas": 1}]
    assert dados["ocorrencias"] == [{"tipo": "ATRASO", "total": 1, "abertas": 0}]

    so_sul = f"/v1/dashboard/relatorio/rotas?{PERIODO}&rota_id={rota_sul.id}"
    linhas = gestor.client.get(so_sul).get_json()
    assert linhas["total"] == 1
    assert linhas["items"][0]["rota"] == "Zona Rural Sul"
    assert (linhas["items"][0]["realizadas"], linhas["items"][0]["canceladas"]) == (1, 1)
    todas = gestor.client.get(f"/v1/dashboard/relatorio/rotas?{PERIODO}&limit=1").get_json()
    assert (len(todas["items"]), todas["total"]) == (1, 2)


def test_listas_nao_fazem_consulta_por_linha(gestor, rota, criar_viagem, query_counter):
    for hora in range(5, 13):
        criar_viagem(rota, hora=hora, dia=HOJE)

    for caminho in LISTAS + RELATORIOS:
        with query_counter() as consultas:
            assert gestor.client.get(f"/v1/dashboard/{caminho}").status_code == 200
        consultas.assert_at_most(6)

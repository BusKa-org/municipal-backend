from datetime import date, datetime, time, timedelta

import pytest

from app.models.enum import SentidoViagem, StatusViagem
from app.models.geo import Ponto
from app.models.gestao import Atividade
from app.models.rota import HorarioRota, PadraoPontosAluno, RotaAluno, RotaPonto
from app.models.viagem import AlunosConfirmados, Viagem, ViagemPonto
from app.services.painel_gestor_service import FUSO
from app.services.viagens_service import _paradas_da_viagem
from tests.factories.viagem_factory import AlunosConfirmadosFactory, ViagemFactory

HOJE = datetime.now(FUSO).date()
AMANHA = date.today() + timedelta(days=1)


@pytest.fixture()
def criar_ponto(_db, prefeitura):
    def criar(nome, na_rota=None, ordem=1, sentido="AMBOS"):
        ponto = Ponto(prefeitura_id=prefeitura.id, apelido=nome, latitude=-7.2, longitude=-35.9)
        _db.session.add(ponto)
        _db.session.flush()
        if na_rota:
            _db.session.add(
                RotaPonto(rota_id=na_rota.id, ponto_id=ponto.id, ordem=ordem, sentido=sentido)
            )
        _db.session.commit()
        return ponto

    return criar


@pytest.fixture()
def criar_viagem(_db):
    def criar(da_rota, pontos=(), dia=AMANHA, status=StatusViagem.AGENDADA, hora=6, **campos):
        horario = HorarioRota(
            rota_id=da_rota.id, horario_saida=time(hora), sentido=SentidoViagem.IDA
        )
        _db.session.add(horario)
        _db.session.flush()
        viagem = ViagemFactory(horario_rota_id=horario.id, data=dia, status=status, **campos)
        _db.session.add(viagem)
        _db.session.flush()
        for ordem, ponto in enumerate(pontos, start=1):
            _db.session.add(ViagemPonto(viagem_id=viagem.id, ponto_id=ponto.id, ordem=ordem))
        _db.session.commit()
        return viagem

    return criar


def _confirmar(_db, viagem, aluno, confirmacao=True, **pontos):
    _db.session.add(
        AlunosConfirmadosFactory(
            viagem_id=viagem.id, aluno_id=aluno.user.id, confirmacao=confirmacao, **pontos
        )
    )
    _db.session.commit()


def _paradas(viagem):
    paradas = ViagemPonto.query.filter_by(viagem_id=viagem.id).order_by(ViagemPonto.ordem)
    return [parada.ponto.apelido for parada in paradas]


def _lista(*pontos):
    itens = []
    for ordem, ponto in enumerate(pontos, start=1):
        itens.append({"ponto_id": str(ponto.id), "ordem": ordem})
    return itens


# ---------- Paradas ----------


@pytest.mark.parametrize(
    ("novas", "atuais", "em_uso", "esperado"),
    [
        (["a", "b"], ["b", "a"], set(), ["a", "b"]),
        (["a", "c"], ["a", "b", "c"], {"b"}, ["a", "b", "c"]),
        (["b"], ["a", "b"], {"a"}, ["a", "b"]),
        (["d"], ["a", "b", "c"], {"a", "b"}, ["a", "b", "d"]),
        (["a"], ["a", "b"], {None}, ["a"]),
    ],
)
def test_parada_retirada_fica_so_enquanto_alguem_usa(novas, atuais, em_uso, esperado):
    assert _paradas_da_viagem(novas, atuais, em_uso) == esperado


def test_paradas_novas_chegam_as_viagens_agendadas(_db, gestor, rota, criar_ponto, criar_viagem):
    a = criar_ponto("A", rota, 1)
    b = criar_ponto("B", rota, 2)
    c = criar_ponto("C")
    agendada = criar_viagem(rota, [a, b])
    andando = criar_viagem(rota, [a, b], HOJE, StatusViagem.EM_ANDAMENTO, hora=7)
    antiga = criar_viagem(rota, [a, b], HOJE - timedelta(days=1), hora=8)

    nova = {"nome": "Praça", "latitude": -7.21, "longitude": -35.88, "ordem": 3, "sentido": "IDA"}
    volta = criar_ponto("Só na volta")
    resposta = gestor.client.post(
        f"/v1/rotas/{rota.id}/pontos",
        json={
            "versao": rota.versao,
            "pontos": _lista(c, a)
            + [nova, {"ponto_id": str(volta.id), "ordem": 4, "sentido": "VOLTA"}],
        },
    )

    assert resposta.status_code == 200
    assert _paradas(agendada) == ["C", "A", "Praça"]
    assert _paradas(andando) == ["A", "B"]
    assert _paradas(antiga) == ["A", "B"]
    assert Atividade.query.one().descricao == f"Alterou as paradas da rota {rota.nome}"


def test_parada_de_quem_confirmou_continua_na_viagem(
    _db, gestor, aluno, rota, criar_ponto, criar_viagem
):
    a, b, c = criar_ponto("A", rota, 1), criar_ponto("B", rota, 2), criar_ponto("C", rota, 3)
    com_aluno = criar_viagem(rota, [a, b, c])
    sem_aluno = criar_viagem(rota, [a, b, c], hora=7)
    _confirmar(_db, com_aluno, aluno, ponto_embarque_id=b.id, ponto_destino_id=c.id)

    gestor.client.post(f"/v1/rotas/{rota.id}/pontos", json={"pontos": _lista(a, c)})

    assert _paradas(com_aluno) == ["A", "B", "C"]
    assert _paradas(sem_aluno) == ["A", "C"]


def test_parada_retirada_sai_dos_pontos_lembrados(
    _db, gestor, aluno, rota, criar_ponto, criar_viagem
):
    a, b = criar_ponto("A", rota, 1), criar_ponto("B", rota, 2)
    horario_id = criar_viagem(rota, [a, b]).horario_rota_id
    _db.session.add(
        RotaAluno(
            rota_id=rota.id,
            aluno_id=aluno.user.id,
            ponto_embarque_padrao_id=a.id,
            ponto_desembarque_padrao_id=b.id,
        )
    )
    _db.session.add(
        PadraoPontosAluno(
            aluno_id=aluno.user.id,
            horario_rota_id=horario_id,
            ponto_embarque_id=a.id,
            ponto_desembarque_id=b.id,
        )
    )
    _db.session.commit()

    # A parada A passa a valer só na volta: some da ida, e o embarque padrão é da ida.
    pontos = [{"ponto_id": str(a.id), "ordem": 1, "sentido": "VOLTA"}] + _lista(b)
    gestor.client.post(f"/v1/rotas/{rota.id}/pontos", json={"pontos": pontos})

    inscricao = RotaAluno.query.one()
    lembrado = PadraoPontosAluno.query.one()
    assert (inscricao.ponto_embarque_padrao_id, inscricao.ponto_desembarque_padrao_id) == (
        None,
        b.id,
    )
    assert (lembrado.ponto_embarque_id, lembrado.ponto_desembarque_id) == (None, b.id)


def test_paradas_com_versao_antiga_sao_recusadas(gestor, rota, ponto, rota_ponto):
    corpo = {"pontos": _lista(ponto), "versao": rota.versao}
    url = f"/v1/rotas/{rota.id}/pontos"

    assert gestor.client.post(url, json=corpo).status_code == 200
    repetida = gestor.client.post(url, json=corpo)

    assert repetida.status_code == 409
    assert repetida.get_json()["error"]["field"] == "versao"


@pytest.mark.parametrize(
    "parada",
    [
        {"nome": "Fora do mapa", "latitude": 95, "longitude": 0},
        {"nome": "", "latitude": -7, "longitude": -35},
        {"nome": "Sem lugar"},
    ],
)
def test_parada_nova_invalida_nao_muda_a_rota(gestor, rota, rota_ponto, parada):
    resposta = gestor.client.post(
        f"/v1/rotas/{rota.id}/pontos", json={"pontos": [{**parada, "ordem": 1}]}
    )

    assert resposta.status_code in (400, 422)
    assert RotaPonto.query.filter_by(rota_id=rota.id).count() == 1


def test_mover_parada_valida_o_lugar_e_entra_no_historico(gestor, ponto):
    url = f"/v1/pontos/{ponto.id}"

    assert gestor.client.put(url, json={"latitude": 91}).status_code in (400, 422)
    assert gestor.client.put(url, json={"apelido": "Nova", "latitude": -7.3}).status_code == 200
    assert Atividade.query.one().descricao.startswith("Alterou a parada")


# ---------- Mapa ----------


def test_mapa_mostra_so_onibus_em_andamento(
    _db, gestor, other_gestor, aluno, rota, criar_ponto, criar_viagem
):
    a = criar_ponto("A", rota, 1)
    andando = criar_viagem(
        rota,
        [a],
        HOJE,
        StatusViagem.EM_ANDAMENTO,
        motorista_lat=-7.21,
        motorista_lon=-35.88,
        motorista_gps_hora=datetime.now(FUSO),
    )
    criar_viagem(rota, [a], HOJE, hora=7)

    lista = gestor.client.get("/v1/dashboard/dia/onibus").get_json()
    detalhe = gestor.client.get(f"/v1/dashboard/viagens/{andando.id}/mapa").get_json()

    assert [item["id"] for item in lista["items"]] == [str(andando.id)]
    assert lista["items"][0]["latitude"] == pytest.approx(-7.21)
    assert detalhe["onibus"]["longitude"] == pytest.approx(-35.88)
    assert [(p["apelido"], p["visitado"]) for p in detalhe["paradas"]] == [("A", False)]
    # Quem olha o mapa faz o app do motorista mandar a posição mais vezes.
    assert _db.session.get(Viagem, andando.id).localizacao_solicitada_em is not None

    assert other_gestor.client.get("/v1/dashboard/dia/onibus").get_json()["total"] == 0
    outro = other_gestor.client.get(f"/v1/dashboard/viagens/{andando.id}/mapa")
    assert outro.status_code == 404
    assert aluno.client.get("/v1/dashboard/dia/onibus").status_code == 403
    assert aluno.client.get(f"/v1/dashboard/viagens/{andando.id}/mapa").status_code == 403


def test_onibus_sem_sinal_aparece_sem_posicao(gestor, rota, criar_viagem):
    viagem = criar_viagem(rota, [], HOJE, StatusViagem.EM_ANDAMENTO)

    item = gestor.client.get("/v1/dashboard/dia/onibus").get_json()["items"][0]
    detalhe = gestor.client.get(f"/v1/dashboard/viagens/{viagem.id}/mapa").get_json()

    assert (item["latitude"], item["longitude"], item["atualizado_em"]) == (None, None, None)
    assert detalhe["onibus"] is None


# ---------- Nova viagem ----------


def test_viagem_extra_em_dia_sem_operacao(gestor, rota, horario_rota):
    corpo = {
        "rota_id": str(rota.id),
        "data": AMANHA.isoformat(),
        "horario_id": str(horario_rota.id),
    }

    assert gestor.client.post("/v1/viagens/", json=corpo).status_code == 201
    viagem = Viagem.query.filter_by(data=AMANHA, horario_rota_id=horario_rota.id).one()
    assert viagem.motorista_id == rota.motorista_padrao_id

    assert gestor.client.post("/v1/viagens/", json=corpo).status_code == 409
    passada = corpo | {"data": (date.today() - timedelta(days=1)).isoformat()}
    assert gestor.client.post("/v1/viagens/", json=passada).status_code in (400, 422)


def test_viagem_extra_recusa_horario_de_outra_rota(_db, gestor, rota, criar_viagem, prefeitura):
    from tests.factories.rota_factory import RotaFactory

    outra = RotaFactory(
        prefeitura_id=prefeitura.id, nome="Outra", motorista_padrao_id=None, veiculo_padrao_id=None
    )
    _db.session.add(outra)
    _db.session.commit()
    horario_id = criar_viagem(outra).horario_rota_id

    corpo = {"rota_id": str(rota.id), "data": AMANHA.isoformat(), "horario_id": str(horario_id)}
    assert gestor.client.post("/v1/viagens/", json=corpo).status_code == 404


# ---------- Frequência ----------


def test_frequencia_por_aluno(_db, gestor, aluno, other_aluno, rota, criar_viagem):
    feita = {"dia": HOJE, "status": StatusViagem.FINALIZADA}
    ida, volta = criar_viagem(rota, **feita), criar_viagem(rota, hora=12, **feita)
    cancelada = criar_viagem(rota, dia=HOJE, status=StatusViagem.CANCELADA, hora=18)
    _confirmar(_db, ida, aluno)
    _confirmar(_db, volta, aluno, confirmacao=False)
    _confirmar(_db, cancelada, aluno)
    _confirmar(_db, ida, other_aluno, confirmacao=False)
    url = f"/v1/dashboard/relatorio/alunos?data_inicio={HOJE}&data_fim={HOJE}"

    da_casa, de_fora = gestor.client.get(url).get_json()["items"]

    assert da_casa["id"] == str(aluno.user.id)
    assert (da_casa["viagens"], da_casa["presencas"], da_casa["dias"]) == (2, 1, 1)
    assert da_casa["ultima"] == HOJE.isoformat()
    assert (de_fora["nome"], de_fora["presencas"], de_fora["ultima"]) == (
        "Aluno de outro município",
        0,
        None,
    )
    nome_de_fora = other_aluno.user.nome
    for item in gestor.client.get(f"{url}&q={nome_de_fora}").get_json()["items"]:
        assert item["id"] != str(other_aluno.user.id)
    assert gestor.client.get(f"{url}&limit=1").get_json()["total"] == 2
    assert aluno.client.get(url).status_code == 403
    assert AlunosConfirmados.query.count() == 4

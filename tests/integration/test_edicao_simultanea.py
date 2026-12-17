"""Duas pessoas mexendo no mesmo cadastro: nada se perde e a mensagem diz o que houve."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from app.models.base import db
from app.models.onibus import Onibus
from app.models.rota import HorarioRota, Rota
from app.services import rotas_service

SEG_A_SEX = ["SEG", "TER", "QUA", "QUI", "SEX"]


def _erro(resposta):
    assert resposta.status_code == 409, resposta.get_json()
    return resposta.get_json()["error"]


def test_nome_de_rota_repetido_e_recusado(gestor, rota):
    repetido = f"  {rota.nome.upper()} "

    erro = _erro(gestor.client.post("/v1/rotas/", json={"nome": repetido}))

    assert erro["message"] == "Já existe uma rota com este nome. Informe outro nome."
    assert erro["field"] == "nome"
    assert Rota.query.count() == 1


def test_outra_prefeitura_pode_usar_o_mesmo_nome(other_gestor, rota):
    assert other_gestor.client.post("/v1/rotas/", json={"nome": rota.nome}).status_code == 201


def test_renomear_para_um_nome_que_existe_e_recusado(gestor, rota):
    gestor.client.post("/v1/rotas/", json={"nome": "Outra"})

    assert (
        _erro(gestor.client.put(f"/v1/rotas/{rota.id}", json={"nome": "outra"}))["field"] == "nome"
    )


def test_dois_gestores_criando_ao_mesmo_tempo_geram_uma_rota(app, gestor):
    gestor_id = str(gestor.user.id)
    juntos = Barrier(2)

    def criar(_):
        with app.app_context():
            juntos.wait(timeout=10)
            try:
                rotas_service.create_rota(gestor_id, {"nome": "Galante"})
                return "criou"
            except Exception as erro:
                return getattr(erro, "field", repr(erro))
            finally:
                db.session.remove()

    with ThreadPoolExecutor(2) as pessoas:
        resultados = sorted(pessoas.map(criar, range(2)))

    assert resultados == ["criou", "nome"]
    assert Rota.query.filter_by(nome="Galante").count() == 1


def test_edicao_com_versao_antiga_nao_apaga_a_mudanca_do_outro(_db, gestor, rota):
    url = f"/v1/rotas/{rota.id}"
    lida = gestor.client.get(url).get_json()["versao"]
    primeira = gestor.client.put(url, json={"nome": "Nome novo", "versao": lida})
    assert primeira.status_code == 200
    assert primeira.get_json()["versao"] == lida + 1

    erro = _erro(gestor.client.put(url, json={"motorista_padrao_id": None, "versao": lida}))

    assert erro["field"] == "versao"
    _db.session.expire_all()
    salva = _db.session.get(Rota, rota.id)
    assert salva.nome == "Nome novo"
    assert salva.motorista_padrao_id is not None


def test_app_antigo_sem_versao_continua_editando(gestor, rota):
    assert gestor.client.put(f"/v1/rotas/{rota.id}", json={"nome": "Do app"}).status_code == 200


def test_onibus_com_versao_antiga_e_recusado(_db, gestor, onibus):
    url = f"/v1/onibus/{onibus.id}"
    lida = gestor.client.get(url).get_json()["versao"]
    assert gestor.client.patch(url, json={"capacidade": 30, "versao": lida}).status_code == 200

    assert (
        _erro(gestor.client.patch(url, json={"capacidade": 50, "versao": lida}))["field"]
        == "versao"
    )

    _db.session.expire_all()
    assert _db.session.get(Onibus, onibus.id).capacidade == 30


@pytest.mark.parametrize("dias,status", [(["SEX", "SAB"], 409), (["SAB"], 201)])
def test_mesma_saida_no_mesmo_dia_e_recusada(gestor, rota, dias, status):
    url = f"/v1/rotas/{rota.id}/horarios"
    saida = {"horario_saida": "06:00", "sentido": "IDA"}
    assert gestor.client.post(url, json=saida | {"dias": SEG_A_SEX}).status_code == 201

    assert gestor.client.post(url, json=saida | {"dias": dias}).status_code == status

    assert HorarioRota.query.count() == (1 if status == 409 else 2)

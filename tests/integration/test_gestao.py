import re
import smtplib
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, time, timedelta
from threading import Barrier

import pytest

from app.models.base import db
from app.models.enum import TipoOcorrencia, UserStatus
from app.models.gestao import Atividade, ConviteGestor
from app.models.ocorrencia import Ocorrencia
from app.models.prefeitura import Prefeitura
from app.models.user import Gestor
from app.services import gestao_service
from tests.factories.user_factory import AlunoFactory, GestorFactory

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 100
CONVITE = {"nome": "Renato Alves", "email": "Renato@Exemplo.gov.br", "master": False}
CADASTRO = {
    "nome": "Renato Alves",
    "cpf": "529.982.247-25",
    "telefone": "83999990000",
    "senha": "transporte-de-galante-2026",
    "aceite_termos": True,
}
PARAMETROS = {
    "orgao_responsavel": "Secretaria de Educação",
    "ocupacao_alta": 80,
    "ocupacao_baixa": 40,
    "tolerancia_minutos": 5,
}


@pytest.fixture()
def master(_db, gestor):
    gestor.user.master = True
    _db.session.commit()
    return gestor


@pytest.fixture()
def colega(_db, prefeitura):
    colega = GestorFactory(prefeitura_id=prefeitura.id, nome="Sônia Freire")
    _db.session.add(colega)
    _db.session.commit()
    return colega


@pytest.fixture()
def emails(monkeypatch):
    enviados = []
    monkeypatch.setattr(
        gestao_service, "send_email", lambda **dados: enviados.append(dados) or True
    )
    monkeypatch.setattr("app.utils.senha_segura.senha_vazada", lambda senha: False)
    return enviados


def _token(email):
    return re.search(r"/gestor/convite/(\S+)", email["body_plain"]).group(1)


def _historico(cliente):
    itens = cliente.get("/v1/gestao/atividades").get_json()["items"]
    return [(a["acao"], a["descricao"], a["detalhe"]) for a in itens]


@pytest.mark.parametrize("caminho", ["gestores", "convites", "atividades"])
def test_so_o_master_ve(gestor, aluno, client, caminho):
    url = f"/v1/gestao/{caminho}"
    assert gestor.client.get(url).status_code == 403
    assert aluno.client.get(url).status_code == 403
    assert client.get(url).status_code == 401


def test_gestor_comum_nao_administra(gestor, colega):
    cliente = gestor.client
    assert cliente.post("/v1/gestao/convites", json=CONVITE).status_code == 403
    assert cliente.delete(f"/v1/gestao/gestores/{colega.id}/acesso").status_code == 403
    assert cliente.put("/v1/gestao/configuracoes", json=PARAMETROS).status_code == 403
    assert cliente.put("/v1/gestao/logo", data=PNG).status_code == 403
    assert cliente.get("/v1/gestao/configuracoes").status_code == 200
    assert cliente.get("/v1/users/me").get_json()["master"] is False


def test_convite_do_envio_ao_primeiro_acesso(master, prefeitura, client, emails):
    assert master.client.post("/v1/gestao/convites", json=CONVITE).status_code == 201
    token = _token(emails[0])
    assert emails[0]["to"] == "renato@exemplo.gov.br"
    assert token not in str([c.token_hash for c in ConviteGestor.query.all()])

    visto = client.get(f"/v1/gestao/aceite/{token}").get_json()
    assert (visto["email"], visto["municipio_nome"]) == ("renato@exemplo.gov.br", prefeitura.nome)
    assert client.post(f"/v1/gestao/aceite/{token}", json=CADASTRO).status_code == 201

    novo = Gestor.query.filter_by(email="renato@exemplo.gov.br").one()
    assert (novo.prefeitura_id, novo.master) == (prefeitura.id, False)
    assert client.post(f"/v1/gestao/aceite/{token}", json=CADASTRO).status_code == 404
    entrada = {"email": novo.email, "password": CADASTRO["senha"]}
    assert client.post("/v1/auth/login", json=entrada).status_code == 200
    assert master.client.get("/v1/gestao/convites").get_json()["total"] == 0


def test_convite_repetido_vencido_e_cancelado(_db, master, client, emails):
    url = "/v1/gestao/convites"
    master.client.post(url, json=CONVITE)
    repetido = master.client.post(url, json=CONVITE)
    assert repetido.status_code == 409
    assert repetido.get_json()["error"]["field"] == "email"

    ConviteGestor.query.update({"expira_em": datetime.now(UTC) - timedelta(minutes=1)})
    _db.session.commit()
    assert client.get(f"/v1/gestao/aceite/{_token(emails[0])}").status_code == 404
    assert master.client.post(url, json=CONVITE).status_code == 201

    aberto = master.client.get(url).get_json()["items"][0]
    assert master.client.delete(f"{url}/{aberto['id']}").status_code == 200
    assert client.get(f"/v1/gestao/aceite/{_token(emails[-1])}").status_code == 404


def test_convite_para_quem_ja_tem_conta(master, aluno, emails):
    convite = CONVITE | {"email": aluno.user.email.upper()}

    assert master.client.post("/v1/gestao/convites", json=convite).status_code == 409
    assert emails == []


def test_email_que_falha_nao_deixa_convite(master, monkeypatch):
    def falhar(**dados):
        raise smtplib.SMTPDataError(550, b"5.4.5 limite diario")

    monkeypatch.setattr(gestao_service, "send_email", falhar)

    resposta = master.client.post("/v1/gestao/convites", json=CONVITE)

    assert resposta.status_code == 503
    assert "5.4.5" not in resposta.get_data(as_text=True)
    assert ConviteGestor.query.count() == Atividade.query.count() == 0


@pytest.mark.parametrize(
    "mudanca", [{"cpf": "111.111.111-11"}, {"senha": "123"}, {"aceite_termos": False}]
)
def test_cadastro_invalido_nao_gasta_o_convite(master, client, emails, mudanca):
    master.client.post("/v1/gestao/convites", json=CONVITE)
    url = f"/v1/gestao/aceite/{_token(emails[0])}"

    assert client.post(url, json=CADASTRO | mudanca).status_code == 400
    assert client.post(url, json=CADASTRO).status_code == 201


def test_remover_acesso_encerra_a_sessao_e_preserva_o_historico(_db, app, client, master, colega):
    from flask_jwt_extended import create_access_token

    with app.app_context():
        sessao = {"Authorization": f"Bearer {create_access_token(identity=str(colega.id))}"}
    client.post("/v1/rotas/", json={"nome": "Rota da Sônia"}, headers=sessao)
    url = f"/v1/gestao/gestores/{colega.id}/acesso"

    # O token conta o tempo em segundos: a remoção precisa valer para um emitido antes dela.
    with pytest.MonkeyPatch.context() as relogio:

        class Depois(datetime):
            @classmethod
            def now(cls, tz=None):
                return datetime.now(tz) + timedelta(seconds=2)

        relogio.setattr(gestao_service, "datetime", Depois)
        assert master.client.delete(url).status_code == 200

    assert client.get("/v1/dashboard/dia", headers=sessao).status_code == 401
    _db.session.expire_all()
    assert _db.session.get(Gestor, colega.id).status == UserStatus.DISABLED
    assert _historico(master.client) == [
        ("EXCLUSAO", "Removeu o acesso de Sônia Freire", colega.email),
        ("CRIACAO", "Criou a rota Rota da Sônia", ""),
    ]
    assert master.client.put(url).status_code == 200
    _db.session.expire_all()
    assert _db.session.get(Gestor, colega.id).status == UserStatus.ACTIVE


def test_master_nao_remove_a_si_mesmo_nem_gestor_de_fora(master, other_gestor):
    url = "/v1/gestao/gestores/{}/acesso"
    assert master.client.delete(url.format(master.user.id)).status_code == 400
    assert master.client.delete(url.format(other_gestor.user.id)).status_code == 404


def test_dois_masters_removendo_um_ao_outro_deixam_um(_db, app, master, colega):
    colega.master = True
    _db.session.commit()
    pares = [(str(master.user.id), str(colega.id)), (str(colega.id), str(master.user.id))]
    juntos = Barrier(2)

    def remover(par):
        with app.app_context():
            juntos.wait(timeout=10)
            try:
                gestao_service.remover_acesso(*par)
                return "removeu"
            except Exception as erro:
                return type(erro).__name__
            finally:
                db.session.remove()

    with ThreadPoolExecutor(2) as pessoas:
        resultados = sorted(pessoas.map(remover, pares))

    assert resultados == ["ForbiddenError", "removeu"]
    assert Gestor.query.filter_by(status=UserStatus.DISABLED).count() == 1


def test_historico_conta_o_que_cada_um_fez(_db, master, prefeitura, motorista, rota, aluno):
    motorista.user.nome = "Beto"
    em_analise = AlunoFactory(
        prefeitura_id=prefeitura.id, nome="Ana", status=UserStatus.PENDING_APPROVAL
    )
    ocorrencia = Ocorrencia(
        autor_id=aluno.user.id, tipo=TipoOcorrencia.ATRASO, descricao="Saiu tarde"
    )
    _db.session.add_all([em_analise, ocorrencia])
    _db.session.commit()
    antiga = rota.nome
    cliente = master.client
    cliente.put(f"/v1/rotas/{rota.id}", json={"nome": "Galante", "motorista_padrao_id": None})
    saida = {"horario_saida": "06:00", "sentido": "IDA", "dias": ["SEG"]}
    cliente.post(f"/v1/rotas/{rota.id}/horarios", json=saida)
    cliente.post("/v1/onibus/", json={"placa": "ABC1D23", "modelo": "Sprinter", "capacidade": 20})
    cliente.post(f"/v1/alunos/{em_analise.id}/aprovar")
    cliente.patch(f"/v1/ocorrencias/{ocorrencia.id}/resolver")
    # Salvar sem mudar nada não entra no histórico.
    cliente.put(f"/v1/rotas/{rota.id}", json={"nome": "Galante"})
    # Ação recusada também não.
    cliente.post("/v1/rotas/", json={"nome": "galante"})

    assert _historico(cliente) == [
        ("ALTERACAO", "Resolveu uma ocorrência", "Saiu tarde"),
        ("APROVACAO", "Aprovou o cadastro de Ana", em_analise.email),
        ("CRIACAO", "Cadastrou o veículo ABC1D23", "Sprinter, 20 lugares"),
        ("ALTERACAO", "Incluiu um horário na rota Galante", "06:00, SEG"),
        (
            "ALTERACAO",
            "Alterou o motorista da rota Galante",
            "Antes: Beto. Depois: não definido",
        ),
        ("ALTERACAO", "Alterou o nome de uma rota", f"Antes: {antiga}. Depois: Galante"),
    ]
    achadas = cliente.get("/v1/gestao/atividades?q=beto&acao=ALTERACAO").get_json()
    assert achadas["total"] == 1
    assert cliente.get("/v1/gestao/atividades?data_fim=2020-01-01").get_json()["total"] == 0


def test_historico_e_de_cada_prefeitura(_db, master, other_gestor, rota):
    other_gestor.user.master = True
    _db.session.commit()
    master.client.put(f"/v1/rotas/{rota.id}", json={"nome": "Nova"})

    assert other_gestor.client.get("/v1/gestao/atividades").get_json()["total"] == 0


def test_acao_de_motorista_nao_entra_no_historico_dos_gestores(motorista):
    motorista.client.post("/v1/rotas/", json={"nome": "Do motorista"})

    assert Atividade.query.count() == 0


def test_configuracoes_mudam_o_calculo_da_pontualidade(_db, master, motorista, rota):
    from app.models.enum import SentidoViagem, StatusViagem
    from app.models.rota import HorarioRota
    from app.services.painel_gestor_service import FUSO, hoje
    from tests.factories.viagem_factory import ViagemFactory

    horario = HorarioRota(rota_id=rota.id, horario_saida=time(6), sentido=SentidoViagem.IDA)
    _db.session.add(horario)
    _db.session.flush()
    _db.session.add(
        ViagemFactory(
            horario_rota_id=horario.id,
            data=hoje(),
            status=StatusViagem.FINALIZADA,
            motorista_id=motorista.user.id,
            inicio_real=datetime.combine(hoje(), time(6, 8), FUSO),
        )
    )
    _db.session.commit()
    periodo = f"data_inicio={hoje()}&data_fim={hoje()}"

    def no_horario():
        relatorio = master.client.get(f"/v1/dashboard/relatorio?{periodo}").get_json()
        dia = master.client.get("/v1/dashboard/dia").get_json()
        return relatorio["totais"]["no_horario"], dia["no_horario"]

    assert no_horario() == (1, 1)
    salvo = master.client.put("/v1/gestao/configuracoes", json=PARAMETROS)
    assert salvo.get_json() == PARAMETROS | {"logo_versao": None}
    assert no_horario() == (0, 0)
    assert len(_historico(master.client)) == 4


@pytest.mark.parametrize(
    "mudanca", [{"ocupacao_baixa": 80}, {"ocupacao_alta": 101}, {"tolerancia_minutos": -1}]
)
def test_configuracao_invalida(master, mudanca):
    assert (
        master.client.put("/v1/gestao/configuracoes", json=PARAMETROS | mudanca).status_code == 400
    )


def test_logo_envia_mostra_e_remove(master, other_gestor):
    url = "/v1/gestao/logo"
    assert master.client.get(url).status_code == 404
    enviada = master.client.put(url, data=PNG)
    assert enviada.get_json()["logo_versao"]

    vista = master.client.get(url)
    assert (vista.data, vista.mimetype) == (PNG, "image/png")
    assert vista.headers["X-Content-Type-Options"] == "nosniff"
    assert other_gestor.client.get(url).status_code == 404

    assert master.client.delete(url).get_json()["logo_versao"] is None
    assert Prefeitura.query.filter(Prefeitura.logo.isnot(None)).count() == 0


@pytest.mark.parametrize("arquivo", [b"", b"<svg onload=alert(1)>", PNG + b"0" * 1024 * 1024])
def test_logo_recusada(master, arquivo):
    assert master.client.put("/v1/gestao/logo", data=arquivo).status_code == 400

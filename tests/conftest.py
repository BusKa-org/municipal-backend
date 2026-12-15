import os
from datetime import UTC, date, datetime, timedelta

import pytest
from buska_core.testing import Actor, AuthenticatedClient, require_test_database
from flask_jwt_extended import create_access_token
from sqlalchemy import text

from app import create_app
from app.models.base import db
from app.models.enum import DiaDaSemana, SentidoViagem, StatusViagem, TipoInstituicao, UserStatus
from app.models.geo import Instituicao, Ponto
from tests.factories.geo_factory import PontoFactory
from tests.factories.onibus_factory import OnibusFactory
from tests.factories.prefeitura_factory import PrefeituraFactory
from tests.factories.rota_factory import (
    DiasOperacaoFactory,
    HorarioRotaFactory,
    RotaAlunoFactory,
    RotaFactory,
    RotaPontoFactory,
)
from tests.factories.user_factory import AlunoFactory, GestorFactory, MotoristaFactory
from tests.factories.viagem_factory import AlunosConfirmadosFactory, ViagemFactory

# O plugin buska_core.testing (query_counter) entra pelo `-p` do addopts no pyproject.toml.


# A suíte nunca deve iniciar o scheduler. A variável pode vazar do shell do dev.
os.environ.pop("RUN_SCHEDULER", None)

# Nome do banco que a suíte pode destruir. Todo teste roda contra Postgres real
# e o fixture `_db` faz `drop_all()` no fim de cada um.
TEST_DB_NAME = os.getenv("TEST_DB_NAME", "buska_test")
# Cada worker do xdist (pytest -n) usa o próprio banco: o `_db` apaga as tabelas a cada teste.
if os.getenv("PYTEST_XDIST_WORKER"):
    TEST_DB_NAME += "_" + os.environ["PYTEST_XDIST_WORKER"]

# O alvo precisa ser definido antes de `create_app()`. O Flask-SQLAlchemy lê a
# URI dentro de `init_app()`, então um `config.update()` depois da criação do
# app não religa a engine: escreve no config e a conexão continua na URI antiga.
# `load_dotenv()` não sobrescreve variável já presente no ambiente, então esta
# linha vence o `DB_NAME` do `.env`.
os.environ["DB_NAME"] = TEST_DB_NAME


@pytest.fixture(autouse=True)
def _sem_consulta_de_senha_vazada(monkeypatch):
    """A suíte não consulta o Have I Been Pwned: nada de rede nem de serviço de terceiros."""
    monkeypatch.setattr("buska_core.auth.passwords.is_password_breached", lambda *a, **kw: False)


@pytest.fixture(scope="session")
def app():
    app = create_app()
    app.config.update(
        TESTING=True,
        DEBUG=True,
        JWT_SECRET_KEY="change_this_secret_key_use_long_random_string",
        SQLALCHEMY_TRACK_MODIFICATIONS=False,
        # The suite logs in many times in a row; the limiter has its own tests.
        RATELIMIT_ENABLED=False,
    )
    return app


class PushFalso:
    """Troca o FcmPushSender: guarda o que seria enviado ao Firebase."""

    def __init__(self):
        self.enviados = []

    def send(self, token, title, body):
        self.enviados.append((token, title, body))

    def send_data(self, token, data, collapse_key):
        self.enviados.append((token, data, collapse_key))


@pytest.fixture()
def push(app, monkeypatch):
    falso = PushFalso()
    monkeypatch.setitem(app.extensions, "push_sender", falso)
    return falso


@pytest.fixture()
def _db(app):
    with app.app_context():
        # Confere o alvo real da engine, não o config: a divergência já apagou o banco de dev.
        require_test_database(db.engine, TEST_DB_NAME)
        # A busca de instituições usa estas extensões (a migração cria no banco real).
        db.session.execute(text("CREATE EXTENSION IF NOT EXISTS unaccent"))
        db.session.execute(text("CREATE EXTENSION IF NOT EXISTS pg_trgm"))
        db.session.commit()
        db.create_all()
        yield db
        db.session.remove()
        db.drop_all()


@pytest.fixture()
def db_engine(_db):
    """Engine que o `query_counter` do buska_core.testing escuta."""
    return _db.engine


@pytest.fixture()
def client(app, _db):
    return app.test_client()


@pytest.fixture()
def prefeitura(_db):
    p = PrefeituraFactory()
    _db.session.add(p)
    _db.session.commit()
    return p


@pytest.fixture()
def other_prefeitura(_db):
    p = PrefeituraFactory()
    _db.session.add(p)
    _db.session.commit()
    return p


@pytest.fixture()
def gestor(client, app, _db, prefeitura):
    u = GestorFactory(prefeitura_id=prefeitura.id)
    _db.session.add(u)
    _db.session.commit()

    with app.app_context():
        token = create_access_token(identity=str(u.id))

    headers = {"Authorization": f"Bearer {token}"}
    return Actor(user=u, headers=headers, client=AuthenticatedClient(client, headers))


@pytest.fixture()
def other_gestor(client, app, _db, other_prefeitura):
    u = GestorFactory(prefeitura_id=other_prefeitura.id)
    _db.session.add(u)
    _db.session.commit()

    with app.app_context():
        token = create_access_token(identity=str(u.id))

    headers = {"Authorization": f"Bearer {token}"}
    return Actor(user=u, headers=headers, client=AuthenticatedClient(client, headers))


@pytest.fixture()
def aluno(client, app, _db, prefeitura):
    u = AlunoFactory(prefeitura_id=prefeitura.id)
    _db.session.add(u)
    _db.session.commit()

    with app.app_context():
        token = create_access_token(identity=str(u.id))

    headers = {"Authorization": f"Bearer {token}"}
    return Actor(user=u, headers=headers, client=AuthenticatedClient(client, headers))


@pytest.fixture()
def ponto_instituicao(_db, prefeitura):
    p = Ponto(prefeitura_id=prefeitura.id, latitude=-7.3, longitude=-35.7, apelido="Escola")
    _db.session.add(p)
    _db.session.commit()
    return p


@pytest.fixture()
def aluno_com_instituicao(_db, prefeitura, aluno, ponto_instituicao):
    """O mesmo `aluno`, agora estudando numa instituição que tem ponto de parada."""
    inst = Instituicao(
        fonte="MANUAL",
        codigo_externo="INST-CONFTEST",
        nome="Escola Conftest",
        tipo=TipoInstituicao.ESCOLA_PUBLICA,
        uf="PB",
        prefeitura_id=prefeitura.id,
        ponto_id=ponto_instituicao.id,
    )
    _db.session.add(inst)
    _db.session.flush()
    aluno.user.instituicao_id = inst.id
    _db.session.commit()
    return aluno


@pytest.fixture()
def aluno_pending(client, app, _db, prefeitura):
    u = AlunoFactory(prefeitura_id=prefeitura.id)
    u.status = UserStatus.PENDING_SIGNUP
    u.signup_completed_at = None
    _db.session.add(u)
    _db.session.commit()

    with app.app_context():
        token = create_access_token(identity=str(u.id))

    headers = {"Authorization": f"Bearer {token}"}
    return Actor(user=u, headers=headers, client=AuthenticatedClient(client, headers))


@pytest.fixture()
def other_aluno(client, app, _db, other_prefeitura):
    u = AlunoFactory(prefeitura_id=other_prefeitura.id)
    _db.session.add(u)
    _db.session.commit()

    with app.app_context():
        token = create_access_token(identity=str(u.id))

    headers = {"Authorization": f"Bearer {token}"}
    return Actor(user=u, headers=headers, client=AuthenticatedClient(client, headers))


@pytest.fixture()
def ponto(_db, prefeitura):
    p = PontoFactory(prefeitura_id=prefeitura.id)
    _db.session.add(p)
    _db.session.commit()
    return p


@pytest.fixture()
def motorista(client, app, _db, prefeitura):
    m = MotoristaFactory(prefeitura_id=prefeitura.id)
    _db.session.add(m)
    _db.session.commit()

    with app.app_context():
        token = create_access_token(identity=str(m.id))

    headers = {"Authorization": f"Bearer {token}"}
    return Actor(user=m, headers=headers, client=AuthenticatedClient(client, headers))


@pytest.fixture()
def other_motorista(client, app, _db, other_prefeitura):
    m = MotoristaFactory(prefeitura_id=other_prefeitura.id)
    _db.session.add(m)
    _db.session.commit()

    with app.app_context():
        token = create_access_token(identity=str(m.id))

    headers = {"Authorization": f"Bearer {token}"}
    return Actor(user=m, headers=headers, client=AuthenticatedClient(client, headers))


@pytest.fixture()
def onibus(_db, prefeitura):
    o = OnibusFactory(prefeitura_id=prefeitura.id)
    _db.session.add(o)
    _db.session.commit()
    return o


@pytest.fixture()
def rota(_db, prefeitura, motorista, onibus):
    r = RotaFactory(
        prefeitura_id=prefeitura.id,
        motorista_padrao_id=motorista.user.id,
        veiculo_padrao_id=onibus.id,
    )
    _db.session.add(r)
    _db.session.commit()
    return r


@pytest.fixture()
def horario_rota(_db, rota):
    h = HorarioRotaFactory(rota_id=rota.id, sentido=SentidoViagem.IDA)
    _db.session.add(h)
    _db.session.commit()
    return h


@pytest.fixture()
def dia_operacao(_db, horario_rota):
    d = DiasOperacaoFactory(horario_rota_id=horario_rota.id, dia=DiaDaSemana.SEG)
    _db.session.add(d)
    _db.session.commit()
    return d


@pytest.fixture()
def dia_operacao_quarta(_db, horario_rota):
    d = DiasOperacaoFactory(horario_rota_id=horario_rota.id, dia=DiaDaSemana.QUA)
    _db.session.add(d)
    _db.session.commit()
    return d


@pytest.fixture()
def rota_ponto(_db, rota, ponto):
    rp = RotaPontoFactory(rota_id=rota.id, ponto_id=ponto.id, ordem=1)
    _db.session.add(rp)
    _db.session.commit()
    return rp


@pytest.fixture()
def rota_aluno(_db, rota, aluno):
    ra = RotaAlunoFactory(rota_id=rota.id, aluno_id=aluno.user.id)
    _db.session.add(ra)
    _db.session.commit()
    return ra


@pytest.fixture()
def viagem_futura_agendada_com_motorista(_db, horario_rota, motorista):
    v = ViagemFactory(
        horario_rota_id=horario_rota.id,
        data=date.today() + timedelta(days=7),
        status=StatusViagem.AGENDADA,
        motorista_id=motorista.user.id,
    )
    _db.session.add(v)
    _db.session.commit()
    return v


@pytest.fixture()
def viagem_hoje_agendada_com_motorista(_db, horario_rota, motorista):
    v = ViagemFactory(
        horario_rota_id=horario_rota.id,
        data=date.today(),
        status=StatusViagem.AGENDADA,
        motorista_id=motorista.user.id,
    )
    _db.session.add(v)
    _db.session.commit()
    return v


@pytest.fixture()
def viagem_futura_iniciada_com_motorista(_db, horario_rota, motorista):
    v = ViagemFactory(
        horario_rota_id=horario_rota.id,
        data=date.today() + timedelta(days=7),
        status=StatusViagem.EM_ANDAMENTO,
        motorista_id=motorista.user.id,
        inicio_real=datetime.now(UTC),
    )
    _db.session.add(v)
    _db.session.commit()
    return v


@pytest.fixture()
def confirmacao_aluno(_db, viagem_futura_agendada_com_motorista, aluno, ponto):
    conf = AlunosConfirmadosFactory(
        viagem_id=viagem_futura_agendada_com_motorista.id,
        aluno_id=aluno.user.id,
        confirmacao=False,
        ponto_embarque_id=None,
        ponto_destino_id=None,
    )
    _db.session.add(conf)
    _db.session.commit()
    return conf

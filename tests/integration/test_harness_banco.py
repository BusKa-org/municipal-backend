"""Tests for the harness itself: which database the suite runs against.

It exists because of a real bug in the test harness. `tests/conftest.py` set
`SQLALCHEMY_DATABASE_URI="sqlite://"` after `create_app()`, Flask-SQLAlchemy had already
read the URI inside `init_app()` and the engine still pointed at the development
Postgres. The config said one thing, the connection did another, and the `_db`
fixture's `drop_all()` wiped the dev database on every run.

Each test here asserts the engine's **real** target. A mismatch between `app.config`
and `db.engine.url` is what must stay visible.
"""

import pytest

from tests.conftest import TEST_DB_NAME

pytestmark = pytest.mark.integration


def test_suite_roda_em_postgres(_db):
    assert _db.engine.dialect.name == "postgresql"


def test_engine_aponta_para_o_banco_de_teste(_db):
    assert _db.engine.url.database == TEST_DB_NAME


def test_engine_nao_aponta_para_o_banco_de_desenvolvimento(_db):
    assert _db.engine.url.database != "buska_db"


def test_config_e_engine_concordam(app, _db):
    """The config must describe the connection that really exists."""
    assert app.config["SQLALCHEMY_DATABASE_URI"] == _db.engine.url.render_as_string(
        hide_password=False
    )

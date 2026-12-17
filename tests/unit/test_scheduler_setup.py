from pathlib import Path

import pytest
from apscheduler.schedulers.background import BackgroundScheduler

from app.tasks.jobs import registrar_jobs

REPO_ROOT = Path(__file__).parents[2]

# Variables that must reach the production containers. Missing FLASK_ENV was the
# root cause of the scheduler never running on the VM.
ENV_OBRIGATORIAS = [
    "FLASK_ENV",
    "TZ",
    "RUN_SCHEDULER",
    "FIREBASE_CREDENTIALS",
    "CORS_ORIGINS",
    "FRONTEND_URL",
    "MAIL_SERVER",
]

JOBS_ESPERADOS = {
    "job_24h",
    "job_10min",
    "job_viagens_semanais",
    "job_convites",
    "job_expirar_viagens",
    "job_viagens_em_andamento",
}


@pytest.fixture()
def sched():
    # Never started: the jobs sit in the pending list, which get_jobs() also returns.
    scheduler = BackgroundScheduler()
    registrar_jobs(scheduler.add_job)
    return scheduler


def test_registra_todos_os_jobs(sched):
    assert {job.id for job in sched.get_jobs()} == JOBS_ESPERADOS


def test_geracao_de_viagens_roda_todo_dia(sched):
    """Idempotent job with a 14-day window: running daily recovers from a missed run."""
    trigger = sched.get_job("job_viagens_semanais").trigger
    campos = {campo.name: str(campo) for campo in trigger.fields}
    assert campos["day_of_week"] == "*"
    assert campos["hour"] == "2"
    assert campos["minute"] == "0"
    assert str(trigger.timezone) == "America/Sao_Paulo"


def test_compose_de_producao_repassa_env_obrigatorias():
    # Read as text, no yaml dependency. Switch to yaml.safe_load if we ever need to assert
    # things per service.
    texto = (REPO_ROOT / "docker-compose.prod.yml").read_text()

    ausentes = [chave for chave in ENV_OBRIGATORIAS if f"{chave}:" not in texto]

    assert not ausentes, f"faltando em docker-compose.prod.yml: {ausentes}"


def test_compose_de_producao_tem_servico_scheduler():
    texto = (REPO_ROOT / "docker-compose.prod.yml").read_text()

    assert "buska_scheduler" in texto
    assert "app.scheduler_main" in texto

"""BusKá periodic jobs. buska_core.scheduler starts, pauses and shares the scheduler.

Only the process with RUN_SCHEDULER on calls `registrar_jobs`; the API workers start with
the scheduler paused and only write to the shared jobstore (proximity auto check-in).
No job gets `args=[app]`: the jobstore pickles them and the tasks use `scheduler.app`.
"""

from collections.abc import Callable
from datetime import datetime

from apscheduler.triggers.cron import CronTrigger

from app.tasks.agendamento_tasks import job_gerar_viagens_semanais
from app.tasks.andamento_tasks import vigiar_viagens_em_andamento
from app.tasks.convite_tasks import job_convites
from app.tasks.expiracao_tasks import cancelar_viagens_nao_realizadas
from app.tasks.notificacao_tasks import verificar_viagens_10min, verificar_viagens_24h


def registrar_jobs(add_job: Callable[..., object]) -> None:
    # 10-hour reminder: running every 10 minutes sends it close to the right time.
    add_job(id="job_24h", func=verificar_viagens_24h, trigger="interval", minutes=10)
    add_job(id="job_10min", func=verificar_viagens_10min, trigger="interval", minutes=10)
    add_job(id="job_convites", func=job_convites, trigger="interval", minutes=1, max_instances=1)
    # A scheduled trip that didn't leave for 24 hours becomes cancelled (not done).
    add_job(
        id="job_expirar_viagens",
        func=cancelar_viagens_nao_realizadas,
        trigger="interval",
        hours=12,
        # Also runs at startup: every deploy restarts the scheduler and would reset the 12-hour count.
        next_run_time=datetime.now(),
    )
    # Warns the driver stopped for 15 minutes and ends the trip past 5 hours.
    add_job(
        id="job_viagens_em_andamento",
        func=vigiar_viagens_em_andamento,
        trigger="interval",
        minutes=5,
        max_instances=1,
    )
    # Daily, not weekly: generation is idempotent and covers 14 days ahead, so running every
    # day recovers by itself from a missed run.
    add_job(
        id="job_viagens_semanais",
        func=job_gerar_viagens_semanais,
        trigger=CronTrigger(hour=2, minute=0, timezone="America/Sao_Paulo"),
    )

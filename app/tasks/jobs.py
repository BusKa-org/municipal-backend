"""Jobs periódicos do BusKá. Quem liga, pausa e compartilha o scheduler é o buska_core.scheduler.

Só o processo com RUN_SCHEDULER ligado chama `registrar_jobs`; os workers da API sobem com o
scheduler pausado e só gravam no jobstore compartilhado (auto-checkin por proximidade).
Nenhum job recebe `args=[app]`: o jobstore serializa por pickle e as tasks usam `scheduler.app`.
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
    # Lembrete de 10 horas: de 10 em 10 minutos ele sai perto da hora certa.
    add_job(id="job_24h", func=verificar_viagens_24h, trigger="interval", minutes=10)
    add_job(id="job_10min", func=verificar_viagens_10min, trigger="interval", minutes=10)
    add_job(id="job_convites", func=job_convites, trigger="interval", minutes=1, max_instances=1)
    # Viagem agendada que ficou 24 horas sem sair vira cancelada (não realizada).
    add_job(
        id="job_expirar_viagens",
        func=cancelar_viagens_nao_realizadas,
        trigger="interval",
        hours=12,
        # Roda também na subida: todo deploy reinicia o agendador e zeraria a contagem das 12 horas.
        next_run_time=datetime.now(),
    )
    # Avisa o motorista parado há 15 minutos e encerra a viagem que passou de 5 horas.
    add_job(
        id="job_viagens_em_andamento",
        func=vigiar_viagens_em_andamento,
        trigger="interval",
        minutes=5,
        max_instances=1,
    )
    # Diário, e não semanal: a geração é idempotente e cobre 14 dias à frente, então rodar
    # todo dia recupera sozinho de uma execução perdida.
    add_job(
        id="job_viagens_semanais",
        func=job_gerar_viagens_semanais,
        trigger=CronTrigger(hour=2, minute=0, timezone="America/Sao_Paulo"),
    )

"""Entrypoint do container de scheduler: roda os jobs de background, sem HTTP.

A API sobe com 4 workers do gunicorn; se cada um iniciasse o próprio scheduler,
as notificações sairiam duplicadas. Por isso os jobs vivem aqui, em um processo
só, e os workers da API sobem com RUN_SCHEDULER desligado.
"""

from buska_core.scheduler import run_scheduler_forever

from app import create_app

if __name__ == "__main__":
    run_scheduler_forever(create_app)

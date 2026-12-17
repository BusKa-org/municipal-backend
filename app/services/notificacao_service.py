"""Notification service - management notifications for users."""

import logging
from typing import Any

from buska_core.exceptions import ForbiddenError, NotFoundError, ValidationError
from buska_core.notifications import NotificationService
from buska_core.transaction import transactional
from flask import current_app

from app.extensions import audit_logger
from app.models.base import db
from app.models.enum import StatusViagem, UserRole
from app.models.notificacao import Notificacao
from app.models.rota import Rota, RotaAluno
from app.models.user import User
from app.models.viagem import AlunosConfirmados, Viagem

logger = logging.getLogger(__name__)


def _inbox() -> NotificationService:
    # db.session() is the real Session: push_after_commit doesn't work on the scoped_session proxy.
    return NotificationService(db.session(), Notificacao, current_app.extensions["push_sender"])


class NotificacaoService:

    @staticmethod
    def _criar_notificacao_interna(usuario_id: str, titulo: str, mensagem: str) -> Notificacao:
        """Adds the notice to the session (the caller commits); the push goes out only after commit."""
        usuario = db.session.get(User, usuario_id)
        return _inbox().create(usuario_id, titulo, mensagem, getattr(usuario, "fcm_token", None))

    @staticmethod
    def enviar_push_so_dados(usuario: User, dados: dict[str, str], collapse_key: str) -> None:
        """Silent FCM push (no `notification`), high priority. Never raises."""
        _inbox().push_data(usuario.fcm_token, dados, collapse_key)

    @staticmethod
    def notificar_por_gestor(user_id: str, dados: dict[str, Any]) -> dict[str, Any]:
        user = db.session.get(User, user_id)
        if not user:
            raise ForbiddenError("Usuário não encontrado.")

        viagem_id = dados.get("viagem_id")

        # Motoristas can broadcast to their own active trip only
        if user.role == UserRole.MOTORISTA:
            if not viagem_id:
                raise ForbiddenError("Motoristas devem informar viagem_id para enviar avisos.")
            viagem = db.session.get(Viagem, viagem_id)
            if not viagem or str(viagem.motorista_id) != str(user_id):
                raise ForbiddenError(
                    "Você só pode enviar avisos para viagens que você está conduzindo."
                )
            if viagem.status != StatusViagem.EM_ANDAMENTO:
                raise ForbiddenError("Você só pode enviar avisos durante uma viagem em andamento.")
        elif user.role != UserRole.GESTOR:
            raise ForbiddenError("Apenas gestores ou motoristas podem enviar comunicados.")

        titulo = dados.get("titulo")
        mensagem = dados.get("mensagem")
        # A driver only notifies their own trip: rota_id can't widen the audience.
        rota_id = dados.get("rota_id") if user.role == UserRole.GESTOR else None
        viagem_id = dados.get("viagem_id")

        if not titulo or not mensagem:
            raise ValidationError("Título e mensagem são obrigatórios.")

        # The target route or trip must belong to the sender's prefeitura. The audience is whoever is
        # subscribed to it, even students from another prefeitura (when the gestor allows it).
        if rota_id:
            rota = db.session.get(Rota, rota_id)
            if rota is None or rota.prefeitura_id != user.prefeitura_id:
                raise NotFoundError("Rota não encontrada.")
        elif viagem_id:
            viagem_alvo = db.session.get(Viagem, viagem_id)
            horario = viagem_alvo.horario_rota if viagem_alvo else None
            if horario is None or horario.rota.prefeitura_id != user.prefeitura_id:
                raise NotFoundError("Viagem não encontrada.")

        usuarios_notificados = set()

        if rota_id:
            inscricoes = RotaAluno.query.filter_by(rota_id=rota_id).all()
            for insc in inscricoes:
                usuarios_notificados.add(insc.aluno_id)
        elif viagem_id:
            confirmados = AlunosConfirmados.query.filter_by(
                viagem_id=viagem_id, confirmacao=True
            ).all()
            for conf in confirmados:
                usuarios_notificados.add(conf.aluno_id)
        else:
            raise ValidationError("Informe o ID de uma rota (rota_id) ou viagem (viagem_id).")

        if not usuarios_notificados:
            raise NotFoundError("Nenhum aluno encontrado para receber este aviso.")

        with transactional(db.session):
            for aluno_id in usuarios_notificados:
                NotificacaoService._criar_notificacao_interna(aluno_id, titulo, mensagem)

        audit_logger.log_user_action(
            action="enviar_notificacao_massa", user_id=user_id, resource_type="notificacao"
        )

        return {
            "message": f"Notificação enviada para {len(usuarios_notificados)} aluno(s) com sucesso."
        }

    @staticmethod
    def listar_notificacoes(
        user_id: str, limit: int = 30, offset: int = 0, estado: str = "todas"
    ) -> list[Notificacao]:
        """Lists the logged-in user's notices, newest first, paginated.

        `estado`: "todas", "nao_lidas" or "lidas".
        """
        lida = {"nao_lidas": False, "lidas": True}.get(estado)
        return _inbox().list(user_id, limit, offset, read=lida)

    @staticmethod
    def contar_nao_lidas(user_id: str) -> int:
        """How many notices the user hasn't read yet (for the badge, without fetching the list)."""
        return _inbox().unread_count(user_id)

    @staticmethod
    def marcar_lida(user_id: str, notificacao_id: str) -> dict[str, str]:
        _inbox().mark_read(user_id, notificacao_id)
        return {"message": "Notificação marcada como lida."}

    @staticmethod
    def excluir(user_id: str, notificacao_id: str) -> dict[str, str]:
        _inbox().delete(user_id, notificacao_id)
        return {"message": "Notificação excluída."}

    @staticmethod
    def excluir_todas(user_id: str) -> dict[str, str]:
        _inbox().delete_all(user_id)
        return {"message": "Notificações excluídas."}

    @staticmethod
    def notificar_alunos_viagem_iniciada(viagem_id: str) -> None:
        """Announces departure: students who confirmed follow the trip, the route's other students
        are invited to confirm presence."""
        # Savepoint, not commit: the caller (`controlar_viagem`) commits, and a failure here
        # undoes only the notices, never the trip start.
        # Flush outside the try: begin_nested would do this flush and swallow a trip error.
        db.session.flush()
        try:
            with db.session.begin_nested():
                confirmados = AlunosConfirmados.query.filter_by(
                    viagem_id=viagem_id, confirmacao=True
                ).all()

                ja_avisados = set()
                for conf in confirmados:
                    ja_avisados.add(conf.aluno_id)
                    NotificacaoService._criar_notificacao_interna(
                        usuario_id=conf.aluno_id,
                        titulo="🚌 Viagem Iniciada!",
                        mensagem="O motorista acabou de iniciar a rota. Acompanhe o trajeto no aplicativo!",
                    )

                viagem = db.session.get(Viagem, viagem_id)
                if viagem is not None and viagem.horario_rota is not None:
                    hora = viagem.horario_rota.horario_saida.strftime("%H:%M")
                    inscricoes = RotaAluno.query.filter_by(
                        rota_id=viagem.horario_rota.rota_id
                    ).all()
                    for inscricao in inscricoes:
                        if inscricao.aluno_id in ja_avisados:
                            continue
                        aluno = db.session.get(User, inscricao.aluno_id)
                        if not aluno or not getattr(aluno, "receber_notificacoes", True):
                            continue
                        NotificacaoService._criar_notificacao_interna(
                            usuario_id=inscricao.aluno_id,
                            titulo="🚌 O ônibus saiu",
                            mensagem=(
                                f"A viagem das {hora} começou. "
                                "Confirme a sua presença para acompanhar o ônibus no mapa."
                            ),
                        )
        except Exception as e:
            # Type only: the error message may carry student data.
            logger.error("Falha ao notificar início da viagem %s: %s", viagem_id, type(e).__name__)

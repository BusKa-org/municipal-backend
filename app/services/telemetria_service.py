"""App usage telemetry: receives event batches, cleans what can't be kept and saves them.

Only event names and numbers or short texts get in (screen, time, result). Never typed
text, name, e-mail, CPF or coordinates: the app doesn't send them and the service drops keys
and values outside the format. Events are kept while the demo analysis lasts.
"""

import json
import re
from datetime import UTC, datetime, timedelta
from typing import Any

from buska_core.exceptions import ValidationError
from buska_core.transaction import transactional

from app.models.base import db
from app.models.telemetria import EventoTelemetria
from app.models.user import User

MAX_EVENTOS_POR_LOTE = 50
TIPOS = {"tela", "acao", "erro", "api", "gps", "sessao", "toque"}
MAX_CHAVES_DE_PROPS = 20
MAX_TEXTO = 120
MAX_BYTES_DE_PROPS = 2000
PADRAO_NOME = re.compile(r"^[a-z0-9_.:\-/]{1,80}$")
PADRAO_CHAVE = re.compile(r"^[a-z0-9_]{1,40}$")
# The device clock may be wrong: outside this window the arrival time is used.
JANELA_PASSADO = timedelta(days=1)
JANELA_FUTURO = timedelta(minutes=5)


def _texto(valor: Any, limite: int) -> str | None:
    if valor is None:
        return None
    texto = str(valor).strip()
    if not texto:
        return None
    return texto[:limite]


def _limpar_props(props: Any) -> dict[str, Any] | None:
    """Only simple keys and scalar values. Nested, lists and excess are dropped."""
    if not isinstance(props, dict):
        return None
    limpo: dict[str, Any] = {}
    for chave, valor in props.items():
        if len(limpo) >= MAX_CHAVES_DE_PROPS:
            break
        if not isinstance(chave, str) or not PADRAO_CHAVE.match(chave):
            continue
        if isinstance(valor, bool) or isinstance(valor, int) or isinstance(valor, float):
            limpo[chave] = valor
        elif isinstance(valor, str):
            limpo[chave] = valor[:MAX_TEXTO]
    if not limpo:
        return None
    if len(json.dumps(limpo)) > MAX_BYTES_DE_PROPS:
        return None
    return limpo


def _hora_do_evento(epoch_ms: Any, agora: datetime) -> datetime:
    if isinstance(epoch_ms, bool) or not isinstance(epoch_ms, int | float):
        return agora
    try:
        momento = datetime.fromtimestamp(epoch_ms / 1000, tz=UTC)
    except (OverflowError, OSError, ValueError):
        return agora
    if momento < agora - JANELA_PASSADO or momento > agora + JANELA_FUTURO:
        return agora
    return momento


def registrar_lote(user_id: str, contexto: dict[str, Any], eventos: list[Any]) -> dict[str, int]:
    """Saves the valid events of the batch. Returns how many were accepted and dropped."""
    if len(eventos) > MAX_EVENTOS_POR_LOTE:
        raise ValidationError(f"O lote aceita no máximo {MAX_EVENTOS_POR_LOTE} eventos")

    usuario = db.session.get(User, user_id)
    papel = usuario.role.name if usuario is not None else None
    sessao_id = _texto(contexto.get("sessao_id"), 40)
    if sessao_id is None:
        raise ValidationError("sessao_id é obrigatório")

    agora = datetime.now(UTC)
    aceitos: list[EventoTelemetria] = []
    descartados = 0
    for bruto in eventos:
        if not isinstance(bruto, dict):
            descartados += 1
            continue
        tipo = bruto.get("tipo")
        nome = bruto.get("nome")
        if tipo not in TIPOS or not isinstance(nome, str) or not PADRAO_NOME.match(nome):
            descartados += 1
            continue
        aceitos.append(
            EventoTelemetria(
                usuario_id=usuario.id if usuario is not None else None,
                papel=papel,
                sessao_id=sessao_id,
                tipo=tipo,
                nome=nome,
                props=_limpar_props(bruto.get("props")),
                versao_app=_texto(contexto.get("versao_app"), 30),
                plataforma=_texto(contexto.get("plataforma"), 20),
                dispositivo=_texto(contexto.get("dispositivo"), 100),
                versao_so=_texto(contexto.get("versao_so"), 40),
                ocorrido_em=_hora_do_evento(bruto.get("em"), agora),
            )
        )

    if aceitos:
        with transactional(db.session):
            db.session.add_all(aceitos)
    return {"aceitos": len(aceitos), "descartados": descartados}

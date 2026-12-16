"""CEP service: address lookup on ViaCEP.

Public endpoint (students use it before having an account), so it is rate limited per IP.
"""

import logging
import time
from typing import Any

import requests
from buska_core.exceptions import AppError, NotFoundError, RateLimitError, ValidationError
from requests.exceptions import ConnectionError, Timeout

logger = logging.getLogger(__name__)

_VIACEP_URL = "https://viacep.com.br/ws/{cep}/json/"
_TIMEOUT_SECONDS = 5

_LIMITE_POR_MINUTO = 30
_JANELA_SEGUNDOS = 60

# shortcut: rate limit and cache live in each process's memory (with N workers the real
# limit is N times higher and the cache isn't shared). Move to Redis or a Postgres table
# when production runs more than one worker or there is real abuse.
_acessos_por_ip: dict[str, list[float]] = {}
_cache_por_cep: dict[str, dict[str, str]] = {}
_CACHE_MAX = 500


def _normalizar_cep(cep: str) -> str:
    digitos = cep
    if len(cep) == 9 and cep[5] == "-":
        digitos = cep[:5] + cep[6:]
    if len(digitos) != 8 or not digitos.isascii() or not digitos.isdigit():
        raise ValidationError("CEP inválido: informe 8 dígitos, com ou sem hífen")
    return digitos


def _checar_limite(ip: str) -> None:
    agora = time.monotonic()
    recentes: list[float] = []
    for instante in _acessos_por_ip.get(ip, []):
        if agora - instante < _JANELA_SEGUNDOS:
            recentes.append(instante)

    if len(recentes) >= _LIMITE_POR_MINUTO:
        _acessos_por_ip[ip] = recentes
        raise RateLimitError("Muitas consultas de CEP. Tente novamente em instantes")

    recentes.append(agora)
    _acessos_por_ip[ip] = recentes


def consultar_cep(cep: str, ip: str) -> dict[str, str]:
    """Returns {cep, logradouro, bairro, cidade, estado} for the given CEP.

    Raises:
        ValidationError: invalid CEP format.
        RateLimitError (429): IP went over the per-minute limit.
        NotFoundError (404): ViaCEP doesn't know the CEP.
        AppError (503): ViaCEP is down, failing or too slow.
    """
    digitos = _normalizar_cep(cep)
    _checar_limite(ip)

    if digitos in _cache_por_cep:
        return _cache_por_cep[digitos]

    url = _VIACEP_URL.format(cep=digitos)
    try:
        response = requests.get(url, timeout=_TIMEOUT_SECONDS)
        response.raise_for_status()
        data: Any = response.json()
    except Timeout:
        logger.warning("ViaCEP request timed out")
        raise AppError("Serviço de CEP indisponível (timeout)", 503, "CEP_TIMEOUT")
    except (ConnectionError, requests.HTTPError, ValueError):
        logger.warning("ViaCEP unavailable or returned an invalid response")
        raise AppError("Serviço de CEP indisponível", 503, "CEP_UNAVAILABLE")

    if not isinstance(data, dict):
        raise AppError("Serviço de CEP indisponível", 503, "CEP_UNAVAILABLE")

    # ViaCEP answers 200 with {"erro": true} (or "true") when the CEP doesn't exist.
    if str(data.get("erro", "")).lower() == "true":
        raise NotFoundError("CEP não encontrado")

    resultado = {
        "cep": digitos,
        "logradouro": data.get("logradouro") or "",
        "bairro": data.get("bairro") or "",
        "cidade": data.get("localidade") or "",
        "estado": data.get("uf") or "",
    }

    if len(_cache_por_cep) >= _CACHE_MAX:
        _cache_por_cep.clear()
    _cache_por_cep[digitos] = resultado
    return resultado

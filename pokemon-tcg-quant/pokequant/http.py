# -*- coding: utf-8 -*-
"""Cliente HTTP com retry/backoff e cortesia de rate-limit."""
from __future__ import annotations

import time
import logging
import requests

from . import config

log = logging.getLogger("pokequant.http")

_session = requests.Session()
_session.headers.update(config.HTTP_HEADERS)


def get_json(url: str, params: dict | None = None, headers: dict | None = None,
             sleep: float | None = None) -> dict | list | None:
    """GET com retry exponencial. Retorna JSON decodificado ou None em falha."""
    last_err = None
    for attempt in range(1, config.REQUEST_RETRIES + 1):
        try:
            resp = _session.get(
                url, params=params, headers=headers,
                timeout=config.REQUEST_TIMEOUT,
            )
            if resp.status_code == 429:
                wait = min(60, 2 ** attempt * 2)
                log.warning("429 em %s - aguardando %ss", url, wait)
                time.sleep(wait)
                continue
            resp.raise_for_status()
            data = resp.json()
            time.sleep(sleep if sleep is not None else config.REQUEST_SLEEP)
            return data
        except (requests.RequestException, ValueError) as exc:
            last_err = exc
            wait = 2 ** attempt
            log.warning("Tentativa %d falhou em %s: %s (retry em %ss)",
                        attempt, url, exc, wait)
            time.sleep(wait)
    log.error("Desistindo de %s apos %d tentativas: %s",
              url, config.REQUEST_RETRIES, last_err)
    return None


def get_bytes(url: str, sleep: float | None = None) -> bytes | None:
    """GET binario (para arquivos .7z do arquivo historico)."""
    for attempt in range(1, config.REQUEST_RETRIES + 1):
        try:
            resp = _session.get(url, timeout=config.REQUEST_TIMEOUT * 3)
            if resp.status_code == 404:
                return None  # data sem arquivo (fim de semana raro / gap)
            resp.raise_for_status()
            time.sleep(sleep if sleep is not None else config.REQUEST_SLEEP)
            return resp.content
        except requests.RequestException as exc:
            log.warning("bytes tentativa %d falhou %s: %s", attempt, url, exc)
            time.sleep(2 ** attempt)
    return None

"""
HTTP client com cache em disco. Mantém uso de APIs externas dentro do razoável
e permite reprocessar relatórios offline a partir do cache.
"""
from __future__ import annotations
import hashlib, json, os, time
from pathlib import Path
from typing import Any
import requests

import sys
sys.path.insert(0, str(Path(__file__).parent.parent))
from config import DATA_DIR, REQUEST_TIMEOUT, USER_AGENT

CACHE_DIR = DATA_DIR / "http_cache"
CACHE_DIR.mkdir(exist_ok=True)


def _key(url: str, params: dict | None) -> Path:
    h = hashlib.sha1(f"{url}?{json.dumps(params or {}, sort_keys=True)}".encode()).hexdigest()
    return CACHE_DIR / f"{h}.json"


def get_json(url: str, params: dict | None = None, ttl: int = 3600,
             headers: dict | None = None, force: bool = False,
             retries: int = 3) -> Any:
    """GET com cache JSON + retry exponencial. Devolve None se nada funcionar."""
    if os.getenv("WHEAT_FORCE_REFRESH") == "1":
        force = True
    cache_file = _key(url, params)
    if cache_file.exists() and not force:
        age = time.time() - cache_file.stat().st_mtime
        if age < ttl:
            try:
                return json.loads(cache_file.read_text(encoding="utf-8"))
            except Exception:
                pass

    hdrs = {"User-Agent": USER_AGENT}
    if headers:
        hdrs.update(headers)

    last_err = None
    for attempt in range(retries):
        try:
            r = requests.get(url, params=params, headers=hdrs, timeout=REQUEST_TIMEOUT)
            # 429 (rate limit) e 5xx: tenta de novo com backoff
            if r.status_code == 429 or r.status_code >= 500:
                last_err = f"HTTP {r.status_code}"
                time.sleep(2 ** attempt)
                continue
            r.raise_for_status()
            try:
                data = r.json()
            except Exception:
                data = {"raw": r.text}
            cache_file.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            return data
        except (requests.ConnectionError, requests.Timeout) as e:
            last_err = str(e)[:120]
            time.sleep(2 ** attempt)
            continue
        except Exception as e:
            last_err = str(e)[:120]
            break

    # Tudo falhou: cai no cache antigo se houver
    if cache_file.exists():
        try:
            return json.loads(cache_file.read_text(encoding="utf-8"))
        except Exception:
            return None
    print(f"[http] falha após {retries} tentativas {url[:80]}: {last_err}")
    return None

"""
Imagens reais de satélite via NASA Worldview Snapshots (GIBS).
Sem chave, gratuito. Layers úteis para trigo:
  - MODIS_Terra_NDVI_8Day        — vegetação 8 dias (verde = sadio); lag ~3-5d após fim da janela
  - MODIS_Terra_CorrectedReflectance_TrueColor — cor verdadeira DIÁRIA (lag ~1d)
  - VIIRS_NOAA20_CorrectedReflectance_TrueColor — alternativa true color
  - GPM_3IMERGHHE_Precipitation_Rate — chuva acumulada
"""
from __future__ import annotations
import base64
import datetime as dt
import hashlib
import os
import sys
import time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))

import requests

from config import DATA_DIR, REQUEST_TIMEOUT, USER_AGENT

IMG_CACHE = DATA_DIR / "img_cache"
IMG_CACHE.mkdir(exist_ok=True)

WV_SNAPSHOT = "https://wvs.earthdata.nasa.gov/api/v1/snapshot"

# TTL do cache de imagens. NDVI 8-day publica novo a cada 8 dias; true color diária.
# Default conservador de 3 dias garante refresh frequente sem martelar a API.
IMG_TTL_SECONDS = 3 * 24 * 3600


def _last_modis_8day_date(today: dt.date | None = None) -> dt.date:
    """MODIS NDVI 8-day em janelas fixas começando em 2000-02-18.
    A janela mais recente disponível tem lag de ~3-5 dias após seu fim."""
    today = today or dt.date.today()
    epoch = dt.date(2000, 2, 18)
    days = (today - epoch).days
    last_window_idx = days // 8     # janela cujo início mais se aproxima de hoje
    return epoch + dt.timedelta(days=last_window_idx * 8)


def _candidate_modis_dates(today: dt.date | None = None, n: int = 4) -> list[dt.date]:
    """Janelas 8-day candidatas, da mais recente para a mais antiga.
    Necessário porque a janela mais recente pode ainda não ter dado publicado."""
    base = _last_modis_8day_date(today)
    return [base - dt.timedelta(days=8 * i) for i in range(n)]


def fetch_snapshot(lat: float, lon: float, date: dt.date,
                   layer: str = "MODIS_Terra_NDVI_8Day",
                   half_deg: float = 2.5,
                   width: int = 480, height: int = 360,
                   ttl_seconds: int = IMG_TTL_SECONDS) -> Path | None:
    """Baixa um PNG centrado em (lat,lon) para a layer/data dada.
    Respeita TTL e WHEAT_FORCE_REFRESH=1."""
    west  = lon - half_deg
    east  = lon + half_deg
    south = lat - half_deg
    north = lat + half_deg

    key = hashlib.sha1(f"{layer}|{lat}|{lon}|{date}|{half_deg}|{width}x{height}".encode()).hexdigest()
    fp = IMG_CACHE / f"{key}.png"

    force_refresh = os.getenv("WHEAT_FORCE_REFRESH") == "1"

    if fp.exists() and fp.stat().st_size > 1000 and not force_refresh:
        age = time.time() - fp.stat().st_mtime
        if age < ttl_seconds:
            return fp
        # caso contrário, refaz o download abaixo

    params = {
        "REQUEST": "GetSnapshot",
        "TIME":    date.isoformat(),
        "BBOX":    f"{south},{west},{north},{east}",
        "CRS":     "EPSG:4326",
        "LAYERS":  f"{layer},Coastlines_15m",
        "WIDTH":   width,
        "HEIGHT":  height,
        "FORMAT":  "image/png",
    }
    global _FALHAS_SEGUIDAS
    if _FALHAS_SEGUIDAS >= _MAX_FALHAS_SEGUIDAS:   # Worldview fora: não insiste (cada tentativa custa até 30 s)
        return fp if (fp.exists() and fp.stat().st_size > 1000) else None
    try:
        r = requests.get(WV_SNAPSHOT, params=params,
                         headers={"User-Agent": USER_AGENT},
                         timeout=REQUEST_TIMEOUT)
        if r.status_code >= 500:
            _FALHAS_SEGUIDAS += 1
        else:
            _FALHAS_SEGUIDAS = 0
        # Tamanho < 1KB = imagem vazia (sem dado para essa data/layer)
        if r.status_code != 200 or len(r.content) < 1000:
            # Se temos um cache antigo, mantemos como fallback
            if fp.exists() and fp.stat().st_size > 1000:
                return fp
            return None
        fp.write_bytes(r.content)
        return fp
    except Exception as e:
        _FALHAS_SEGUIDAS += 1
        print(f"[imagery] falha {layer} {date} {lat},{lon}: {e}")
        if fp.exists() and fp.stat().st_size > 1000:
            return fp
        return None


_FALHAS_SEGUIDAS = 0
_MAX_FALHAS_SEGUIDAS = 6


def circuito_aberto() -> bool:
    """True se o Worldview falhou várias vezes seguidas nesta execução (imagens podem ter ficado de fora)."""
    return _FALHAS_SEGUIDAS >= _MAX_FALHAS_SEGUIDAS


def fetch_ndvi_most_recent(lat: float, lon: float,
                           half_deg: float = 2.5,
                           width: int = 480, height: int = 360,
                           max_tries: int = 4) -> tuple[Path | None, dt.date | None]:
    """Tenta as janelas MODIS NDVI 8-day mais recentes, em ordem.
    Retorna (path, date) da primeira que tem imagem válida."""
    for cand in _candidate_modis_dates(n=max_tries):
        fp = fetch_snapshot(lat, lon, cand,
                            layer="MODIS_Terra_NDVI_8Day",
                            half_deg=half_deg, width=width, height=height)
        if fp:
            return fp, cand
    return None, None


def before_after_ndvi(region) -> dict:
    """Captura par antes/depois (~56 dias) de NDVI MODIS, usando a janela 'now'
    mais recente disponível."""
    fp_now, date_now = fetch_ndvi_most_recent(region.lat, region.lon)
    date_before = (date_now or _last_modis_8day_date()) - dt.timedelta(days=56)
    fp_before = fetch_snapshot(region.lat, region.lon, date_before,
                               layer="MODIS_Terra_NDVI_8Day")
    return {
        "region":      region.name,
        "country":     region.country,
        "lat":         region.lat,
        "lon":         region.lon,
        "date_now":    date_now.isoformat()    if date_now    else None,
        "date_before": date_before.isoformat() if date_before else None,
        "now_path":    str(fp_now)    if fp_now    else None,
        "before_path": str(fp_before) if fp_before else None,
    }


def fetch_truecolor_most_recent(lat: float, lon: float,
                                half_deg: float = 2.5,
                                width: int = 480, height: int = 360,
                                max_tries: int = 5) -> tuple[Path | None, dt.date | None]:
    """Tenta os últimos dias da camada True Color (1 dia atrás → 5 dias atrás).
    True Color tem lag típico de 1 dia, mas nuvens/missing scenes podem invalidar."""
    today = dt.date.today()
    for offset in range(1, max_tries + 1):
        cand = today - dt.timedelta(days=offset)
        fp = fetch_snapshot(lat, lon, cand,
                            layer="MODIS_Terra_CorrectedReflectance_TrueColor",
                            half_deg=half_deg, width=width, height=height)
        if fp:
            return fp, cand
    return None, None


def before_after_truecolor(region) -> dict:
    """Comparativo true-color: ~1 dia atrás vs ~60 dias atrás.
    Útil para ver cor real da plantação (verde vs marrom)."""
    fp_now, date_now = fetch_truecolor_most_recent(region.lat, region.lon)
    if date_now is None:
        date_now = dt.date.today() - dt.timedelta(days=2)
    date_before = date_now - dt.timedelta(days=60)
    fp_before = fetch_snapshot(region.lat, region.lon, date_before,
                               layer="MODIS_Terra_CorrectedReflectance_TrueColor")
    return {
        "region":      region.name,
        "country":     region.country,
        "lat":         region.lat,
        "lon":         region.lon,
        "date_now":    date_now.isoformat()    if date_now    else None,
        "date_before": date_before.isoformat() if date_before else None,
        "now_path":    str(fp_now)    if fp_now    else None,
        "before_path": str(fp_before) if fp_before else None,
    }


CAMADAS_COR_REAL = ("VIIRS_NOAA20_CorrectedReflectance_TrueColor",
                    "MODIS_Terra_CorrectedReflectance_TrueColor",
                    "VIIRS_SNPP_CorrectedReflectance_TrueColor")


def fracao_util(path: Path | str | None) -> float:
    """Fração da imagem que mostra o solo: nem preto (sem passagem do satélite) nem branco (nuvem)."""
    if not path:
        return 0.0
    try:
        from PIL import Image
        im = Image.open(path).convert("RGB").resize((160, 120))
        px = list(im.getdata())
        ok = sum(1 for r, g, b in px if (r + g + b) > 45 and min(r, g, b) < 185)
        return ok / len(px)
    except Exception:
        return 0.0


def melhor_cor_real(lat: float, lon: float, alvo: dt.date, recuo_dias=(0, 2, 4, 6),
                    bom_o_bastante: float = 0.75) -> tuple[Path | None, dt.date | None, str | None, float]:
    """Procura, perto da data alvo, a imagem de cor real com mais solo visível (menos nuvem e sem faixa
    vazia), em VIIRS NOAA-20, MODIS Terra e VIIRS SNPP. Para na primeira com >= 75% útil."""
    melhor = (None, None, None, 0.0)
    for d in recuo_dias:
        data = alvo - dt.timedelta(days=d)
        for camada in CAMADAS_COR_REAL:
            fp = fetch_snapshot(lat, lon, data, layer=camada)
            u = fracao_util(fp)
            if u > melhor[3]:
                melhor = (fp, data, camada, u)
            if u >= bom_o_bastante:
                return melhor
    return melhor


def antes_depois_cor_real(region) -> dict:
    """Cor real ~1 dia atrás vs ~60 dias atrás, cada uma a mais limpa de até 6 dias para trás."""
    hoje = dt.date.today()
    fp_now, d_now, cam_now, u_now = melhor_cor_real(region.lat, region.lon, hoje - dt.timedelta(days=1))
    base = d_now or (hoje - dt.timedelta(days=1))
    fp_bef, d_bef, cam_bef, u_bef = melhor_cor_real(region.lat, region.lon, base - dt.timedelta(days=60))
    nome = lambda c: (c or "").replace("_CorrectedReflectance_TrueColor", "").replace("_", " ")
    return {
        "region": region.name, "country": region.country, "lat": region.lat, "lon": region.lon,
        "date_now": d_now.isoformat() if d_now else None, "date_before": d_bef.isoformat() if d_bef else None,
        "now_path": str(fp_now) if fp_now and u_now > 0.15 else None,
        "before_path": str(fp_bef) if fp_bef and u_bef > 0.15 else None,
        "camada_now": nome(cam_now), "camada_before": nome(cam_bef),
        "util_now": round(u_now, 2), "util_before": round(u_bef, 2),
    }


def b64_data_uri(path: Path | str | None) -> str | None:
    if path is None:
        return None
    p = Path(path)
    if not p.exists():
        return None
    try:
        return "data:image/png;base64," + base64.b64encode(p.read_bytes()).decode("ascii")
    except Exception:
        return None

"""
API (FastAPI) + front estático.

Rotas:
    GET /api/health
    GET /api/funds                                     fundos registrados
    GET /api/default-date                              data padrão (config ou D-1 útil)
    GET /api/reconciliation?fund=ALFA&date=AAAA-MM-DD  conciliação 3-vias (JSON)
    GET /                                              front (web/index.html)

Use a factory: `uvicorn --factory recon.api:criar_app`, ou `python -m recon servir`.
"""
from __future__ import annotations

import datetime as dt
import logging
import os
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from . import __version__
from .calendario import Calendario
from .config import Config, carregar_config
from .motor import Conciliador

log = logging.getLogger(__name__)
WEB = Path(os.path.abspath(__file__)).parent / "web"


def criar_app(config: Config | None = None, conciliador: Conciliador | None = None) -> FastAPI:
    config = config or carregar_config()
    conciliador = conciliador or Conciliador.de_config(config)
    calendario = Calendario(conciliador.sistema.feriados)

    app = FastAPI(title="Recon System", version=__version__,
                  description="Conciliação 3-vias de carteiras: administrador x sistema interno x broker.")

    def data_padrao() -> dt.date:
        return config.data_padrao or calendario.d_menos_1()

    @app.get("/api/health")
    def health():
        return {"status": "ok", "version": __version__, "time": dt.datetime.now().isoformat(timespec="seconds")}

    @app.get("/api/default-date")
    def api_data_padrao():
        return {"date": data_padrao().isoformat()}

    @app.get("/api/funds")
    def api_fundos():
        return [{"key": f.chave, "label": f.nome, "entity": f.entidade,
                 "broker": conciliador.rotulo_broker(f), "ccy": f.moeda, "domestic": f.domestico}
                for f in config.fundos.values()]

    @app.get("/api/reconciliation")
    def api_conciliacao(fund: str = Query(..., description="chave do fundo (ver /api/funds)"),
                        date: str | None = Query(None, description="AAAA-MM-DD (padrão: /api/default-date)")):
        if fund not in config.fundos:
            raise HTTPException(404, f"fundo '{fund}' não encontrado")
        if date:
            try:
                d = dt.date.fromisoformat(date)
            except ValueError:
                raise HTTPException(400, "data inválida (use AAAA-MM-DD)") from None
        else:
            d = data_padrao()
        try:
            return conciliador.conciliar(fund, d)
        except Exception as e:  # noqa: BLE001
            log.exception("falha na conciliação de %s em %s", fund, d)
            raise HTTPException(500, f"{type(e).__name__}: {e}") from None

    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(WEB / "index.html")

    if WEB.is_dir():
        app.mount("/static", StaticFiles(directory=WEB), name="static")
    return app

# -*- coding: utf-8 -*-
"""
POPULACAO PSA (opcional, DESLIGADO por padrao)  ==  LEIA O AVISO  ==

Nao existe API oficial/sancionada de populacao PSA dentro do orcamento de R$50:
  - PSA Public API: so verifica certificado, NAO tem populacao.
  - PokemonPriceTracker: populacao so no plano Business (US$99/mes).
  - GemRate Partner API: enterprise, preco sob consulta.
O UNICO caminho barato e RASPAR o relatorio publico da PSA (ex.: actor Apify
'lulzasaur/psa-pop-scraper', ~US$6 por set, ou quase gratis em baixo volume com
os ~US$5 de credito do plano free do Apify).

>>> ISSO PROVAVELMENTE VIOLA OS TERMOS DE USO DA PSA. <<<
Numeros de populacao sao fatos (nao ha copyright sobre o dado em si), mas ha
risco contratual (quebra de ToS) e de bloqueio. Por isso este modulo:
  - vem DESLIGADO por padrao (precisa APIFY_TOKEN + PQ_ENABLE_PSA_POP=1);
  - opera em BAIXO VOLUME e SOB DEMANDA (so busca a populacao das cartas que
    voce mandar - tipicamente as top-N do ranking, nao o catalogo inteiro);
  - e nao redistribui nada. Uso pessoal, sua decisao.

Quando desligado, o modelo usa PROXIES de escassez (idade/tamanho do set,
raridade, spread PSA10/9) no lugar da populacao real.
"""
from __future__ import annotations

import logging
import datetime as dt

from .. import config, db
from ..http import get_json

log = logging.getLogger("pokequant.population")


def _run_actor(payload: dict) -> list[dict] | None:
    """Roda o actor Apify de forma sincrona e devolve os itens do dataset."""
    url = (f"https://api.apify.com/v2/acts/{config.APIFY_PSA_ACTOR}"
           f"/run-sync-get-dataset-items?token={config.APIFY_TOKEN}")
    import requests
    try:
        resp = requests.post(url, json=payload, timeout=180)
        resp.raise_for_status()
        return resp.json()
    except requests.RequestException as exc:
        log.error("Apify falhou: %s", exc)
        return None


def sync_for_cards(card_ids: list[int]) -> int:
    """
    Busca populacao PSA das cartas indicadas (baixo volume). Recebe card_ids do
    nosso catalogo; usa nome+set p/ consultar o scraper. Grava snapshot datado
    (permite calcular crescimento de populacao ao longo das semanas).
    """
    if not config.ENABLE_PSA_POPULATION:
        log.info("Populacao PSA desligada (opt-in). Usando proxies de escassez.")
        return 0
    if not card_ids:
        return 0
    today = dt.date.today().isoformat()

    with db.connect() as conn:
        targets = conn.execute(
            f"""SELECT c.card_id, c.name, c.number, s.name AS set_name
                  FROM cards c JOIN sets s ON s.set_id=c.set_id
                 WHERE c.card_id IN ({','.join('?'*len(card_ids))})""",
            card_ids,
        ).fetchall()

    rows = 0
    with db.connect() as conn:
        for t in targets:
            # Input do actor: melhor-esforco. Ajuste conforme a doc do actor.
            payload = {"search": f"{t['name']} {t['set_name']}", "maxItems": 1}
            items = _run_actor(payload)
            if not items:
                continue
            for it in items:
                grades = (it.get("grades") or it.get("population")
                          or it.get("popReport") or {})
                if isinstance(grades, dict):
                    batch = []
                    for gk, gv in grades.items():
                        try:
                            grade = float(str(gk).replace("PSA", "").strip())
                            pop = int(gv if not isinstance(gv, dict)
                                      else gv.get("pop") or gv.get("count") or 0)
                        except (TypeError, ValueError):
                            continue
                        batch.append({
                            "card_id": t["card_id"], "grader": "PSA",
                            "grade": grade, "pop_count": pop,
                            "snapshot_date": today,
                        })
                    if batch:
                        db.insert_population(conn, batch)
                        rows += len(batch)
    log.info("Populacao PSA: %d linhas p/ %d cartas alvo", rows, len(card_ids))
    return rows

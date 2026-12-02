"""
Notícias que movem o comércio de trigo: Google News RSS (sem chave), últimos 7 dias.

Cada manchete é classificada pela DIREÇÃO que sugere para o preço mundial:
  alta  (+1): menos oferta exportável ou mais demanda. Ex.: corte de previsão de exportação,
              atraso/proibição de embarque, ataque a porto, seca/geada, cotação subindo.
  baixa (-1): mais oferta ou menos demanda. Ex.: "Murmansk embarca mais um navio de trigo",
              exportação subindo, safra recorde/recuperando, chuva que alivia, cotação caindo.
  neutra (0): sem direção clara.

A regra olha o ASSUNTO da manchete antes do verbo: "exportação cai" é alta (sai menos trigo),
"preço cai" é baixa. É uma classificação por regras, transparente e auditável (as regras estão
abaixo), não um modelo treinado: erra manchetes ambíguas. O relatório mostra cada manchete com
a classificação para o leitor conferir.

Sem histórico gratuito para testar (o GDELT bloqueia consultas em volume), o fator de notícias
entra como "sem teste": a nota diária fica gravada no score_historico.csv para medir o acerto
daqui para frente.
"""
from __future__ import annotations

import datetime as dt
import email.utils
import html
import os
import re
import sys
import time
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(os.path.abspath(__file__)).parent.parent))

import requests

from config import USER_AGENT_PUBLICO

GNEWS = "https://news.google.com/rss/search"

# Consultas por tema. Os temas pesam igual; dentro do tema, a manchete mais recente vem primeiro.
CONSULTAS = [
    ("Rússia / Mar Negro", "Russia wheat export"),
    ("Rússia / Mar Negro", "Russian wheat"),
    ("Rússia / Mar Negro", "Black Sea grain"),
    ("Ucrânia", "Ukraine wheat"),
    ("União Europeia", "wheat Euronext OR France wheat OR EU wheat"),
    ("EUA", "US wheat OR winter wheat OR Kansas wheat"),
    ("Hemisfério Sul", "Australia wheat OR Argentina wheat"),
    ("Canadá / Cazaquistão", "Canada wheat OR Kazakhstan wheat"),
    ("Índia / China", "India wheat OR China wheat imports"),
    ("Importadores", "wheat tender Egypt OR Algeria OR Saudi OR Mostakbal"),
    ("Mercado", "wheat futures"),
]

RELEVANTE = re.compile(r"\b(wheat|grains?|flour|cereals?)\b", re.I)

# Assuntos. O verbo direcional vale para o assunto MAIS PRÓXIMO (até 5 palavras de distância):
# "USDA cuts Ukraine wheat EXPORT forecast – impact on Black Sea prices": "cuts" está a 3 palavras
# de "export" e a 9 de "prices", então é exportação menor (alta), não preço caindo.
PRECO = {"price", "prices", "futures", "quotes", "values", "cost", "costs", "freight", "premium", "premiums",
         "basis", "bids", "quotations"}
DEMANDA = {"imports", "import", "importers", "tender", "tenders", "demand", "buying", "buys", "bought", "purchase",
           "purchases", "purchased", "consumption"}
OFERTA = {"crop", "crops", "harvest", "harvests", "production", "output", "yield", "yields", "export", "exports",
          "exporters", "shipment", "shipments", "shipping", "supply", "supplies", "stocks", "sowing", "planting",
          "plantings", "planted", "area", "acreage", "vessel", "vessels", "cargo", "cargoes", "quota", "quotas",
          "trade", "outlook", "forecast", "forecasts", "estimate", "estimates", "sales", "inventories", "loads"}
SOBE = {"rise", "rises", "rose", "risen", "rising", "increase", "increases", "increased", "increasing", "jump", "jumps",
        "jumped", "surge", "surges", "surged", "climb", "climbs", "climbed", "gain", "gains", "gained", "rally",
        "rallies", "rallied", "soar", "soars", "soared", "record", "boost", "boosts", "boosted", "raise", "raises",
        "raised", "lift", "lifts", "lifted", "rebound", "rebounds", "rebounded", "recover", "recovers", "recovered",
        "higher", "up", "ups", "expand", "expands", "expanded", "strong", "stronger", "bumper", "ample", "resume",
        "resumes", "resumed", "reopen", "reopens", "reopened", "loaded", "ramp", "ramps", "accelerate",
        "accelerates", "tops", "highest", "upgrade", "upgrades", "upgraded", "advance", "advances", "advanced",
        "firm", "firms", "firmer", "bounce", "bounces", "bounced", "support", "supports", "supported", "above",
        "dearer", "strengthens", "strengthened", "edges"}
DESCE = {"fall", "falls", "fell", "falling", "drop", "drops", "dropped", "decline", "declines", "declined", "slide",
         "slides", "slid", "slump", "slumps", "slumped", "tumble", "tumbles", "tumbled", "plunge", "plunges",
         "plunged", "lower", "lowers", "lowered", "cut", "cuts", "reduce", "reduces", "reduced", "down", "weak",
         "weaker", "weakness", "shrink", "shrinks", "shrank", "delay", "delays", "delayed", "halt", "halts", "halted",
         "suspend", "suspends", "suspended", "ban", "bans", "banned", "restrict", "restricts", "restricted",
         "squeeze", "squeezes", "squeezed", "curb", "curbs", "curbed", "damage", "damages", "damaged", "hit", "hits",
         "threat", "threaten", "threatens", "downgrade", "downgrades", "downgraded", "lowest", "slow", "slows",
         "slowed", "stall", "stalls", "stalled", "disrupt", "disrupts", "disrupted", "block", "blocks", "blocked",
         "shortfall", "losses", "loss", "lost", "lose", "loses", "worst", "tighten", "tightens", "tightening",
         "below", "cheaper", "pressure", "pressures", "pressured", "weigh", "weighs", "weighed", "fade", "fades",
         "fading", "detain", "detains", "detained", "seize", "seized", "stuck", "stranded", "gap"}
SOBE |= {"pop", "pops", "popping"}
DESCE |= {"ease", "eases", "eased", "easing", "retreat", "retreats", "retreated", "slip", "slips", "slipped",
          "sink", "sinks", "sank"}
# verbos de movimento de cotação: só eles valem na regra de "manchete de mercado" (Wheat climbs...).
# "Global grain market shifts THREATEN..." não é cotação caindo.
VERBOS_COTACAO = {"rise", "rises", "rose", "rising", "climb", "climbs", "climbed", "gain", "gains", "gained", "jump",
                  "jumps", "jumped", "rally", "rallies", "rallied", "surge", "surges", "surged", "soar", "soars",
                  "soared", "rebound", "rebounds", "rebounded", "recover", "recovers", "recovered", "higher", "up",
                  "advance", "advances", "advanced", "firm", "firms", "firmer", "bounce", "bounces", "bounced",
                  "edges", "support", "supported", "pop", "pops", "popping", "highest", "fall", "falls", "fell",
                  "falling", "drop", "drops", "dropped", "slide", "slides", "slid", "slump", "slumps", "slumped",
                  "tumble", "tumbles", "tumbled", "plunge", "plunges", "plunged", "lower", "down", "weak", "weaker",
                  "weakness", "fade", "fades", "fading", "ease", "eases", "eased", "easing", "retreat", "retreats",
                  "retreated", "slip", "slips", "slipped", "sink", "sinks", "sank", "lowest", "decline", "declines",
                  "declined"}
NEGACAO = {"not", "no", "without", "fails", "fail", "failed", "unable", "cannot", "can't", "won't", "despite"}
# verbo logo depois de outro mercado fala desse mercado: "...wheat futures advance as CORN retreats"
OUTROS_MERCADOS = {"corn", "soybean", "soybeans", "soy", "canola", "barley", "oilseeds", "maize", "rice", "oil",
                   "crude", "dollar", "euro", "ruble", "rouble", "loonie", "cotton", "sugar", "palm", "rapeseed"}
# estados (adjetivos) que a negação de outro verbo não inverte: "cannot offset Russia's LOST exports"
NAO_NEGAVEIS = {"lost", "lowest", "highest", "record", "bumper", "ample"}
# embarque: o próprio verbo diz que saiu trigo (oferta exportável fluindo = baixa),
# ex.: "Murmansk Port Loads Another Vessel With Wheat"
EMBARQUE = {"loads", "loaded", "ships", "shipped", "dispatches", "dispatched", "sends", "sent", "delivers",
            "delivered", "unloads"}
# "edges" só sobe em "edges higher"; sozinho é ambíguo
AMBIGUOS_SOZINHOS = {"edges"}
RISCO = re.compile(r"\b(drought|frost|freeze|heatwave|heat\s+wave|dry\s+weather|dryness|attacks?|strikes?|missiles?|"
                   r"drones?|war|blockade|shortage|crop\s+failure|embargo|sanctions?)\b", re.I)
ALIVIO = re.compile(r"\b(rains?|rainfall|showers|moisture|favou?rable\s+weather|ceasefire|truce|peace\s+(deal|talks))\b", re.I)
# manchete de mercado: começa com "Wheat ...", "Paris wheat ...", "CBOT wheat futures ...", "Grains ..."
SUJEITO_MERCADO = re.compile(r"^\W*((eu|euronext|matif|paris|european|cbot|chicago|kansas\s+city|kc|us|u\.s\.|"
                             r"black\s+sea|global|world|spring|winter|soft|hard\s+red\s+winter)\s+)?"
                             r"(wheat|grains?)(\s+(futures|prices?|market))?\b", re.I)

PAISES = [
    ("Rússia", re.compile(r"\b(russia|russian|novorossiysk|murmansk|sovecon|ikar|rostov|krasnodar)\b", re.I)),
    ("Ucrânia", re.compile(r"\b(ukrain\w*|odesa|odessa|danube)\b", re.I)),
    ("Mar Negro", re.compile(r"\bblack\s+sea\b", re.I)),
    ("UE", re.compile(r"\b(eu|europe\w*|france|french|germany|german|romania\w*|poland|polish|euronext|matif)\b", re.I)),
    ("EUA", re.compile(r"\b(us|u\.s\.|american|kansas|usda|chicago|cbot|hrw|srw)\b", re.I)),
    ("Canadá", re.compile(r"\bcanad\w*\b", re.I)),
    ("Austrália", re.compile(r"\baustralia\w*\b", re.I)),
    ("Argentina", re.compile(r"\bargentin\w*\b", re.I)),
    ("Cazaquistão", re.compile(r"\bkazakh\w*\b", re.I)),
    ("Índia", re.compile(r"\bindia\w*\b", re.I)),
    ("China", re.compile(r"\b(china|chinese)\b", re.I)),
    ("Importadores", re.compile(r"\b(egypt\w*|algeria\w*|saudi|morocc\w*|turkey|turkish|türkiye|indonesia\w*|"
                                r"philippin\w*|tender|mostakbal|gasc)\b", re.I)),
]


def _normalizar(titulo: str) -> str:
    t = html.unescape(titulo)
    t = re.sub(r"record[\s-]+lows?", "lowest", t, flags=re.I)
    t = re.sub(r"record[\s-]+highs?", "highest", t, flags=re.I)
    _janela = r"(a\s+)?(new\s+)?([\d/\-½]+[\s-]*(month|year|week|day|decade)s?[\s-]*)?"
    t = re.sub(r"\b(hits?|touch(es)?|reach(es)?)\s+" + _janela + r"lows?\b", "lowest", t, flags=re.I)
    t = re.sub(r"\b(hits?|touch(es)?|reach(es)?)\s+" + _janela + r"highs?\b", "highest", t, flags=re.I)
    t = re.sub(r"\b(at|near|to|from)\s+" + _janela + r"lows?\b", r"\1 lowest", t, flags=re.I)
    t = re.sub(r"\b(at|near|to)\s+" + _janela + r"highs?\b", r"\1 highest", t, flags=re.I)
    t = re.sub(r"\bnot\s+enough\s+to\b.*$", "", t, flags=re.I)   # "não basta para..." anula o resto
    t = re.sub(r"\bnew\s+lows?\b", "lowest", t, flags=re.I)
    t = re.sub(r"\bnew\s+highs?\b", "highest", t, flags=re.I)
    t = re.sub(r"\b(taking|takes|took)\s+back\b", "recovers", t, flags=re.I)
    t = re.sub(r"\bedges\s+(higher|up)\b", "edges higher", t, flags=re.I)
    t = re.sub(r"\bbreaks?\s+down\b", "analyzes", t, flags=re.I)
    return t


def _tokens(t: str) -> list[str]:
    return re.findall(r"[a-z0-9'’\.]+", t.lower().replace("’", "'"))


def _verbos(tok: list[str]) -> list[tuple[int, int]]:
    """(posição, +1/-1) de cada verbo direcional não negado."""
    out = []
    for i, w in enumerate(tok):
        w = w.strip(".")
        v = 1 if w in SOBE else (-1 if w in DESCE else 0)
        if not v:
            continue
        if w in AMBIGUOS_SOZINHOS and not (i + 1 < len(tok) and tok[i + 1] in ("higher", "up")):
            continue
        if w not in NAO_NEGAVEIS and any(x in NEGACAO for x in tok[max(0, i - 6):i]):
            continue
        if i > 0 and tok[i - 1] in OUTROS_MERCADOS:
            continue
        out.append((i, v))
    return out


def classificar(titulo: str) -> tuple[int, str]:
    """Devolve (direção para o preço, motivo curto)."""
    t = _normalizar(titulo)
    tok = [w.strip(".") for w in _tokens(t)]
    verbos = _verbos(tok)

    # 1) manchete de mercado ("Wheat climbs...", "Paris wheat futures rise..."): o primeiro verbo
    #    vale como preço, desde que nenhum assunto de oferta/demanda venha antes dele
    m = SUJEITO_MERCADO.match(t)
    if m and verbos:
        n_suj = len(_tokens(m.group(0)))
        pos, v = verbos[0]
        antes = tok[n_suj:pos]
        if (tok[pos] in VERBOS_COTACAO and pos >= n_suj - 1 and pos - n_suj <= 2
                and not any(w in OFERTA or w in DEMANDA for w in antes)):
            return v, "cotação " + ("subindo" if v > 0 else "caindo")

    # 2) cada verbo vota pelo assunto mais próximo (até 5 palavras; empate favorece o que vem antes)
    votos = []
    for i, w in enumerate(tok):
        if w in EMBARQUE and not any(x in NEGACAO for x in tok[max(0, i - 4):i]):
            votos.append((-1, "embarque/exportação fluindo"))
    for pos, v in verbos:
        melhor = None
        for j, w in enumerate(tok):
            cat = "preco" if w in PRECO else "demanda" if w in DEMANDA else "oferta" if w in OFERTA else None
            if cat is None or j == pos:
                continue
            dist = abs(j - pos) + (0.5 if j > pos else 0)
            if dist <= 5.5 and (melhor is None or dist < melhor[0]):
                melhor = (dist, cat)
        if melhor is None:
            continue
        cat = melhor[1]
        d = -v if cat == "oferta" else v
        votos.append((d, {"preco": "cotação " + ("subindo" if v > 0 else "caindo"),
                          "demanda": "demanda " + ("maior" if v > 0 else "menor"),
                          "oferta": "oferta/exportação " + ("maior" if v > 0 else "menor")}[cat]))
    soma = sum(d for d, _ in votos)
    if soma:
        sinal = 1 if soma > 0 else -1
        return sinal, next(m for d, m in votos if d == sinal)
    if votos:
        return 0, "sinais opostos na mesma manchete"

    # 3) sem verbo útil: palavras de risco ou de alívio
    r, a = bool(RISCO.search(t)), bool(ALIVIO.search(t))
    if r and not a:
        return 1, "risco de oferta (clima/guerra)"
    if a and not r:
        return -1, "alívio de oferta (chuva/trégua)"
    return 0, "sem direção clara"


def _paises(titulo: str) -> list[str]:
    return [nome for nome, rx in PAISES if rx.search(titulo)]


def _rss(q: str, dias: int) -> list[dict] | None:
    """Manchetes da consulta; None se o Google News não respondeu (lista vazia = respondeu sem manchetes)."""
    params = {"q": f"{q} when:{dias}d", "hl": "en-US", "gl": "US", "ceid": "US:en"}
    url = GNEWS + "?" + urllib.parse.urlencode(params)
    for tent in range(2):
        try:
            r = requests.get(url, headers={"User-Agent": USER_AGENT_PUBLICO}, timeout=20)
            if r.status_code == 200:
                break
        except Exception:
            pass
        time.sleep(2 + 2 * tent)
    else:
        return None
    itens = []
    for bloco in re.findall(r"<item>(.*?)</item>", r.text, flags=re.S):
        tit = re.search(r"<title>(.*?)</title>", bloco, flags=re.S)
        lnk = re.search(r"<link>(.*?)</link>", bloco, flags=re.S)
        pub = re.search(r"<pubDate>(.*?)</pubDate>", bloco, flags=re.S)
        src = re.search(r"<source[^>]*>(.*?)</source>", bloco, flags=re.S)
        if not tit:
            continue
        titulo = html.unescape(re.sub(r"<!\[CDATA\[|\]\]>", "", tit.group(1))).strip()
        fonte = html.unescape(src.group(1)).strip() if src else ""
        if fonte and titulo.endswith(" - " + fonte):
            titulo = titulo[: -len(" - " + fonte)].strip()
        data = None
        if pub:
            try:
                data = email.utils.parsedate_to_datetime(pub.group(1).strip())
            except Exception:
                data = None
        itens.append({"titulo": titulo, "fonte": fonte, "link": lnk.group(1).strip() if lnk else "",
                      "data": data})
    return itens


def coletar(dias: int = 7, max_por_consulta: int = 25) -> dict:
    vistos, manchetes, falhas, seguidas = set(), [], 0, 0
    for tema, q in CONSULTAS:
        if seguidas >= 3:          # Google fora: não gasta mais 40 s por consulta
            falhas += 1
            continue
        itens = _rss(q, dias)
        if itens is None:
            falhas += 1
            seguidas += 1
            continue
        seguidas = 0
        for it in itens[:max_por_consulta]:
            if not RELEVANTE.search(it["titulo"]):
                continue
            chave = re.sub(r"[^a-z0-9]", "", it["titulo"].lower())[:90]
            if chave in vistos:
                continue
            vistos.add(chave)
            direcao, motivo = classificar(it["titulo"])
            manchetes.append({**it, "tema": tema, "direcao": direcao, "motivo": motivo,
                              "paises": _paises(it["titulo"])})
        time.sleep(0.5)
    manchetes.sort(key=lambda m: m["data"] or dt.datetime(1970, 1, 1, tzinfo=dt.timezone.utc), reverse=True)
    alta = sum(1 for m in manchetes if m["direcao"] > 0)
    baixa = sum(1 for m in manchetes if m["direcao"] < 0)
    # nota de -2 a +2; o "+ 3" encolhe a nota quando há poucas manchetes com direção
    nota = max(-2.0, min(2.0, 2.0 * (alta - baixa) / (alta + baixa + 3))) if manchetes else float("nan")
    return {"manchetes": manchetes, "n": len(manchetes), "alta": alta, "baixa": baixa,
            "neutras": len(manchetes) - alta - baixa, "nota": nota, "dias": dias,
            "consultas_sem_resposta": falhas, "n_consultas": len(CONSULTAS)}


# Casos conferidos à mão (rodar este arquivo para checar as regras)
CASOS = [
    ("Russia's Murmansk Port Loads Another Vessel With Wheat", -1),
    ("EXCLUSIVE: Lithuanian grain testing rules could delay Russian exports by months", 1),
    ("SovEcon cuts Russian wheat export forecast to 36 million tonnes", 1),
    ("Russian Grain Exports To Africa Increase As European Producers Become Uncompetitive", -1),
    ("Global wheat prices decline as weak demand intensifies market competition", -1),
    ("EU Wheat Drops as Focus Shifts to Ukrainian War, Argentinian Exports", -1),
    ("The main reason for the drop in Russian grain exports is named", 1),
    ("Black Sea: Ukrainian attacks spark global wheat price surge", 1),
    ("Russia and Ukraine Strikes Hit Key Grain Sea Export Ports", 1),
    ("Australian Wheat Crop Rebounds at Crucial Time for Global Supply", -1),
    ("Russian wheat export delays give Australian growers an edge", 1),
    ("Wheat Climbs With USDA Seen Tightening Global Grain Supply", 1),
    ("Turkey Restricts Black Sea Ship Traffic After Surge In Attacks", 1),
    ("Black Sea Grain Exports Squeezed as Danube Hits Record-Low Levels", 1),
    ("GrainCorp posts $10m loss as leadership transition announced", 0),
    ("Ukraine's farmers struggle to sell harvest amid war, drought", 1),
    ("Russia's Flour Export Pivot Reshapes Global Wheat Market", 0),
    ("China wheat imports jump to highest in a decade", 1),
    ("Rains boost Argentina wheat outlook", -1),
    # manchetes reais de 09–13/11/2026 que a primeira versão errava (rótulo = leitura de analista)
    ("USDA cuts Ukraine wheat export forecast – impact on Black Sea prices", 1),
    ("Egypt wheat production surge and global wheat price outlook", -1),
    ("Wheat Posts Midweek Gains", 1),
    ("Wheat Taking Back Some of Thursday's Losses on Friday Morning", 1),
    ("Wheat Fading Back Lower on Thursday Morning", -1),
    ("Wheat edges higher as WASDE lifts global stocks but demand stays firm", 1),
    ("Algeria purchased over 700,000 tons of wheat at a tender price of $13/ton cheaper than in October", -1),
    ("Turkey's 500,000 t Wheat Export Tender Pressures Black Sea Prices", -1),
    ("Soybean and wheat futures advance as corn retreats.", 1),
    ("Wheat planted area 6% below 2025", 1),
    ("Wheat Getting Spillover Support, as USDA Raises Stocks", 1),
    ("Brazil's Wheat Imports Set to Hit 30-Year High", 1),
    ("Baltic ports cannot offset Russia's lost Black Sea grain exports", 1),
    ("Shipping disruption alone is not enough to drive a grain futures rally", 0),
    ("Shift of Russian grain exports to northern ports raises logistics costs by $18–25 per ton", 1),
    ("Australia's wheat crop rises 1.5 million tonnes as prices stall", -1),
    ("Russia turns to giant plastic bags to store unexported grain as Black Sea trade stalls", 1),
    ("Grains Recover From Early Losses as Wheat and Soybeans Close Higher", 1),
    ("Wheat rebounds from 4-1/2-month low on Black Sea supply concerns", 1),
    ("Kansas City Wheat slides more than 3% as futures trade below all key moving averages", -1),
    ("Lithuanian origin checks threaten Russian wheat exports via Klaipėda", 1),
    ("Canadian wheat production forecast to decline 10% in 2026/27", 1),
    ("Global Wheat Stocks Rise as Production Outlook Strengthens", -1),
    ("USDA raises winter wheat production outlook", -1),
    ("Russian wheat export prices down", -1),
    ("Global grain market shifts threaten Bangladesh's food security", 0),
    ("Wheat Popping Higher on Friday", 1),
    ("Wheat futures ease as Black Sea talks resume", -1),
]


if __name__ == "__main__":
    erros = 0
    for t, esperado in CASOS:
        v, mot = classificar(t)
        ok = v == esperado
        erros += not ok
        print(f"{'ok ' if ok else 'ERR'} {v:+d} (esperado {esperado:+d})  {mot:<28} {t}")
    print(f"{len(CASOS) - erros}/{len(CASOS)} casos corretos")

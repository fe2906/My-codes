# -*- coding: utf-8 -*-
"""
LigaPokemon (BR) — scraper (Playwright + OCR) para ARBITRAGEM geografica.

A Liga e um alvo anti-scraping em varias camadas; a solucao (toda validada ao vivo):
  1. SEM API e a URL da carta exige o codigo interno do set (&ed=). Entao busco pelo
     NOME (_resolve_card_url), coleto os links de resultado e sigo o que casa com o
     nosso numero de coletor (+total quando da) — ex.: Umbreon ex 060/131.
  2. As ofertas so carregam via JS: chamo screenfilter.removeAll().
  3. O marketplace so RENDERIZA as ~16 mais baratas (resto fica sem layout); como carta
     inglesa costuma ser mais cara, ela nao esta no topo. Solucao: aplico o filtro
     Idioma=Ingles da sidebar (_apply_english_filter -> input filter='5' span 'Inglês',
     onclick screenfilter.search(key)) — ai as inglesas sobem e renderizam.
  4. O PRECO e ofuscado como sprite de imagem (v2.png, classes aleatorias): leio via
     screenshot do .new-price + OCR (Tesseract). Filtro NM, pego o menor, cacheio.

  Instalar (1x):  pip install playwright pytesseract
                  python -m playwright install chromium
                  (Tesseract-OCR precisa estar instalado no sistema)
  Rodar:          python -m pokequant.main liga-scan
  Teste 1 carta:  python -m pokequant.main liga-scan --debug --card "Umbreon ex" --number 060/131
"""
from __future__ import annotations

import io
import re
import os
import time
import shutil
import logging
import datetime as dt
from urllib.parse import quote

from .. import config, db

log = logging.getLogger("pokequant.liga")

QUALITY_MAP = {"m": "M", "nm": "NM", "sp": "SP", "mp": "MP", "hp": "HP", "d": "D"}


def _search_url(name: str) -> str:
    """URL de BUSCA por nome (a Liga so abre a pagina da carta via link de resultado)."""
    return f"{config.LIGA_BASE}/?view=cards/card&card={quote(str(name).strip())}"


def _search_name(name: str) -> str:
    """Nome limpo p/ busca: tira sufixo ' - 161/167' e numero solto no fim."""
    s = str(name or "").strip()
    s = re.sub(r"\s*-\s*[A-Za-z0-9]+/[A-Za-z0-9]+\s*$", "", s)   # ' - 161/167'
    s = re.sub(r"\s+\d+/\d+\s*$", "", s)                          # ' 161/167'
    return s.strip()


def _norm_token(raw: str) -> str | None:
    """Normaliza o numero do coletor p/ casar: minusculo, sem zeros a esquerda no nucleo.
      '077a'->'77a'; 'TG03'->'tg3'; '161'->'161'; '03'->'3'; 'XY124'->'xy124'."""
    raw = str(raw or "").strip().lower()
    m = re.match(r"([a-z]*)0*(\d+)([a-z]*)$", raw)
    return (m.group(1) + m.group(2) + m.group(3)) if m else (raw or None)


def _parse_num(s: str) -> tuple[str | None, int | None]:
    """Retorna (token_coletor_normalizado, total_int|None). Preserva letras (prefixo/sufixo)
    p/ nao casar impressao errada; total so quando o denominador e puramente numerico.
      '161/167'->('161',167); '077a/108'->('77a',108); 'TG03/TG30'->('tg3',None);
      'XY124'->('xy124',None); '161'->('161',None); '03/∞'->('3',None)."""
    s = str(s or "").strip()
    m = re.match(r"\s*([A-Za-z0-9]+)\s*(?:/\s*([A-Za-z0-9]+|∞|inf))?", s, re.I)
    if not m:
        return None, None
    token = _norm_token(m.group(1))
    total = int(m.group(2)) if m.group(2) and re.fullmatch(r"\d+", m.group(2)) else None
    return token, total


def _resolve_card_url(page, name: str, number: str) -> str | None:
    """Busca por nome e casa o link cujo coletor(+total) bate com o nosso.
    CONSERVADOR: exige match de total quando o temos; sem total, so aceita se houver UM
    unico candidato (se ambiguo -> None), p/ nunca cachear preco de impressao errada."""
    my_tok, my_total = _parse_num(number)
    if my_tok is None:
        return None
    page.goto(_search_url(_search_name(name)), timeout=45000, wait_until="domcontentloaded")
    try:
        page.wait_for_load_state("networkidle", timeout=12000)
    except Exception:
        pass
    time.sleep(1.5)
    # ja caiu direto na pagina da carta? (match exato -> redirect)
    if page.query_selector("#marketplace-stores .store"):
        return page.url
    anchors = page.query_selector_all("a[href*='view=cards/card']")
    exact = None
    tok_matches = []     # [(url, total)] p/ anchors cujo coletor == my_tok
    for a in anchors:
        href = (a.get_attribute("href") or "").replace("&amp;", "&")
        if "num=" not in href or "ed=" not in href:
            continue
        mp = re.search(r"\(([A-Za-z0-9]+)\s*/\s*([A-Za-z0-9]+|∞|inf)\)", href)
        if not mp:
            continue
        if _norm_token(mp.group(1)) != my_tok:
            continue
        lt = int(mp.group(2)) if re.fullmatch(r"\d+", mp.group(2)) else None
        full = href if href.startswith("http") else config.LIGA_BASE + href
        if my_total is not None and lt == my_total and exact is None:
            exact = full
        tok_matches.append((full, lt))
    if exact:
        return exact
    # sem match de total: so 1 candidato distinto (senao ambiguo -> nao arrisca)
    distinct = {u for u, _ in tok_matches}
    return tok_matches[0][0] if len(distinct) == 1 else None


def _setup_tesseract():
    import pytesseract
    if shutil.which("tesseract"):
        return pytesseract
    for cand in (r"C:\Program Files\Tesseract-OCR\tesseract.exe",
                 r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe"):
        if os.path.exists(cand):
            pytesseract.pytesseract.tesseract_cmd = cand
            return pytesseract
    raise RuntimeError("Tesseract-OCR nao encontrado. Instale de "
                       "https://github.com/UB-Mannheim/tesseract/wiki")


def _ocr_price(png: bytes, pytesseract) -> float | None:
    from PIL import Image
    im = Image.open(io.BytesIO(png)).convert("L")
    im = im.resize((im.width * 3, im.height * 3))
    txt = pytesseract.image_to_string(
        im, config="--psm 7 -c tessedit_char_whitelist=R$0123456789.,")
    m = re.search(r"([\d.]+,\d{2})", txt)
    if not m:
        return None
    try:
        return float(m.group(1).replace(".", "").replace(",", "."))
    except ValueError:
        return None


def _meta(store_el) -> tuple[str, str]:
    """Idioma + condicao de UM elemento .store (so DOM, sem OCR = rapido)."""
    h = store_el.inner_html()
    lang = "ING" if "en.svg" in h else ("PT-BR" if "pt.svg" in h else "?")
    mq = re.search(r"quality_(\w+)", h)
    cond = QUALITY_MAP.get(mq.group(1).lower(), "?") if mq else "?"
    return lang, cond


def _price_of(store_el, pytesseract) -> float | None:
    pe = store_el.query_selector(".new-price")
    if not pe:
        return None
    try:
        pe.scroll_into_view_if_needed(timeout=3000)
    except Exception:
        pass
    for _ in range(2):
        try:
            png = pe.screenshot(timeout=5000)
        except Exception:                              # off-screen/instavel/coberto
            return None
        brl = _ocr_price(png, pytesseract)
        if brl:
            return brl
        time.sleep(0.3)
    return None


def _tick_filter(page, matcher_js: str) -> bool:
    """Marca o 1o checkbox de filtro (input[filter]) cujo <span> casa `matcher_js(txt)`
    e dispara o onclick (screenfilter.search) que re-consulta com os filtros ativos."""
    return bool(page.evaluate(r"""(matchSrc) => {
      const match = eval('(' + matchSrc + ')');
      for (const b of document.querySelectorAll('input[filter]')) {
        const sp = b.parentElement && b.parentElement.querySelector('span');
        if (sp && match(sp.textContent.trim())) {
          b.checked = true;
          b.dispatchEvent(new Event('change', {bubbles:true}));
          b.dispatchEvent(new Event('click', {bubbles:true}));  // onclick=screenfilter.search(key)
          return true;
        }
      }
      return false;
    }""", matcher_js))


def _apply_english_filter(page) -> bool:
    """Filtra Idioma=Inglês (e, se existir, Qualidade=NM) na sidebar -> as inglesas NM mais
    baratas sobem e renderizam (o marketplace so da layout a ~16, senao o ingles fica oculto).
    'Inglês' (exato) so existe no grupo Idiomas; '(NM)' so no grupo Qualidades. Retorna True
    se ha estoque ingles (achou o filtro Inglês), False caso contrario."""
    has_en = _tick_filter(page, "(t) => t === 'Inglês'")
    if has_en:
        # tb restringe a NM p/ a NM mais barata nao ser expulsa da janela de render por
        # ofertas jogadas (SP/MP) mais baratas; best-effort (o cod. tb confere cond em Python)
        _tick_filter(page, r"(t) => /\(NM\)/.test(t)")
    return has_en


def _wait_english_render(page):
    """Espera as ofertas inglesas re-renderizarem (em vez de sleep fixo)."""
    try:
        page.wait_for_function(
            "() => [...document.querySelectorAll('#marketplace-stores .store')]"
            ".some(s => s.innerHTML.includes('en.svg'))", timeout=8000)
    except Exception:
        time.sleep(3)


def _scrape_card(page, name, number, pytesseract, debug_dir=None) -> dict:
    url = _resolve_card_url(page, name, number)
    if not url:
        return {"url": _search_url(_search_name(name)), "n_total": 0,
                "brl": None, "n": 0, "unmatched": True}
    page.goto(url, timeout=45000, wait_until="domcontentloaded")
    try:
        page.wait_for_load_state("networkidle", timeout=15000)
    except Exception:
        pass
    time.sleep(2)
    try:
        page.evaluate("screenfilter && screenfilter.removeAll && screenfilter.removeAll()")
    except Exception:
        pass
    time.sleep(2)
    n_total = len(page.query_selector_all("#marketplace-stores .store"))
    has_en = _apply_english_filter(page)
    if not has_en:
        return {"url": url, "n_total": n_total, "brl": None, "n": 0}
    _wait_english_render(page)   # re-render das ofertas inglesas (sem sleep fixo)
    if debug_dir:
        os.makedirs(debug_dir, exist_ok=True)
        with open(os.path.join(debug_dir, "page.html"), "w", encoding="utf-8") as f:
            f.write(page.content())
        page.screenshot(path=os.path.join(debug_dir, "page.png"), full_page=True)
    # marketplace ja filtrado p/ ingles: OCRa o preco das NM que renderizaram, pega a menor
    prices = []
    for st in page.query_selector_all("#marketplace-stores .store"):
        lang, cond = _meta(st)
        if cond == "NM" and lang != "PT-BR":        # filtro garante ingles; confirma NM
            brl = _price_of(st, pytesseract)
            if brl:
                prices.append(brl)
    return {"url": url, "n_total": n_total,
            "brl": min(prices) if prices else None, "n": len(prices)}


def scan(cards: list[dict], debug=False) -> int:
    """cards: [{card_id, name, number}]. Cacheia o menor preco ING+NM em liga_prices."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        raise RuntimeError("Playwright nao instalado: pip install playwright && "
                           "python -m playwright install chromium")
    pytesseract = _setup_tesseract()
    today = dt.date.today().isoformat()
    dbg = str(config.DATA_DIR / "liga_debug") if debug else None
    rows, found = [], 0
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_context(locale="pt-BR").new_page()
        for i, c in enumerate(cards, 1):
            try:
                r = _scrape_card(page, c["name"], c["number"], pytesseract,
                                 debug_dir=dbg if i == 1 else None)
            except Exception as exc:                   # noqa: BLE001
                log.warning("Liga falhou p/ %s: %s", c.get("name"), exc)
                continue
            if r.get("brl"):
                found += 1
                rows.append({"card_id": int(c["card_id"]), "language": "ING",
                             "condition": "NM", "liga_brl": r["brl"],
                             "n_listings": r["n"], "url": r["url"], "snapshot": today})
            log.info("  [%d/%d] %s: ING/NM=%s (%d ofertas)", i, len(cards),
                     str(c.get("name"))[:26], r.get("brl"), r.get("n_total", 0))
            time.sleep(config.LIGA_REQUEST_SLEEP)
        browser.close()
    if rows:
        with db.connect() as conn:
            conn.executemany(
                """INSERT OR REPLACE INTO liga_prices
                   (card_id,language,condition,liga_brl,n_listings,url,snapshot)
                   VALUES(:card_id,:language,:condition,:liga_brl,:n_listings,:url,:snapshot)""",
                rows)
    log.info("Liga scan: %d/%d cartas com preco ING/NM", found, len(cards))
    return found

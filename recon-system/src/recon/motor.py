"""
MOTOR DE CONCILIAÇÃO: junta as três fontes e produz, por fundo e data, o resultado que a API entrega.

Regras de casamento
-------------------
Ações (3 vias)
    ADM x sistema   ticker normalizado ("ACME3 BZ Equity" e "ACME3" viram "ACME3").
    ADM x broker    1) ticker normalizado, quando o broker usa o mesmo código (API local);
                    2) ISIN como ponte. O ISIN vem do ADM e, na falta, do cadastro de produtos do sistema.
                    Broker com símbolo próprio (extrato IBKR) casa SÓ por ISIN.
                    Cada posição do broker é consumida uma única vez; o que sobrar vira linha "só no broker".
    Status          "bad"  (vermelho) quantidade diverge em algum par (tolerância: 0,5 ação);
                    "warn" (âmbar)    quantidades batem, mas o financeiro ADM x sistema diverge
                                      (> max(1,00; 0,1% do ADM)), ou não há chave para conferir no broker.
Futuros (2 vias, ADM x sistema)
    1) ISIN (código B3 x cadastro do sistema); 2) radical do contrato ("DOL", "ES") para o que sobrar.
    Status só pela quantidade: o ajuste do ADM e o P&L do sistema são conceitos diferentes.
Títulos públicos (2 vias)
    Comparados pelo total financeiro: os códigos do ADM e do sistema não casam 1:1.

Cada linha leva um "motivo" legível (ausente em uma fonte, provável evento corporativo, casado por
ISIN...), que não altera o status: só ajuda o back office a investigar. Cada fonte é carregada
isoladamente: se o broker cair, ainda sai ADM x sistema.
"""
from __future__ import annotations

import datetime as dt
import logging
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from .config import Config, Fundo, Tolerancias
from .fontes.base import FonteAdministrador, FonteBroker, FonteSistema
from .modelos import BookBroker, CarteiraAdm, CarteiraSistema, LinhaAcao, LinhaFuturo, Nav
from .normalizacao import norm_ticker

log = logging.getLogger(__name__)

RAZOES_EVENTO = (2, 3, 4, 5, 8, 10, 20, 50, 100)


def _r(x: float | None) -> float | None:
    return None if x is None else round(float(x), 2)


# ============================================================================================
#  AÇÕES (3 vias)
# ============================================================================================
@dataclass
class _Agregado:
    qtd: float = 0.0
    valor: float = 0.0
    _px_num: float = 0.0
    _px_den: float = 0.0
    isin: str = ""

    @property
    def preco(self) -> float:
        return self._px_num / self._px_den if self._px_den else 0.0


def _agregar(linhas: list[LinhaAcao]) -> dict[str, _Agregado]:
    """Agrega por ticker normalizado: soma qtd e valor; preço = média ponderada por |qtd|."""
    agg: dict[str, _Agregado] = {}
    for ln in linhas:
        k = norm_ticker(ln.ticker)
        if not k:
            continue
        a = agg.setdefault(k, _Agregado())
        a.qtd += ln.qtd
        a.valor += ln.valor
        a._px_num += ln.preco * abs(ln.qtd)
        a._px_den += abs(ln.qtd)
        if not a.isin and ln.isin:
            a.isin = ln.isin
    return agg


class _IndiceBroker:
    """Busca no book do broker por ticker e/ou ISIN, consumindo cada posição uma única vez."""

    def __init__(self, book: BookBroker):
        self.book = book
        self.por_ticker: dict[str, list[int]] = defaultdict(list)
        self.por_isin: dict[str, list[int]] = defaultdict(list)
        for i, p in enumerate(book.posicoes):
            if book.casa_por_ticker:
                self.por_ticker[norm_ticker(p.simbolo)].append(i)
            if p.isin:
                self.por_isin[p.isin].append(i)
        self.usados: set[int] = set()

    def buscar(self, chave: str, isin: str) -> tuple[float | None, str, str]:
        """(qtd, símbolos no broker, via) com via em: ticker | isin | ausente | sem_chave."""
        candidatos: list[tuple[list[int], str]] = []
        if self.book.casa_por_ticker:
            candidatos.append((self.por_ticker.get(chave, []), "ticker"))
        if isin:
            candidatos.append((self.por_isin.get(isin, []), "isin"))
        for idx, via in candidatos:
            livres = [i for i in idx if i not in self.usados]
            if livres:
                self.usados.update(livres)
                pos = [self.book.posicoes[i] for i in livres]
                return sum(p.qtd for p in pos), ", ".join(sorted({p.simbolo for p in pos})), via
        if not self.book.casa_por_ticker and not isin:
            return None, "", "sem_chave"   # não há como procurar: não dá para afirmar que falta
        return 0.0, "", "ausente"          # book completo carregado e o ativo não está lá

    def sobras(self):
        return [p for i, p in enumerate(self.book.posicoes) if i not in self.usados]


def _razao_evento(qa: float, qs: float, va: float, vs: float, tol: Tolerancias) -> int | None:
    """Razão inteira entre as quantidades com financeiro igual: assinatura de desdobramento/grupamento."""
    if tol.qtd_zero(qa) or tol.qtd_zero(qs) or (qa > 0) != (qs > 0) or not tol.valor_ok(va - vs, va):
        return None
    maior, menor = max(abs(qa), abs(qs)), min(abs(qa), abs(qs))
    for n in RAZOES_EVENTO:
        if abs(maior - n * menor) <= tol.quantidade:
            return n
    return None


def _motivo_acao(qa, qs, qb, va, vs, via, simb_brk, chave, tol: Tolerancias, avisa_isin: bool = True) -> str:
    m: list[str] = []
    if tol.qtd_zero(qa) and not tol.qtd_zero(qs):
        m.append("ausente no ADM" if not tol.qtd_zero(qb) else "só no sistema")
    elif not tol.qtd_zero(qa) and tol.qtd_zero(qs):
        m.append("ausente no sistema")
    elif abs(qa - qs) > tol.quantidade:
        n = _razao_evento(qa, qs, va, vs, tol)
        m.append(f"provável evento corporativo: razão {n}:1 entre ADM e sistema com financeiro igual"
                 if n else "qtd ADM x sistema diverge")
    if not tol.qtd_zero(qa):
        if via == "ausente":
            m.append("ausente no broker")
        elif qb is not None and abs(qa - qb) > tol.quantidade:
            m.append("qtd ADM x broker diverge")
    if via == "sem_chave":
        m.append("sem ISIN para conferir no broker")
    if not m and not tol.valor_ok(va - vs, va):
        m.append("preço/financeiro ADM x sistema diverge")
    # só é notícia quando o broker costuma casar por ticker (ex.: ticker trocado depois de evento)
    if avisa_isin and via == "isin" and simb_brk and norm_ticker(simb_brk) != chave:
        m.append(f"casado por ISIN (broker: {simb_brk})")
    return "; ".join(m)


def bloco_acoes(adm: CarteiraAdm, sis: CarteiraSistema, book: BookBroker | None, tol: Tolerancias) -> dict:
    adm_agg, sis_agg = _agregar(adm.acoes), _agregar(sis.acoes)
    # ponte ticker -> ISIN: o ADM prevalece; o cadastro do sistema cobre o que o ADM não tem
    isin_de = {k: a.isin for k, a in sis_agg.items() if a.isin}
    isin_de.update({k: a.isin for k, a in adm_agg.items() if a.isin})
    indice = _IndiceBroker(book) if book is not None else None

    linhas = []
    for k in sorted(set(adm_agg) | set(sis_agg)):
        a, s = adm_agg.get(k), sis_agg.get(k)
        qa, qs = (a.qtd if a else 0.0), (s.qtd if s else 0.0)
        va, vs = (a.valor if a else 0.0), (s.valor if s else 0.0)
        qb, simb_brk, via = indice.buscar(k, isin_de.get(k, "")) if indice else (None, "", "")
        if tol.qtd_zero(qa) and tol.qtd_zero(qs) and tol.qtd_zero(qb):
            continue  # ruído: zerado em todas as fontes

        dqs = qa - qs
        dqb = (qa - qb) if qb is not None else None
        dv = va - vs
        if abs(dqs) > tol.quantidade or (dqb is not None and abs(dqb) > tol.quantidade):
            status = "bad"
        elif not tol.valor_ok(dv, va) or via == "sem_chave":
            status = "warn"
        else:
            status = "ok"
        pa, ps = (a.preco if a else None), (s.preco if s else None)
        linhas.append({
            "ativo": k, "isin": isin_de.get(k, ""),
            "qty_adm": _r(qa), "qty_sis": _r(qs), "qty_brk": _r(qb),
            "price_adm": _r(pa), "price_sis": _r(ps),
            "value_adm": _r(va), "value_sis": _r(vs),
            "diff_qty_sis": _r(dqs), "diff_qty_brk": _r(dqb),
            "diff_price": _r(pa - ps) if (pa is not None and ps is not None) else None,
            "diff_value": _r(dv), "status": status,
            "motivo": _motivo_acao(qa, qs, qb, va, vs, via, simb_brk, k, tol,
                                   avisa_isin=book is not None and book.casa_por_ticker),
        })

    # posições que só existem no broker
    if indice:
        chaves = set(adm_agg) | set(sis_agg)
        for p in indice.sobras():
            if tol.qtd_zero(p.qtd):
                continue
            chave = norm_ticker(p.simbolo) or p.isin
            if chave in chaves:
                chave = f"{chave} (broker)"
            motivo = "só no broker" + ("" if p.isin or book.casa_por_ticker else "; símbolo sem ISIN no extrato")
            linhas.append({
                "ativo": chave, "isin": p.isin,
                "qty_adm": 0.0, "qty_sis": 0.0, "qty_brk": _r(p.qtd),
                "price_adm": None, "price_sis": None, "value_adm": 0.0, "value_sis": 0.0,
                "diff_qty_sis": 0.0, "diff_qty_brk": _r(-p.qtd), "diff_price": None, "diff_value": 0.0,
                "status": "bad", "motivo": motivo,
            })

    linhas.sort(key=lambda r: r["ativo"])
    return {
        "name": "Ações", "key": "acoes", "has_broker": indice is not None,
        "broker_label": book.tipo if book is not None else None,
        "rows": linhas, "n_diff": sum(r["status"] != "ok" for r in linhas),
        "totals": {"value_adm": _r(sum(a.valor for a in adm_agg.values())),
                   "value_sis": _r(sum(s.valor for s in sis_agg.values()))},
    }


# ============================================================================================
#  FUTUROS (2 vias: ADM x sistema)
# ============================================================================================
@dataclass
class _Balde:
    rotulo: str
    isin: str
    radical: str
    qtd: float = 0.0
    valor: float = 0.0


def _baldes(futuros: list[LinhaFuturo]) -> tuple[dict[str, _Balde], dict[str, _Balde]]:
    """Agrupa por ISIN; quem não tem ISIN é agrupado pelo radical do contrato."""
    por_isin: dict[str, _Balde] = {}
    por_rad: dict[str, _Balde] = {}
    for f in futuros:
        isin = (f.isin or "").strip()
        alvo, chave = (por_isin, isin) if isin else (por_rad, f.radical)
        b = alvo.setdefault(chave, _Balde(rotulo=f.codigo, isin=isin, radical=f.radical))
        b.qtd += f.qtd
        b.valor += f.valor
    return por_isin, por_rad


def bloco_futuros(adm: CarteiraAdm, sis: CarteiraSistema, tol: Tolerancias) -> dict:
    a_isin, a_rad = _baldes(adm.futuros)
    s_isin, s_rad = _baldes(sis.futuros)
    usados_si: set[str] = set()
    usados_sr: set[str] = set()

    def por_radical(rad: str, aceita_com_isin: bool) -> _Balde | None:
        if rad in s_rad and rad not in usados_sr:
            usados_sr.add(rad)
            return s_rad[rad]
        if aceita_com_isin:
            for isin, sb in s_isin.items():
                if isin not in usados_si and sb.radical == rad:
                    usados_si.add(isin)
                    return sb
        return None

    pares: list[tuple[_Balde | None, _Balde | None, str]] = []
    sem_par = []
    for isin, ab in a_isin.items():                       # passe 1: ISIN x ISIN
        sb = s_isin.get(isin)
        if sb:
            usados_si.add(isin)
            pares.append((ab, sb, "isin"))
        else:
            sem_par.append(ab)
    # passe 2: radical. ADM com ISIN sem par só casa com futuro do sistema SEM ISIN
    # (ISIN diferente no sistema = outro vencimento); ADM sem ISIN aceita os dois.
    for ab in sem_par:
        sb = por_radical(ab.radical, aceita_com_isin=False)
        pares.append((ab, sb, "radical" if sb else ""))
    for rad, ab in a_rad.items():
        sb = por_radical(rad, aceita_com_isin=True)
        pares.append((ab, sb, "radical" if sb else ""))
    # passe 3: sobras do sistema
    pares += [(None, sb, "") for isin, sb in s_isin.items() if isin not in usados_si]
    pares += [(None, sb, "") for rad, sb in s_rad.items() if rad not in usados_sr]

    linhas = []
    for a, s, via in pares:
        qa, qs = (a.qtd if a else 0.0), (s.qtd if s else 0.0)
        if tol.qtd_zero(qa) and tol.qtd_zero(qs):
            continue
        va, vs = (a.valor if a else 0.0), (s.valor if s else 0.0)
        dq = qa - qs
        status = "bad" if abs(dq) > tol.quantidade else "ok"
        if a is None:
            motivo = "só no sistema"
        elif s is None:
            motivo = "só no ADM"
        else:
            motivo = "qtd ADM x sistema diverge" if status == "bad" else ""
            if via == "radical":
                motivo = "; ".join(x for x in (motivo, f"casado por radical (sistema: {s.rotulo})") if x)
        isin = (a.isin if a else "") or (s.isin if s else "")
        linhas.append({
            "ativo": a.rotulo if a else s.rotulo, "isin": isin if len(isin) > 8 else "",
            "qty_adm": _r(qa), "qty_sis": _r(qs), "qty_brk": None,
            "price_adm": None, "price_sis": None,
            "value_adm": _r(va), "value_sis": _r(vs),
            "diff_qty_sis": _r(dq), "diff_qty_brk": None, "diff_price": None,
            "diff_value": _r(va - vs), "status": status, "motivo": motivo,
        })
    linhas.sort(key=lambda r: r["ativo"])
    return {"name": "Futuros", "key": "futuros", "has_broker": False, "broker_label": None,
            "rows": linhas, "n_diff": sum(r["status"] != "ok" for r in linhas), "totals": {}}


# ============================================================================================
#  TÍTULOS PÚBLICOS (2 vias, por total) - só fundos locais
# ============================================================================================
def bloco_titulos(adm: CarteiraAdm, sis: CarteiraSistema, tol: Tolerancias) -> dict:
    v_adm = sum(t.valor for t in adm.titulos)
    v_sis = sum(t.valor for t in sis.titulos)
    linhas = []
    if adm.titulos or sis.titulos:
        ok = tol.valor_ok(v_adm - v_sis, v_adm)
        linhas.append({
            "ativo": "TOTAL TÍTULOS PÚBLICOS", "isin": "",
            "qty_adm": None, "qty_sis": None, "qty_brk": None, "price_adm": None, "price_sis": None,
            "value_adm": _r(v_adm), "value_sis": _r(v_sis),
            "diff_qty_sis": None, "diff_qty_brk": None, "diff_price": None,
            "diff_value": _r(v_adm - v_sis), "status": "ok" if ok else "bad",
            "motivo": "" if ok else "total financeiro ADM x sistema diverge",
        })
    return {"name": "Títulos Públicos", "key": "titulos", "has_broker": False, "broker_label": None,
            "rows": linhas, "n_diff": sum(r["status"] != "ok" for r in linhas), "totals": {}}


# ============================================================================================
#  ORQUESTRAÇÃO
# ============================================================================================
class Conciliador:
    def __init__(self, config: Config, adm: FonteAdministrador, sistema: FonteSistema,
                 brokers: dict[str, FonteBroker]):
        self.config = config
        self.adm = adm
        self.sistema = sistema
        self.brokers = brokers

    @classmethod
    def de_config(cls, config: Config) -> "Conciliador":
        from .fontes import criar_fontes
        return cls(config, *criar_fontes(config))

    def rotulo_broker(self, fundo: Fundo) -> str:
        b = self.brokers.get(fundo.broker)
        return b.tipo if b else fundo.broker

    def conciliar(self, chave: str, data: dt.date) -> dict:
        fundo = self.config.fundo(chave)
        tol = self.config.tolerancias
        d = data.isoformat()
        fontes: dict[str, dict] = {}
        log.info("conciliando %s em %s", chave, d)

        adm: CarteiraAdm | None = None
        try:
            adm = self.adm.carregar(fundo, data)
            fontes["adm"] = {"ok": True, "arquivo": Path(adm.origem).name, "nome": adm.cabecalho.nome}
        except Exception as e:  # noqa: BLE001 - fonte indisponível vira status, não derruba a resposta
            log.warning("ADM indisponível (%s %s): %s", chave, d, e)
            fontes["adm"] = {"ok": False, "error": str(e)}

        sis: CarteiraSistema | None = None
        nav = Nav()
        try:
            sis = self.sistema.posicoes(fundo, data)
            nav = self.sistema.nav(fundo.entidade, data)
            fontes["system"] = {"ok": True, "entity": fundo.entidade}
        except Exception as e:  # noqa: BLE001
            log.warning("sistema indisponível (%s %s): %s", chave, d, e)
            fontes["system"] = {"ok": False, "error": str(e)}

        book: BookBroker | None = None
        rotulo = self.rotulo_broker(fundo)
        try:
            fonte_brk = self.brokers[fundo.broker]
            book = fonte_brk.posicoes(fundo, data)
            fontes["broker"] = {
                "ok": True, "type": book.tipo, "account": fundo.conta_broker, "symbols": len(book.posicoes),
                "arquivo": book.origem, "nav": book.nav, "avisos": book.avisos,
                "file_date": book.data_arquivo.isoformat() if book.data_arquivo else None,
            }
        except Exception as e:  # noqa: BLE001
            log.warning("broker indisponível (%s %s): %s", chave, d, e)
            fontes["broker"] = {"ok": False, "type": rotulo, "error": str(e)}

        classes, resumo, kpis, erros = [], [], {}, []

        def seguro(rotulo_bloco, fn):
            try:
                return fn()
            except Exception as e:  # noqa: BLE001 - uma classe que falhe não derruba as outras
                log.exception("falha no bloco %s", rotulo_bloco)
                erros.append(f"{rotulo_bloco}: {type(e).__name__}: {e}")
                return None

        if adm is not None and sis is not None:
            blocos = [seguro("acoes", lambda: bloco_acoes(adm, sis, book, tol)),
                      seguro("futuros", lambda: bloco_futuros(adm, sis, tol))]
            if fundo.domestico:
                blocos.append(seguro("titulos", lambda: bloco_titulos(adm, sis, tol)))
            classes = [b for b in blocos if b]

            cab = adm.cabecalho
            kpis = {
                "ccy": fundo.moeda,
                "cota_adm": cab.valor_cota, "cota_sis": nav.cota,
                "diff_cota": (cab.valor_cota - nav.cota) if nav.cota is not None else None,
                "pl_adm": cab.pl, "pl_sis": nav.pl,
                "diff_pl": (cab.pl - nav.pl) if nav.pl is not None else None,
                "pl_broker": book.nav if book is not None else None,
            }
            resumo.append({"label": f"Caixa ADM ({fundo.moeda})", "adm": _r(adm.caixa),
                           "sistema": None, "diff": None, "status": "info"})
            if fundo.cota_offshore:
                cartao = seguro("cota_offshore", lambda: self._cartao_offshore(fundo, adm, data, tol))
                if cartao:
                    resumo.append(cartao)

        total = sum(c["n_diff"] for c in classes)
        fontes_ok = fontes["adm"]["ok"] and fontes["system"]["ok"]
        geral = "ok" if (fontes_ok and total == 0) else ("bad" if total > 0 else "warn")
        log.info("%s %s: %d divergência(s), status %s", chave, d, total, geral)
        return {
            "fund": {"key": fundo.chave, "label": fundo.nome, "entity": fundo.entidade,
                     "broker": rotulo, "ccy": fundo.moeda, "domestic": fundo.domestico},
            "date": d,
            "generated_at": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "sources": fontes, "kpis": kpis, "classes": classes, "summary": resumo,
            "n_diff_total": total, "overall": geral, "errors": erros,
        }

    def _cartao_offshore(self, fundo: Fundo, adm: CarteiraAdm, data: dt.date, tol: Tolerancias) -> dict | None:
        """Cota do fundo offshore no master: ADM (BRL) x NAV do offshore no sistema (USD) x USDBRL."""
        co = fundo.cota_offshore
        v_adm = adm.valor_cotas(co.isin)
        if not v_adm:
            return None
        nav_off = self.sistema.nav(co.entidade, data)
        fx = self.sistema.fx_usdbrl(data)
        v_sis = nav_off.pl * fx if (nav_off.pl is not None and fx) else None
        diff = v_adm - v_sis if v_sis is not None else None
        return {
            "label": f"Cota offshore ({co.entidade}, BRL)",
            "adm": _r(v_adm), "sistema": _r(v_sis), "diff": _r(diff),
            "status": ("ok" if tol.valor_ok(diff, v_adm) else "bad") if diff is not None else "info",
            "note": (f"Sistema = NAV {co.entidade} (USD) x USDBRL {fx:.4f}" if fx
                     else f"Sistema = NAV {co.entidade} (USD): câmbio indisponível"),
        }

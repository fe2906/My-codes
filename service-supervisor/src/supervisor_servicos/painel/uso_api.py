"""
Consumo de API paga por token (ex.: LLM) por serviço e modelo, para o painel.

Fonte: os arquivos que os bots gravam com cliente.registrar_uso() em <runtime>/uso/<serviço>_<AAAAMMDD>.jsonl
(uma linha por chamada). Custo = equivalente em preço de tabela (painel.json -> uso_api.precos, US$ por milhão).

Leitura incremental: por arquivo, guarda até onde já leu (só linhas completas) e o tamanho; arquivo que encolheu
foi reescrito e é relido do zero; arquivo que sumiu sai da conta. Linha estranha é contada, nunca derruba a coleta.
Modelo fora da tabela (ou categoria de token sem preço): os tokens contam e o custo aparece como mínimo ("≥").
"""
from __future__ import annotations

import datetime as dt
import json
import os
import time
from pathlib import Path

CAMPOS = ("chamadas", "entrada", "saida", "cache_lido", "cache_escrita")
JANELAS = (("hoje", 0), ("7d", 6), ("30d", 29))
DIAS_GUARDADOS = 35


def _int(v) -> int:
    try:
        return max(int(v or 0), 0)
    except (TypeError, ValueError, OverflowError):     # OverflowError: o json aceita 1e999 (infinito)
        return 0


def custo_usd(modelo: str, r: dict, precos: dict) -> float | None:
    """Custo equivalente em US$. None = sem preço para o modelo ou para alguma categoria de token usada."""
    p = precos.get(modelo)
    if not isinstance(p, dict):
        return None
    total = 0.0
    for campo in ("entrada", "saida", "cache_lido", "cache_escrita"):
        n = _int(r.get(campo))
        if not n:
            continue
        preco = p.get(campo)
        if not isinstance(preco, (int, float)) or isinstance(preco, bool) or preco < 0:
            return None
        total += n * float(preco)
    return total / 1_000_000


class Coletor:
    """Lê os registros aos poucos. Só a thread de coleta do painel usa (sem trava)."""

    def __init__(self, pasta: Path, precos: dict | None = None):
        self.pasta = Path(pasta)
        self.precos = precos if isinstance(precos, dict) else {}
        self.arqs: dict[str, dict] = {}

    def coletar(self) -> dict:
        t0 = time.time()
        erros = 0
        vistos = set()
        if self.pasta.is_dir():
            for arq in self.pasta.glob("*.jsonl"):
                vistos.add(str(arq))
                try:
                    self._ler(arq)
                except OSError:
                    erros += 1                            # travado ou apagado no meio: tenta de novo na próxima
        for k in [k for k in self.arqs if k not in vistos]:
            del self.arqs[k]
        return self._foto(erros, time.time() - t0)

    def _ler(self, arq: Path) -> None:
        chave = str(arq)
        st = os.stat(arq)
        a = self.arqs.get(chave)
        if a is not None and st.st_size == a["pos"]:
            return
        if a is None or st.st_size < a["pos"]:            # novo ou reescrito: do começo
            a = self.arqs[chave] = {"pos": 0, "dias": {}, "ruins": 0}
        with open(arq, "rb") as f:
            f.seek(a["pos"])
            for linha in f:
                if not linha.endswith(b"\n"):              # ainda sendo escrita: fica para a próxima
                    break
                a["pos"] += len(linha)
                try:
                    self._linha(a, linha)
                except Exception:  # noqa: BLE001 - linha estranha só conta
                    a["ruins"] += 1

    def _linha(self, a: dict, linha: bytes) -> None:
        e = json.loads(linha)
        if not isinstance(e, dict) or not isinstance(e.get("modelo"), str) or not e["modelo"]:
            a["ruins"] += 1
            return
        quando = dt.datetime.fromisoformat(str(e.get("quando"))[:19])
        valores = (1, *(_int(e.get(c)) for c in CAMPOS[1:]))
        custo = custo_usd(e["modelo"], e, self.precos)
        t = a["dias"].setdefault((quando.date().isoformat(), str(e.get("servico") or "?"), e["modelo"]),
                                 [0, 0, 0, 0, 0, 0.0, 0, ""])
        for i, v in enumerate(valores):
            t[i] += v
        if custo is None:
            t[6] += 1
        else:
            t[5] += custo
        iso = quando.isoformat(timespec="seconds")
        if iso > t[7]:
            t[7] = iso

    def _foto(self, erros: int, seg: float) -> dict:
        corte = (dt.date.today() - dt.timedelta(days=DIAS_GUARDADOS)).isoformat()
        dias: dict[tuple, dict] = {}
        desde = None
        for a in self.arqs.values():
            for (dia, servico, modelo), t in a["dias"].items():
                if dia < corte:
                    continue
                desde = dia if desde is None or dia < desde else desde
                r = dias.setdefault((dia, servico, modelo), {"dia": dia, "servico": servico, "modelo": modelo,
                                                               **{c: 0 for c in CAMPOS}, "custo_usd": 0.0,
                                                               "sem_preco": 0, "ultima": ""})
                for i, c in enumerate(CAMPOS):
                    r[c] += t[i]
                r["custo_usd"] += t[5]
                r["sem_preco"] += t[6]
                r["ultima"] = max(r["ultima"], t[7])
        return {"dias": sorted(dias.values(), key=lambda r: (r["dia"], r["servico"], r["modelo"])), "desde": desde,
                "arquivos": len(self.arqs), "erros": erros, "duracao_ms": int(seg * 1000),
                "linhas_ruins": sum(a["ruins"] for a in self.arqs.values())}


def _zero() -> dict:
    return {**{c: 0 for c in CAMPOS}, "custo_usd": 0.0, "sem_preco": 0}


def resumo(foto: dict | None, hoje: dt.date, cfg: dict | None = None, titulos: dict | None = None) -> dict:
    """Janelas hoje / 7 dias / 30 dias por (serviço, modelo) e os totais."""
    if not isinstance(foto, dict) or not isinstance(foto.get("dias"), list):
        return {"disponivel": False}
    cfg = cfg if isinstance(cfg, dict) else {}
    nomes = cfg.get("modelos") if isinstance(cfg.get("modelos"), dict) else {}
    titulos = titulos or {}
    linhas: dict[tuple, dict] = {}
    totais = {j: _zero() for j, _ in JANELAS}
    for r in foto["dias"]:
        try:
            idade = max((hoje - dt.date.fromisoformat(r["dia"])).days, 0)   # relógio adiantado: conta como hoje
        except (KeyError, TypeError, ValueError):
            continue
        if idade > JANELAS[-1][1]:
            continue
        x = linhas.setdefault((r["servico"], r["modelo"]), {
            "servico": r["servico"], "titulo": titulos.get(r["servico"], r["servico"]), "modelo": r["modelo"],
            "modelo_nome": nomes.get(r["modelo"], r["modelo"]), "ultima": "", **{j: _zero() for j, _ in JANELAS}})
        x["ultima"] = max(x["ultima"], r.get("ultima") or "")
        for j, lim in JANELAS:
            if idade <= lim:
                for c in (*CAMPOS, "custo_usd", "sem_preco"):
                    x[j][c] += r.get(c) or 0
                    totais[j][c] += r.get(c) or 0
    lista = sorted(linhas.values(), key=lambda x: (-x["30d"]["custo_usd"], x["servico"], x["modelo"]))
    for j, _ in JANELAS:
        tot = totais[j]["custo_usd"]
        for x in lista:
            x[j]["pct"] = round(100 * x[j]["custo_usd"] / tot, 1) if tot > 0 else None
    return {"disponivel": True, "linhas": lista, "totais": totais, "desde": foto.get("desde"),
            "precos_fonte": cfg.get("precos_fonte"), "arquivos": foto.get("arquivos"), "erros": foto.get("erros") or 0,
            "linhas_ruins": foto.get("linhas_ruins") or 0}

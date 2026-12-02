"""
Gera os arquivos de exemplo SINTÉTICOS a partir de `cenario.py`:

    exemplos/adm/<AAAA>/<MM>/<AAAAMMDD> - <fundo>.xml   carteira do administrador (XML ANBIMA 4.01)
    exemplos/broker_api/<conta>_<AAAAMMDD>.json          respostas gravadas da API do broker (mock)
    exemplos/ibkr/<AAAA>/<conta>_<AAAAMMDD>.csv          extrato de atividade estilo IBKR

Uso:  python scripts/gerar_exemplos.py [--destino exemplos]
Determinístico: rodar de novo produz arquivos idênticos.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import io
import json
import os
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(os.path.abspath(__file__)).parent))

import cenario as C  # noqa: E402

RAIZ = Path(os.path.abspath(__file__)).parents[1]
CNPJ_FICTICIO = "00000000000000"


def _n(v: float, dec: int = 2) -> str:
    return f"{v:.{dec}f}"


def _sub(pai: ET.Element, tag: str, texto="") -> ET.Element:
    el = ET.SubElement(pai, tag)
    el.text = "" if texto is None else str(texto)
    return el


def _no(pai: ET.Element, tag: str, campos: list[tuple[str, object]]) -> None:
    el = ET.SubElement(pai, tag)
    for k, v in campos:
        _sub(el, k, v)


# --------------------------------------------------------------------------------------------
#  XML ANBIMA 4.01
# --------------------------------------------------------------------------------------------
def xml_adm(chave: str, data: dt.date) -> bytes:
    f, c = C.FUNDOS[chave], C.carteira(chave, data)
    pl = C.pl_adm(chave, data)
    provisoes = sum(v for _, v in c.provisoes)
    raiz = ET.Element("arquivoposicao_4_01")
    fundo = ET.SubElement(raiz, "fundo")
    _no(fundo, "header", [
        ("isin", ""), ("cnpj", CNPJ_FICTICIO), ("nome", f.nome), ("dtposicao", f"{data:%Y%m%d}"),
        ("nomeadm", "ADMINISTRADORA FICTICIA S.A."), ("cnpjadm", CNPJ_FICTICIO),
        ("nomegestor", "GESTORA FICTICIA LTDA"), ("cnpjgestor", CNPJ_FICTICIO),
        ("nomecustodiante", "CUSTODIANTE FICTICIO S.A."), ("cnpjcustodiante", CNPJ_FICTICIO),
        ("valorcota", _n(C.cota(pl, chave), 8)), ("quantidade", _n(f.qtd_cotas, 8)),
        ("patliq", _n(pl)), ("valorativos", _n(pl + provisoes)), ("valorreceber", "0.00"),
        ("valorpagar", _n(provisoes)), ("vlcotasemitir", "0.00"), ("vlcotasresgatar", "0.00"),
        ("codanbid", ""), ("tipofundo", "FIM" if f.moeda == "BRL" else "OFFSHORE"), ("nivelrsc", ""),
    ])

    for t in c.titulos:
        _no(fundo, "titpublico", [
            ("isin", t.isin), ("codativo", t.codativo), ("cusip", ""), ("dtemissao", ""), ("dtoperacao", ""),
            ("dtvencimento", f"{t.vencimento:%Y%m%d}"), ("qtdisponivel", _n(t.qtd, 8)), ("qtgarantia", "0.00000000"),
            ("depgar", "0"), ("pucompra", _n(t.pu, 8)), ("puvencimento", "0.00000000"), ("puposicao", _n(t.pu, 8)),
            ("puemissao", "0.00000000"), ("principal", _n(t.principal)), ("tributos", "0.00"),
            ("valorfindisp", _n(t.principal)), ("valorfinemgar", "0.00"), ("coupom", "0.00"),
            ("indexador", "SELIC" if t.fator == "LFT" else "PRE"), ("percindex", "100.00"),
            ("caracteristica", "N"), ("percprovcred", "0.00"), ("classeoperacao", "C"),
            ("idinternoativo", ""), ("nivelrsc", ""),
        ])

    for a in c.acoes:
        if not a.adm:
            continue
        q, px = a.qtd[0], a.preco[0]
        classe = "C" if q >= 0 else "T"
        disp = abs(q) - a.garantia
        _no(fundo, "acoes", [
            ("isin", a.isin), ("cusip", ""), ("codativo", a.adm), ("qtdisponivel", _n(disp, 8)), ("lote", "1"),
            ("qtgarantia", _n(a.garantia, 8)), ("valorfindisp", _n(disp * px)),
            ("valorfinemgar", _n(a.garantia * px)), ("tributos", "0.00"), ("puposicao", _n(px, 8)),
            ("percprovcred", "0.00"), ("tpconta", "1"), ("classeoperacao", classe), ("dtvencalug", ""),
            ("txalug", "0.00"), ("cnpjinter", ""),
        ])
        if a.doado:  # nó informativo do aluguel doado (o motor ignora: a ação já está no nó C)
            _no(fundo, "acoes", [
                ("isin", a.isin), ("cusip", ""), ("codativo", a.adm), ("qtdisponivel", _n(a.doado, 8)),
                ("lote", "1"), ("qtgarantia", "0.00000000"), ("valorfindisp", _n(a.doado * px)),
                ("valorfinemgar", "0.00"), ("tributos", "0.00"), ("puposicao", _n(px, 8)),
                ("percprovcred", "0.00"), ("tpconta", "1"), ("classeoperacao", "D"),
                ("dtvencalug", f"{data + dt.timedelta(days=90):%Y%m%d}"), ("txalug", "1.50"), ("cnpjinter", ""),
            ])

    for fu in c.futuros:
        q = fu.qtd[0]
        q_xml = -q if fu.ativo.upper().startswith("DI1") else q   # desfaz a inversão do DI1
        _no(fundo, "futuros", [
            ("isin", fu.isin_adm), ("ativo", fu.ativo), ("cnpjcorretora", CNPJ_FICTICIO), ("serie", fu.serie),
            ("quantidade", _n(abs(q_xml), 8)), ("vltotalpos", "0.00"), ("tributos", "0.00"),
            ("dtvencimento", f"{fu.vencimento:%Y%m%d}"), ("vlajuste", _n(fu.ajuste)),
            ("classeoperacao", "C" if q_xml >= 0 else "V"), ("hedge", "N"), ("tphedge", "0"),
        ])

    if chave == "ALFA":
        _no(fundo, "cotas", [
            ("isin", C.ISIN_COTA_GLOBAL), ("cnpjfundo", ""), ("qtdisponivel", _n(C.FUNDOS["GLOBAL"].qtd_cotas, 8)),
            ("qtgarantia", "0.00000000"), ("puposicao", _n(C.pu_cota_global_adm(data), 8)), ("tributos", "0.00"),
            ("nivelrsc", ""),
        ])

    _no(fundo, "caixa", [("isininstituicao", ""), ("tpconta", "1"), ("saldo", _n(c.caixa)), ("nivelrsc", "")])
    for cod, valor in c.provisoes:
        _no(fundo, "provisao", [("codprov", cod), ("credeb", "D"), ("dt", f"{data:%Y%m%d}"), ("valor", _n(valor))])

    ET.indent(raiz, space="  ")
    return b'<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(raiz, encoding="utf-8") + b"\n"


# --------------------------------------------------------------------------------------------
#  Broker via API (respostas gravadas)
# --------------------------------------------------------------------------------------------
def json_broker(chave: str, data: dt.date) -> str:
    f, c = C.FUNDOS[chave], C.carteira(chave, data)
    custodia, aluguel = [], []
    for a in c.acoes:
        if not a.brk:
            continue
        q = a.qtd[2]
        if q >= 0:
            custodia.append({"symbol": a.brk, "isin": a.isin, "qtd_d0": q})
        if q < 0 or a.doado:
            tomado = -q if q < 0 else 0
            aluguel.append({"symbol": a.brk, "isin": a.isin,
                            "tomado_abertura": tomado - a.tomado_novos, "tomado_novos": a.tomado_novos,
                            "doado_abertura": a.doado, "doado_novos": 0})
    dados = {"conta": f.conta, "data_referencia": data.isoformat(), "fonte": "SINTETICO",
             "custodia": custodia, "aluguel": aluguel}
    return json.dumps(dados, ensure_ascii=False, indent=2) + "\n"


# --------------------------------------------------------------------------------------------
#  Extrato estilo IBKR (CSV multi-seção)
# --------------------------------------------------------------------------------------------
def csv_ibkr(chave: str, data: dt.date) -> str:
    f, c = C.FUNDOS[chave], C.carteira(chave, data)
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(["Statement", "Header", "Field Name", "Field Value"])
    w.writerow(["Statement", "Data", "Title", "Activity Statement"])
    meses = ("January", "February", "March", "April", "May", "June", "July", "August", "September",
             "October", "November", "December")   # fixo: strftime("%B") depende do locale
    w.writerow(["Statement", "Data", "Period", f"{meses[data.month - 1]} {data.day:02d}, {data.year}"])
    w.writerow(["Account Information", "Header", "Field Name", "Field Value"])
    w.writerow(["Account Information", "Data", "Name", f"{f.nome} (SINTETICO)"])
    w.writerow(["Account Information", "Data", "Account", f.conta])
    w.writerow(["Account Information", "Data", "Base Currency", "USD"])

    pos = [a for a in c.acoes if a.brk]
    valor_usd = sum(a.qtd[2] * a.preco[0] for a in pos)
    caixa = c.caixa - sum(v for _, v in c.provisoes)
    w.writerow(["Net Asset Value", "Header", "Asset Class", "Prior Total", "Current Long", "Current Short",
                "Current Total", "Change"])
    w.writerow(["Net Asset Value", "Data", "Cash ", "", _n(caixa), "0", _n(caixa), ""])
    w.writerow(["Net Asset Value", "Data", "Stock", "", _n(valor_usd), "0", _n(valor_usd), ""])
    w.writerow(["Net Asset Value", "Data", "Total", "", _n(valor_usd + caixa), "0", _n(C.nav_broker(chave, data)), ""])

    w.writerow(["Open Positions", "Header", "DataDiscriminator", "Asset Category", "Currency", "Symbol", "Quantity",
                "Mult", "Cost Price", "Cost Basis", "Close Price", "Value", "Unrealized P/L", "Code"])
    for a in pos:
        px_local = a.preco[0] / C.FX_USD[a.moeda]
        q = a.qtd[2]
        w.writerow(["Open Positions", "Data", "Summary", "Stocks", a.moeda, a.brk, _n(q, 0), "1",
                    _n(px_local, 4), _n(q * px_local), _n(px_local, 4), _n(q * px_local), "0", ""])
    w.writerow(["Open Positions", "Total", "", "Stocks", "USD", "", "", "", "", "", "", _n(valor_usd), "0", ""])

    w.writerow(["Net Stock Position Summary", "Header", "Asset Category", "Currency", "Symbol", "Description",
                "Shares at IB", "Shares Borrowed", "Shares Lent", "Net Shares"])
    for a in pos:
        q = a.qtd[2]
        w.writerow(["Net Stock Position Summary", "Data", "Stocks", a.moeda, a.brk, a.nome,
                    _n(max(q, 0), 0), _n(max(-q, 0), 0), _n(a.doado, 0), _n(q, 0)])

    w.writerow(["Financial Instrument Information", "Header", "Asset Category", "Symbol", "Description", "Conid",
                "Security ID", "Listing Exch", "Multiplier", "Type", "Code"])
    for i, a in enumerate(pos, start=1):
        simbolo = a.brk if a.simbolo_fii is None else a.simbolo_fii
        if not simbolo:
            continue
        w.writerow(["Financial Instrument Information", "Data", "Stocks", simbolo, a.nome, str(900_000 + i),
                    a.isin, "SMART", "1", "COMMON", ""])
    return buf.getvalue()


# --------------------------------------------------------------------------------------------
def gerar_arquivos(destino: Path) -> list[Path]:
    destino = Path(destino)
    gerados = []

    def gravar(caminho: Path, conteudo) -> None:
        caminho.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(conteudo, bytes):
            caminho.write_bytes(conteudo)
        else:
            caminho.write_text(conteudo, encoding="utf-8", newline="\n")
        gerados.append(caminho)

    for data in C.DATAS:
        for chave, f in C.FUNDOS.items():
            gravar(destino / "adm" / f"{data:%Y}" / f"{data:%m}" / f"{data:%Y%m%d} - {f.arquivo_xml}.xml",
                   xml_adm(chave, data))
        for chave in ("ALFA", "BETA"):
            gravar(destino / "broker_api" / f"{C.FUNDOS[chave].conta}_{data:%Y%m%d}.json", json_broker(chave, data))
        gravar(destino / "ibkr" / f"{data:%Y}" / f"{C.FUNDOS['GLOBAL'].conta}_{data:%Y%m%d}.csv",
               csv_ibkr("GLOBAL", data))
    return gerados


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--destino", default=str(RAIZ / "exemplos"))
    args = p.parse_args(argv)
    arquivos = gerar_arquivos(Path(args.destino))
    print(f"{len(arquivos)} arquivos gerados em {args.destino}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""
Cria o banco SQLite do "sistema interno" a partir de `cenario.py` (dados SINTÉTICOS).

Uso:  python scripts/seed_banco.py [--destino data/sistema_interno.db]

O arquivo é recriado do zero a cada execução (é sintético e não é versionado).
"""
from __future__ import annotations

import argparse
import os
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(os.path.abspath(__file__)).parent))

import cenario as C  # noqa: E402

RAIZ = Path(os.path.abspath(__file__)).parents[1]

ESQUEMA = """
CREATE TABLE posicao (
    ref_date TEXT NOT NULL, entity TEXT NOT NULL, product TEXT NOT NULL, asset_group TEXT NOT NULL,
    risk_country TEXT, risk_factor TEXT, ccy TEXT, td_price REAL, total_qty REAL,
    mv_brl REAL, mv_usd REAL, total_pl REAL
);
CREATE INDEX ix_posicao ON posicao (ref_date, entity);
CREATE TABLE produto (name TEXT PRIMARY KEY, isin TEXT);
CREATE TABLE hist_nav (entity TEXT, ref_date TEXT, cota REAL, nav REAL, num_cotas REAL,
                       PRIMARY KEY (entity, ref_date));
CREATE TABLE precos (product TEXT, ref_date TEXT, price REAL, PRIMARY KEY (product, ref_date));
CREATE TABLE feriados (data TEXT PRIMARY KEY, descricao TEXT);
"""


def criar_banco(destino: Path) -> Path:
    destino = Path(destino)
    destino.parent.mkdir(parents=True, exist_ok=True)
    if destino.exists():
        destino.unlink()
    with closing(sqlite3.connect(destino)) as cn, cn:
        cn.executescript(ESQUEMA)
        produtos: dict[str, str] = {}
        for data in C.DATAS:
            d, fx = data.isoformat(), C.USDBRL[data]
            for chave, f in C.FUNDOS.items():
                c = C.carteira(chave, data)
                for a in c.acoes:
                    if not a.sis:
                        continue
                    v = C.valor_sistema(a, f, data)
                    mv_brl, mv_usd = (v, v / fx) if f.moeda == "BRL" else (v * fx, v)
                    cn.execute("INSERT INTO posicao VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                               (d, f.entidade, a.sis, a.grupo, a.pais, None, a.moeda, a.preco[1], a.qtd[1],
                                round(mv_brl, 2), round(mv_usd, 2), 0.0))
                    produtos[a.sis] = a.isin
                for fu in c.futuros:
                    cn.execute("INSERT INTO posicao VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                               (d, f.entidade, fu.produto_sis, "Futures", None, None, f.moeda, 0.0, fu.qtd[1],
                                0.0, 0.0, fu.pl))
                    if fu.isin_sis:
                        produtos[fu.produto_sis] = fu.isin_sis
                for t in c.titulos:
                    v = t.principal + t.delta_sis
                    cn.execute("INSERT INTO posicao VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                               (d, f.entidade, f"{t.fator} {t.vencimento:%m/%d/%y} Govt", "Bond", "Brazil",
                                t.fator, "BRL", t.pu, t.qtd, round(v, 2), round(v / fx, 2), 0.0))
                nav = C.pl_sistema(chave, data)
                cn.execute("INSERT INTO hist_nav VALUES (?,?,?,?,?)",
                           (f.entidade, d, C.cota(nav, chave), nav, f.qtd_cotas))
            cn.execute("INSERT INTO precos VALUES (?,?,?)", ("USDBRL", d, fx))
        cn.executemany("INSERT INTO produto VALUES (?,?)", sorted(produtos.items()))
        cn.executemany("INSERT INTO feriados VALUES (?,?)", C.FERIADOS_2026)
    return destino


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--destino", default=str(RAIZ / "data" / "sistema_interno.db"))
    args = p.parse_args(argv)
    caminho = criar_banco(Path(args.destino))
    print(f"banco sintético criado: {caminho}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

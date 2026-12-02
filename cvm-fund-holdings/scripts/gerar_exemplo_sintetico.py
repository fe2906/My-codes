"""Gera o exemplo SINTÉTICO usado na demonstração offline e nos testes.

Saídas (em `exemplos/`, ou na pasta passada em --destino):
  - precos_sinteticos.csv            preços diários (formato largo) de ações fictícias;
  - cvm/registro_fundo_classe.zip    cadastro no layout CVM 175;
  - cvm/cda_fi_AAAAMM.zip            carteiras mensais (blocos 2, 4, 7, CONFID e PL);
  - cvm/inf_diario_fi_AAAAMM.zip     cotas diárias.

Tudo é fictício: tickers terminam em "XX" (AXXA3...), os CNPJs têm dígito verificador propositalmente
inválido (não existem na Receita) e nomes/gestoras são genéricos. O mundo simulado exercita os casos que o
pipeline precisa tratar: FIC com dois fundos investidos de tamanhos diferentes, fundo misto (ações + cotas),
classe com duas subclasses no informe diário, posições sob sigilo (CONFID), unit, BDR, ação no exterior,
ativo sem preço, linhas que devem ser descartadas (debênture, opção, aluguel tomado) e um mês de CDA parcial.

Uso:  python scripts/gerar_exemplo_sintetico.py [--destino exemplos] [--seed 7]
"""
from __future__ import annotations

import argparse
import io
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd

RAIZ = Path(__file__).resolve().parents[1]

INICIO, FIM = "2024-06-03", "2025-06-30"
MESES_CDA = pd.period_range("2024-07", "2025-03", freq="M")   # todos os fundos
MES_PARCIAL = pd.Period("2025-04", freq="M")                   # só alguns fundos entregaram
ACOES = ["AXXA3", "BXXB4", "CXXC3", "DXXD3", "EXXE4", "FXXF3", "GXXG3", "HXXH4", "IXXI3", "JXXJ3",
         "KXXK11", "LXXL34"]
EXTERIOR = "ZZZZ US"
SEM_PRECO = "MXXM3"                                            # está numa carteira, mas não no arquivo de preços
CDI_DIA = 0.0004

FUNDOS = {
    "M1": dict(nome="FIA SINTETICO ALFA", gestor="GESTORA EXEMPLO A", acoes=[0, 1, 2, 3, 4, 5, 6, 7], pl0=800e6),
    "M2": dict(nome="FIA SINTETICO BETA", gestor="GESTORA EXEMPLO B", acoes=[4, 5, 6, 7, 8, 9, 11], exterior=True,
               pl0=500e6),
    "F3": dict(nome="FIC FIA SINTETICO GAMA", gestor="GESTORA EXEMPLO A", cotas={"M1": 0.55, "M2": 0.40, "RF": 0.03},
               pl0=300e6),
    "F4": dict(nome="FIA SINTETICO DELTA", gestor="GESTORA EXEMPLO C", acoes=[1, 2, 3, 5, 8, 10, 11], subclasses=True,
               pl0=400e6),
    "F5": dict(nome="FIA SINTETICO EPSILON", gestor="GESTORA EXEMPLO C", acoes=[0, 3, 6, 9, 10], cotas={"M1": 0.35},
               pl0=250e6),
    "F6": dict(nome="FIA SINTETICO ZETA", gestor="GESTORA EXEMPLO D", acoes=[2, 4, 5, 7, 9, 10], sem_preco=True,
               confid=True, pl0=200e6),
    "RF": dict(nome="FI RENDA FIXA SINTETICO", gestor="GESTORA EXEMPLO B", classificacao="Renda Fixa", pl0=900e6),
    "X7": dict(nome="FIA SINTETICO ENCERRADO", gestor="GESTORA EXEMPLO D", situacao="Cancelada", pl0=1500e6),
}


# ------------------------------------------------------------------------------------------------------------
def cnpj_ficticio(n: int) -> str:
    """CNPJ formatado com o 2º dígito verificador deliberadamente errado (não pode existir na Receita)."""
    base = [9, 9] + [int(c) for c in f"{n:06d}"] + [0, 0, 0, 1]
    def dv(digs, pesos):
        r = sum(d * p for d, p in zip(digs, pesos)) % 11
        return 0 if r < 2 else 11 - r
    d1 = dv(base, [5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2])
    d2 = dv(base + [d1], [6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2])
    s = "".join(map(str, base + [d1, (d2 + 1) % 10]))
    return f"{s[:2]}.{s[2:5]}.{s[5:8]}/{s[8:12]}-{s[12:]}"


def simular_precos(datas: pd.DatetimeIndex, rng) -> pd.DataFrame:
    tickers = ACOES + [EXTERIOR, SEM_PRECO]
    n, t = len(tickers), len(datas)
    mercado = rng.normal(0.0003, 0.011, t)
    setores = rng.normal(0.0, 0.006, (t, 3))
    setor_de = rng.integers(0, 3, n)
    beta = rng.uniform(0.7, 1.3, n)
    idio = rng.uniform(0.008, 0.018, n)
    r = mercado[:, None] * beta + setores[:, setor_de] + rng.normal(0, 1, (t, n)) * idio
    p0 = rng.uniform(8, 80, n)
    precos = p0 * np.exp(np.cumsum(np.log1p(r), axis=0))
    return pd.DataFrame(precos, index=datas, columns=tickers)


def ultimos_dias_uteis(datas: pd.DatetimeIndex) -> dict[pd.Period, pd.Timestamp]:
    s = pd.Series(datas, index=datas.to_period("M"))
    return s.groupby(level=0).max().to_dict()


def simular_carteira_direta(px: pd.DataFrame, tickers: list[str], valor0: float, rng) -> pd.DataFrame:
    """Quantidades diárias de uma carteira de ações com 1 troca por mês (vende parte de uma, compra outra)."""
    w = rng.dirichlet(np.full(len(tickers), 2.0))
    qt = w * valor0 / px[tickers].iloc[0].to_numpy()
    qts = np.empty((len(px), len(tickers)))
    meses = px.index.to_period("M")
    dia_troca = {m: rng.choice(np.flatnonzero(meses == m)[1:]) for m in meses.unique() if (meses == m).sum() > 2}
    for i in range(len(px)):
        m = meses[i]
        if dia_troca.get(m) == i:
            p = px[tickers].iloc[i].to_numpy()
            valores = qt * p
            compra, venda = rng.choice(len(tickers), 2, replace=False)
            montante = min(rng.uniform(0.03, 0.08) * valores.sum(), 0.9 * valores[venda])
            qt[venda] -= montante / p[venda]
            qt[compra] += montante / p[compra]
        qts[i] = qt
    return pd.DataFrame(qts, index=px.index, columns=tickers)


def simular(seed: int = 7):
    rng = np.random.default_rng(seed)
    datas = pd.bdate_range(INICIO, FIM)
    px = simular_precos(datas, rng)
    fundos = {}
    taxa_dia = 0.015 / 252

    # renda fixa: cota cresce no CDI
    rf_cota = 10.0 * (1 + CDI_DIA) ** np.arange(len(datas))
    fundos["RF"] = dict(cota=pd.Series(rf_cota, index=datas), pl=pd.Series(rf_cota / rf_cota[0] * 900e6, index=datas))

    def fundo_direto(chave):
        f = FUNDOS[chave]
        tickers = [ACOES[i] for i in f["acoes"]] + ([EXTERIOR] if f.get("exterior") else []) \
            + ([SEM_PRECO] if f.get("sem_preco") else [])
        frac_cotas = sum((f.get("cotas") or {}).values())
        caixa0, outros0 = 0.03 * f["pl0"], 0.06 * f["pl0"]
        qts = simular_carteira_direta(px, tickers, f["pl0"] * (1 - frac_cotas) - caixa0 - outros0, rng)
        acoes_vl = (qts * px[tickers]).sum(axis=1)
        unidades = {}
        vl_cotas = pd.Series(0.0, index=datas)
        for sub, frac in (f.get("cotas") or {}).items():
            unidades[sub] = frac * f["pl0"] / fundos[sub]["cota"].iloc[0]
            vl_cotas += unidades[sub] * fundos[sub]["cota"]
        caixa = caixa0 * (1 + CDI_DIA - taxa_dia) ** np.arange(len(datas))
        # "outros ativos" (derivativos, ativos sem cotação...): não aparecem na carteira de ações e deixam a
        # cota com ruído em relação à cesta de ações, como na vida real (R² típico entre 0,7 e 0,95)
        outros = outros0 * np.exp(np.cumsum(rng.normal(0.0, rng.uniform(0.03, 0.07), len(datas))))
        pl = acoes_vl + vl_cotas + caixa + outros
        cota0 = rng.uniform(1, 50)
        return dict(qts=qts, tickers=tickers, unidades=unidades, pl=pl, cota=pl / pl.iloc[0] * cota0)

    for chave in ("M1", "M2"):
        fundos[chave] = fundo_direto(chave)
    for chave in ("F4", "F5", "F6"):
        fundos[chave] = fundo_direto(chave)

    # FIC: só cotas (+ caixa)
    f = FUNDOS["F3"]
    unidades = {s: fr * f["pl0"] / fundos[s]["cota"].iloc[0] for s, fr in f["cotas"].items()}
    pl = sum(u * fundos[s]["cota"] for s, u in unidades.items()) + 0.02 * f["pl0"]
    fundos["F3"] = dict(qts=None, tickers=[], unidades=unidades, pl=pl, cota=pl / pl.iloc[0] * 25.0)
    return px, fundos


# ------------------------------------------------------------------------------------------------------------
def _csv_bytes(df: pd.DataFrame) -> bytes:
    """CSV como a CVM publica: separador ';' e codificação latin1."""
    return df.to_csv(sep=";", index=False).encode("latin1")


def _zip(destino: Path, arquivos: dict[str, pd.DataFrame]) -> None:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for nome, df in arquivos.items():
            info = zipfile.ZipInfo(nome, date_time=(2025, 1, 1, 0, 0, 0))   # bytes idênticos a cada geração
            info.compress_type = zipfile.ZIP_DEFLATED
            zf.writestr(info, _csv_bytes(df))
    destino.write_bytes(buf.getvalue())


def montar_arquivos(px: pd.DataFrame, fundos: dict, seed: int = 7) -> dict[str, dict[str, pd.DataFrame]]:
    rng = np.random.default_rng(seed + 1)
    cnpj = {k: cnpj_ficticio(i + 1) for i, k in enumerate(FUNDOS)}
    fim_mes = ultimos_dias_uteis(px.index)
    zips: dict[str, dict[str, pd.DataFrame]] = {}

    # ---- cadastro CVM 175 ----
    classe, fundo = [], []
    for i, (k, f) in enumerate(FUNDOS.items()):
        pl_reg = float(fundos[k]["pl"].iloc[-60]) if k in fundos else f["pl0"]
        classe.append({"ID_Registro_Fundo": 9000 + i, "ID_Registro_Classe": 8000 + i, "CNPJ_Classe": cnpj[k],
                       "Denominacao_Social": f["nome"], "Situacao": f.get("situacao", "Em Funcionamento Normal"),
                       "Classificacao": f.get("classificacao", "Ações"),
                       "Classificacao_Anbima": "Renda Fixa" if k == "RF" else "Ações Livre",
                       "Patrimonio_Liquido": round(pl_reg, 2)})
        fundo.append({"ID_Registro_Fundo": 9000 + i, "CNPJ_Fundo": cnpj[k], "Denominacao_Social": f["nome"],
                      "Situacao": f.get("situacao", "Em Funcionamento Normal"),
                      "Administrador": "ADMINISTRADORA EXEMPLO S.A.", "Gestor": f["gestor"]})
    zips["registro_fundo_classe.zip"] = {"registro_classe.csv": pd.DataFrame(classe),
                                         "registro_fundo.csv": pd.DataFrame(fundo)}

    # ---- CDA mensal ----
    nomes_ativos = {t: f"EMPRESA {t[:4]} (FICTICIA)" for t in ACOES + [SEM_PRECO]}
    tipo_aplic = {"KXXK11": "Certificado ou recibo de depósito de valores mobiliários",
                  "LXXL34": "Brazilian Depository Receipt - BDR"}
    cab = {"TP_FUNDO_CLASSE": "CLASSES - FIF"}
    for mes in list(MESES_CDA) + [MES_PARCIAL]:
        dt = fim_mes[mes]
        entregaram = ["M1", "F6"] if mes == MES_PARCIAL else ["M1", "M2", "F3", "F4", "F5", "F6", "RF"]
        b4, b7, b2, pl, confid = [], [], [], [], []
        for k in entregaram:
            fd = fundos[k]
            base = {**cab, "CNPJ_FUNDO_CLASSE": cnpj[k], "DENOM_SOCIAL": FUNDOS[k]["nome"],
                    "DT_COMPTC": dt.strftime("%Y-%m-%d")}
            pl.append({**base, "VL_PATRIM_LIQ": round(float(fd["pl"][dt]), 2)})
            if fd.get("qts") is not None:
                valores = {t: fd["qts"].at[dt, t] * px.at[dt, t] for t in fd["tickers"]}
                oculto = None
                if FUNDOS[k].get("confid") and mes >= MESES_CDA[-2]:
                    oculto = max((t for t in valores if t != EXTERIOR), key=valores.get)
                    confid.append({**base, "TP_APLIC": "Ações", "VL_MERC_POS_FINAL": round(valores[oculto], 2),
                                   "DT_CONFID_APLIC": (dt + pd.Timedelta(days=90)).strftime("%Y-%m-%d")})
                for j, (t, vl) in enumerate(valores.items()):
                    qt = float(fd["qts"].at[dt, t])
                    if t == oculto:
                        continue
                    if t == EXTERIOR:
                        b7.append({**base, "TP_APLIC": "Investimento no Exterior", "TP_ATIVO": "Ação ordinária",
                                   "CD_ATIVO_BV_MERC": "ZZZZ UN", "CD_PAIS": "USA", "EMISSOR": "ZZZZ CORP (FICTICIA)",
                                   "QT_POS_FINAL": round(qt), "VL_MERC_POS_FINAL": round(vl, 2)})
                        continue
                    linha = {**base, "TP_APLIC": tipo_aplic.get(t, "Ações"), "CD_ATIVO": t,
                             "DS_ATIVO": nomes_ativos[t]}
                    if j == 0:   # parte da posição emprestada: duas linhas do mesmo ativo
                        b4.append({**linha, "QT_POS_FINAL": round(qt * 0.3), "VL_MERC_POS_FINAL": round(vl * 0.3, 2)})
                        b4.append({**linha, "TP_APLIC": "Ações e outros TVM cedidos em empréstimo",
                                   "QT_POS_FINAL": round(qt * 0.7), "VL_MERC_POS_FINAL": round(vl * 0.7, 2)})
                    else:
                        b4.append({**linha, "QT_POS_FINAL": round(qt), "VL_MERC_POS_FINAL": round(vl, 2)})
                # linhas que o pipeline deve DESCARTAR
                b4.append({**base, "TP_APLIC": "Debêntures", "CD_ATIVO": "DEBX11", "DS_ATIVO": "DEBENTURE FICTICIA",
                           "QT_POS_FINAL": 1000, "VL_MERC_POS_FINAL": round(0.004 * float(fd["pl"][dt]), 2)})
                b4.append({**base, "TP_APLIC": "Opções - Posições titulares", "CD_ATIVO": fd["tickers"][0][:4] + "F100",
                           "DS_ATIVO": "OPCAO FICTICIA", "QT_POS_FINAL": 5000, "VL_MERC_POS_FINAL": 15000.0})
                b4.append({**base, "TP_APLIC": "Obrigações por ações e outros TVM recebidos em empréstimo",
                           "CD_ATIVO": fd["tickers"][1], "DS_ATIVO": "ALUGUEL TOMADO", "QT_POS_FINAL": 100,
                           "VL_MERC_POS_FINAL": 5000.0})
                if FUNDOS[k].get("exterior"):
                    b7.append({**base, "TP_APLIC": "Investimento no Exterior", "TP_ATIVO": "Fundos Offshore",
                               "CD_ATIVO_BV_MERC": "1", "CD_PAIS": "USA", "EMISSOR": "OFFSHORE FICTICIO",
                               "QT_POS_FINAL": 10, "VL_MERC_POS_FINAL": 1e6})
            for sub, u in (fd.get("unidades") or {}).items():
                b2.append({**base, "TP_APLIC": "Cotas de Fundos", "CNPJ_FUNDO_CLASSE_COTA": cnpj[sub],
                           "NM_FUNDO_CLASSE_SUBCLASSE_COTA": FUNDOS[sub]["nome"], "QT_POS_FINAL": round(u, 4),
                           "VL_MERC_POS_FINAL": round(u * float(fundos[sub]["cota"][dt]), 2)})
        m = mes.strftime("%Y%m")
        conteudo = {
            f"cda_fi_BLC_2_{m}.csv": pd.DataFrame(b2), f"cda_fi_BLC_4_{m}.csv": pd.DataFrame(b4),
            f"cda_fi_BLC_7_{m}.csv": pd.DataFrame(b7), f"cda_fi_PL_{m}.csv": pd.DataFrame(pl),
        }
        if confid:
            conteudo[f"cda_fi_CONFID_{m}.csv"] = pd.DataFrame(confid)
        zips[f"cda_fi_{m}.zip"] = conteudo

    # ---- informe diário ----
    for mes in px.index.to_period("M").unique():
        dias = px.index[px.index.to_period("M") == mes]
        linhas = []
        for k in ("M1", "M2", "F3", "F4", "F5", "F6", "RF"):
            fd = fundos[k]
            for d in dias:
                base = {"TP_FUNDO_CLASSE": "CLASSES - FIF", "CNPJ_FUNDO_CLASSE": cnpj[k], "DT_COMPTC": d.strftime("%Y-%m-%d")}
                pl_d, cota_d = float(fd["pl"][d]), float(fd["cota"][d])
                if FUNDOS[k].get("subclasses"):
                    # duas subclasses: cotas em escalas diferentes e taxas diferentes (misturar = salto falso)
                    t = (d - px.index[0]).days / 365
                    for sid, part, escala, taxa in (("900001", 0.7, 1.0, 0.0), ("900002", 0.3, 87.0, 0.01)):
                        linhas.append({**base, "ID_SUBCLASSE": sid, "VL_TOTAL": round(pl_d * part, 2),
                                       "VL_QUOTA": round(cota_d * escala * np.exp(taxa * t), 8),
                                       "VL_PATRIM_LIQ": round(pl_d * part, 2), "CAPTC_DIA": 0, "RESG_DIA": 0,
                                       "NR_COTST": 1000})
                else:
                    linhas.append({**base, "ID_SUBCLASSE": "", "VL_TOTAL": round(pl_d, 2), "VL_QUOTA": round(cota_d, 8),
                                   "VL_PATRIM_LIQ": round(pl_d, 2), "CAPTC_DIA": 0, "RESG_DIA": 0, "NR_COTST": 1000})
        df = pd.DataFrame(linhas).sample(frac=1.0, random_state=int(rng.integers(1e9)))   # ordem embaralhada
        zips[f"inf_diario_fi_{mes.strftime('%Y%m')}.zip"] = {f"inf_diario_fi_{mes.strftime('%Y%m')}.csv": df}
    return zips


def gerar(destino: Path | str = RAIZ / "exemplos", seed: int = 7) -> dict:
    destino = Path(destino)
    pasta_cvm = destino / "cvm"
    pasta_cvm.mkdir(parents=True, exist_ok=True)
    px, fundos = simular(seed)
    precos = px.drop(columns=[SEM_PRECO]).round(4)
    precos.index.name = "data"
    precos.to_csv(destino / "precos_sinteticos.csv", date_format="%Y-%m-%d")
    zips = montar_arquivos(px, fundos, seed)
    for nome, conteudo in zips.items():
        _zip(pasta_cvm / nome, conteudo)
    return {"precos": destino / "precos_sinteticos.csv", "pasta_cvm": pasta_cvm, "n_zips": len(zips),
            "data_final": px.index[-1].date()}


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--destino", default=str(RAIZ / "exemplos"))
    ap.add_argument("--seed", type=int, default=7)
    a = ap.parse_args()
    r = gerar(a.destino, a.seed)
    print(f"exemplo sintético gerado em {a.destino}: preços + {r['n_zips']} zips no layout da CVM")

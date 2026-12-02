"""Leitura do arquivo público "TaxaSwap" da B3 (curvas referenciais, entre elas a DI x pré).

Fonte: serviço "Pesquisa por pregão" da B3 (HTTPS), que hoje distribui o mesmo arquivo que antes
ficava no FTP da BM&F (``ftp://ftp.bmf.com.br/TaxasSwap/``, que não responde mais). Detalhes:

- URL: ``https://www.b3.com.br/pesquisapregao/download?filelist=TSaammdd.ex_,``
- A resposta é um zip com ``TSaammdd.ex_``, que é um executável autoextraível do Windows contendo um
  zip com ``TaxaSwap.txt``. O zip interno é lido direto, **sem executar nada**.
- Se não há arquivo para a data (fim de semana, feriado, antes da publicação no fim do dia), a B3
  responde HTTP 200 com um zip vazio (22 bytes). Isso vira ``ArquivoIndisponivel``.
- Os dados são da B3 e ficam só no cache local (``data/``, fora do git). Nada é redistribuído.

Layout de cada linha (72 colunas, posições 1-based):
    1-6 id | 7-9 transação | 10-11 tipo de registro | 12-19 data (aaaammdd) | 20-21 código da curva
    22-26 código da taxa (ex.: PRE) | 27-41 descrição | 42-46 dias corridos | 47-51 dias úteis
    52 sinal (+/-) | 53-66 taxa teórica (% a.a. com 7 decimais implícitos) | 67 vértice (F fixo, M móvel)
    68-72 código do vértice
"""
from __future__ import annotations

import io
import urllib.request
import zipfile
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

URL_PESQUISA_PREGAO = "https://www.b3.com.br/pesquisapregao/download?filelist={arquivo},"

# (nome, início, fim) com índices 0-based, fim exclusivo
LAYOUT_TAXA_SWAP = (
    ("id", 0, 6), ("transacao", 6, 9), ("tipo_registro", 9, 11), ("data", 11, 19), ("cod_curva", 19, 21),
    ("cod_taxa", 21, 26), ("descricao", 26, 41), ("dc", 41, 46), ("du", 46, 51), ("sinal", 51, 52),
    ("taxa_bruta", 52, 66), ("fixo_movel", 66, 67), ("cod_vertice", 67, 72),
)


class ArquivoIndisponivel(RuntimeError):
    """A B3 não tem o arquivo para a data pedida (ou a rede falhou)."""


def nome_arquivo_taxa_swap(data) -> str:
    return f"TS{pd.Timestamp(data):%y%m%d}.ex_"


def _extrair_taxa_swap(conteudo: bytes) -> bytes:
    """Do zip baixado até o texto do TaxaSwap.txt (zip -> .ex_ autoextraível -> zip -> txt)."""
    try:
        externo = zipfile.ZipFile(io.BytesIO(conteudo))
        nomes = externo.namelist()
        if not nomes:
            raise ArquivoIndisponivel("a B3 devolveu um zip vazio (sem arquivo para a data)")
        interno = zipfile.ZipFile(io.BytesIO(externo.read(nomes[0])))  # zipfile tolera o executável na frente
        txt = [n for n in interno.namelist() if n.lower().endswith(".txt")]
        if not txt:
            raise ArquivoIndisponivel("arquivo .ex_ sem TaxaSwap.txt dentro")
        return interno.read(txt[0])
    except zipfile.BadZipFile as e:
        raise ArquivoIndisponivel(f"resposta da B3 não é um zip válido: {e}") from e


def baixar_taxa_swap(data, pasta_cache, timeout: float = 60.0) -> Path:
    """Baixa (ou reaproveita do cache) o TaxaSwap da data e devolve o caminho do .txt."""
    pasta = Path(pasta_cache)
    destino = pasta / f"TaxaSwap_{pd.Timestamp(data):%Y%m%d}.txt"
    if destino.exists() and destino.stat().st_size > 0:
        return destino
    url = URL_PESQUISA_PREGAO.format(arquivo=nome_arquivo_taxa_swap(data))
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:  # noqa: S310 (URL fixa da B3)
            conteudo = resp.read()
    except OSError as e:
        raise ArquivoIndisponivel(f"falha ao baixar {url}: {e}") from e
    texto = _extrair_taxa_swap(conteudo)
    pasta.mkdir(parents=True, exist_ok=True)
    destino.write_bytes(texto)
    return destino


def ler_taxa_swap(caminho_ou_linhas) -> pd.DataFrame:
    """Lê o TaxaSwap (caminho do arquivo ou lista de linhas) em DataFrame, com a taxa já com sinal.

    ``taxa`` sai em % a.a. (como no arquivo). O script R original ignorava o campo de sinal, o que
    transformava taxas negativas (comuns em cupom cambial) em positivas.
    """
    if isinstance(caminho_ou_linhas, (str, Path)):
        linhas = Path(caminho_ou_linhas).read_text(encoding="latin-1").splitlines()
    else:
        linhas = list(caminho_ou_linhas)
    linhas = [l for l in linhas if l.strip()]
    if any(len(l) < 72 for l in linhas):
        raise ValueError("linha com menos de 72 caracteres: não parece um TaxaSwap")
    df = pd.DataFrame({nome: [l[a:b].strip() for l in linhas] for nome, a, b in LAYOUT_TAXA_SWAP})
    df["data"] = pd.to_datetime(df["data"], format="%Y%m%d").dt.date
    for col in ("id", "dc", "du", "cod_vertice"):
        df[col] = df[col].astype(int)
    if not df["sinal"].isin(["+", "-"]).all():
        raise ValueError("campo de sinal inesperado no TaxaSwap")
    sinal = np.where(df["sinal"] == "-", -1.0, 1.0)
    df["taxa"] = sinal * df["taxa_bruta"].astype(np.int64) / 1e7
    return df.drop(columns=["taxa_bruta"])


def curva_pre_b3(df: pd.DataFrame, codigo: str = "PRE", vertices: str = "F") -> tuple[date, np.ndarray, np.ndarray]:
    """Vértices (DU, taxa decimal) de uma curva do TaxaSwap. ``vertices`` = "F" (fixos) ou "todos".

    A DI x pré do TaxaSwap é cotada em % a.a. exponencial base 252, a convenção da ``CurvaPre``.
    """
    sel = df[df["cod_taxa"] == codigo]
    if vertices == "F":
        sel = sel[sel["fixo_movel"] == "F"]
    elif vertices != "todos":
        raise ValueError("vertices deve ser 'F' ou 'todos'")
    if sel.empty:
        raise ValueError(f"curva {codigo} não encontrada no arquivo")
    sel = sel[sel["du"] > 0].sort_values("du").drop_duplicates("du")
    datas = sel["data"].unique()
    if len(datas) != 1:
        raise ValueError("arquivo com mais de uma data")
    return datas[0], sel["du"].to_numpy(dtype=float), sel["taxa"].to_numpy() / 100.0

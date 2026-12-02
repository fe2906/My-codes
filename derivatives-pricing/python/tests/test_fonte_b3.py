"""Parser do TaxaSwap da B3 com linhas SINTÉTICAS no layout oficial (nenhum dado real, nenhuma rede)."""
import io
import zipfile
from datetime import date

import numpy as np
import pytest

from derivbr.fonte_b3 import ArquivoIndisponivel, _extrair_taxa_swap, curva_pre_b3, ler_taxa_swap, nome_arquivo_taxa_swap


def linha(i, cod, desc, dc, du, taxa_pct, fm="F", data="20261130"):
    sinal = "-" if taxa_pct < 0 else "+"
    bruta = f"{round(abs(taxa_pct) * 1e7):014d}"
    s = f"{i:06d}00101{data}T1{cod:<5}{desc:<15}{dc:05d}{du:05d}{sinal}{bruta}{fm}{dc:05d}"
    assert len(s) == 72
    return s


LINHAS = [
    linha(1, "PRE", "DIxPRE", 1, 1, 12.5),
    linha(2, "PRE", "DIxPRE", 30, 21, 12.6),
    linha(3, "PRE", "DIxPRE", 33, 23, 12.61, fm="M"),
    linha(4, "PRE", "DIxPRE", 360, 252, 12.0),
    linha(5, "ACC", "DIxDOL Aj. Cupo", 1, 1, -2.7793),
]


def test_layout_e_sinal():
    df = ler_taxa_swap(LINHAS)
    assert list(df["cod_taxa"].unique()) == ["PRE", "ACC"]
    assert df.loc[0, "data"] == date(2026, 11, 30)
    assert df.loc[1, "dc"] == 30 and df.loc[1, "du"] == 21
    assert df.loc[4, "taxa"] == pytest.approx(-2.7793)   # o script original perdia o sinal aqui
    assert df.loc[2, "fixo_movel"] == "M"


def test_curva_pre_filtra_vertices_e_converte_para_decimal():
    data, du, tx = curva_pre_b3(ler_taxa_swap(LINHAS), "PRE", "F")
    assert data == date(2026, 11, 30)
    np.testing.assert_array_equal(du, [1, 21, 252])
    np.testing.assert_allclose(tx, [0.125, 0.126, 0.12])
    _, du_todos, _ = curva_pre_b3(ler_taxa_swap(LINHAS), "PRE", "todos")
    assert len(du_todos) == 4


def test_linha_curta_e_erro():
    with pytest.raises(ValueError):
        ler_taxa_swap(["000001001"])


def _zip(nome, conteudo: bytes) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(nome, conteudo)
    return buf.getvalue()


def test_extrai_zip_dentro_do_autoextraivel():
    texto = "\n".join(LINHAS).encode("latin-1")
    falso_exe = b"MZ" + b"\x00" * 500 + _zip("TaxaSwap.txt", texto)   # stub de executável + zip
    baixado = _zip("TS261130.ex_", falso_exe)
    assert _extrair_taxa_swap(baixado) == texto


def test_zip_vazio_da_b3_vira_arquivo_indisponivel():
    buf = io.BytesIO()
    zipfile.ZipFile(buf, "w").close()            # 22 bytes, como a B3 responde quando não há arquivo
    assert len(buf.getvalue()) == 22
    with pytest.raises(ArquivoIndisponivel):
        _extrair_taxa_swap(buf.getvalue())
    with pytest.raises(ArquivoIndisponivel):
        _extrair_taxa_swap(b"<html>erro</html>")


def test_nome_do_arquivo():
    assert nome_arquivo_taxa_swap(date(2026, 11, 30)) == "TS261130.ex_"

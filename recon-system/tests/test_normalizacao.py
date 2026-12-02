import pytest

from recon.normalizacao import digito_isin, isin_valido, norm_isin, norm_ticker, radical_futuro, to_float


@pytest.mark.parametrize("entrada,esperado", [
    ("ACME3 BZ", "ACME3"), ("ACME3 BZ Equity", "ACME3"), (" acme3 ", "ACME3"),
    ("NOVA US", "NOVA US"), ("NOVA  US Equity", "NOVA US"), (None, ""), ("", ""),
])
def test_norm_ticker(entrada, esperado):
    assert norm_ticker(entrada) == esperado


@pytest.mark.parametrize("entrada,esperado", [
    ("brpetracnpr6", "BRPETRACNPR6"), ("****", ""), ("KY0000000000", ""), ("", ""), (None, ""),
])
def test_norm_isin(entrada, esperado):
    assert norm_isin(entrada) == esperado


def test_isin_digito_verificador():
    # ISINs públicos conhecidos
    assert isin_valido("US0378331005")
    assert isin_valido("BRPETRACNPR6")
    assert not isin_valido("US0378331006")
    assert digito_isin("US037833100") == "5"


@pytest.mark.parametrize("codigo,radical", [
    ("BGIM26", "BGI"), ("ESZ6 Index", "ES"), ("DI1F28", "DI1"), ("DOL", "DOL"),
    ("UCZ6 Curncy", "UC"), ("ODF28 Comdty", "OD"), ("NQ", "NQ"), ("WIN", "WIN"), ("", ""),
])
def test_radical_futuro(codigo, radical):
    assert radical_futuro(codigo) == radical


@pytest.mark.parametrize("entrada,esperado", [
    ("1500", 1500.0), ("1.5", 1.5), ("-40000.00", -40000.0), (".00", 0.0),
    ("1,500", 1500.0),          # milhar US (no original virava 1,5)
    ("1,234.56", 1234.56),      # milhar US com decimal (no original virava 1,23456)
    ("1.234,56", 1234.56),      # padrão BR
    ("12,5", 12.5),             # vírgula decimal sem milhar
    ("(1,234.00)", -1234.0),    # negativo contábil
    ("", 0.0), (None, 0.0), (7, 7.0),
])
def test_to_float(entrada, esperado):
    assert to_float(entrada) == pytest.approx(esperado)


def test_to_float_texto_invalido_usa_padrao():
    assert to_float("abc", default=-1.0) == -1.0

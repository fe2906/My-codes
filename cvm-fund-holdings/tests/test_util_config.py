from datetime import date

import pytest
import yaml

from cvm_holdings.config import carregar_config
from cvm_holdings.util import eh_ticker_b3, meses_ate, normalizar_cnpj, normalizar_ticker_exterior

from conftest import RAIZ

PAISES = {"USA": "US", "GBR": "LN"}
BOLSAS = {"UN": "US", "UW": "US"}


def test_normalizar_cnpj():
    assert normalizar_cnpj("12.345.678/0001-90") == "12345678000190"
    assert normalizar_cnpj("345678000190") == "00345678000190"
    assert normalizar_cnpj(None) == ""
    assert normalizar_cnpj(float("nan")) == ""
    assert normalizar_cnpj("") == ""            # o original devolvia "00000000000000"
    assert normalizar_cnpj("00.000.000/0000-00") == ""


def test_tickers():
    assert eh_ticker_b3("PETR4") and eh_ticker_b3("TAEE11") and eh_ticker_b3("aapl34")
    assert not eh_ticker_b3("PETRF320") and not eh_ticker_b3("AAPL US") and not eh_ticker_b3(None)
    assert normalizar_ticker_exterior("HSY UN", "USA", PAISES, BOLSAS) == "HSY US"
    assert normalizar_ticker_exterior("QCOM", "USA", PAISES, BOLSAS) == "QCOM US"
    assert normalizar_ticker_exterior("XMJD LN", "GBR", PAISES, BOLSAS) == "XMJD LN"
    assert normalizar_ticker_exterior("QCOM", "BRA", PAISES, BOLSAS) == ""   # país sem mapeamento
    assert normalizar_ticker_exterior("1", "USA", PAISES, BOLSAS) == ""      # código lixo
    assert normalizar_ticker_exterior(None, "USA", PAISES, BOLSAS) == ""


def test_meses_ate_vira_o_ano():
    assert meses_ate(date(2025, 2, 10), 4) == ["202411", "202412", "202501", "202502"]


def test_configs_do_projeto_carregam():
    real = carregar_config(RAIZ / "config" / "config.yaml")
    ex = carregar_config(RAIZ / "config" / "exemplo.yaml")
    assert real.cvm.origem == "http" and real.precos.fonte == "yahoo"
    assert ex.cvm.origem == "local" and ex.hoje() == date(2025, 6, 30)
    assert real.base_dir == RAIZ.resolve() and ex.pasta_saida == RAIZ.resolve() / "saida" / "exemplo"


def test_config_rejeita_chave_desconhecida_e_valor_invalido(tmp_path):
    (tmp_path / "config").mkdir()
    arq = tmp_path / "config" / "c.yaml"
    arq.write_text(yaml.safe_dump({"estimador": {"lambda_rige": 1.0}}), encoding="utf-8")
    with pytest.raises(ValueError, match="desconhecidas"):
        carregar_config(arq)
    arq.write_text(yaml.safe_dump({"precos": {"fonte": "inexistente"}}), encoding="utf-8")
    with pytest.raises(ValueError, match="precos.fonte"):
        carregar_config(arq)
    arq.write_text(yaml.safe_dump({"cvm": {"origem": "local"}}), encoding="utf-8")
    with pytest.raises(ValueError, match="pasta_local"):
        carregar_config(arq)

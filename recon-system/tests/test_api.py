import pytest
from fastapi.testclient import TestClient

from recon.api import criar_app


@pytest.fixture(scope="module")
def cliente(config, conciliador):
    return TestClient(criar_app(config, conciliador))


def test_health_e_fundos(cliente):
    assert cliente.get("/api/health").json()["status"] == "ok"
    fundos = {f["key"]: f for f in cliente.get("/api/funds").json()}
    assert set(fundos) == {"ALFA", "BETA", "GLOBAL"}
    assert fundos["GLOBAL"]["ccy"] == "USD" and "IBKR" in fundos["GLOBAL"]["broker"]


def test_data_padrao_da_config(cliente):
    assert cliente.get("/api/default-date").json() == {"date": "2026-11-30"}


def test_conciliacao(cliente):
    r = cliente.get("/api/reconciliation", params={"fund": "ALFA", "date": "2026-11-30"})
    assert r.status_code == 200
    corpo = r.json()
    assert corpo["n_diff_total"] == 8 and corpo["overall"] == "bad"
    assert corpo["sources"]["adm"]["arquivo"].endswith("FUNDO ALFA MASTER.xml")
    sem_data = cliente.get("/api/reconciliation", params={"fund": "ALFA"}).json()
    assert sem_data["date"] == "2026-11-30"


def test_fonte_indisponivel_nao_derruba(cliente):
    r = cliente.get("/api/reconciliation", params={"fund": "ALFA", "date": "2026-11-26"}).json()
    assert r["sources"]["adm"]["ok"] is False and r["classes"] == [] and r["overall"] == "warn"


def test_erros_de_entrada(cliente):
    assert cliente.get("/api/reconciliation", params={"fund": "XYZ"}).status_code == 404
    assert cliente.get("/api/reconciliation", params={"fund": "ALFA", "date": "30/11/2026"}).status_code == 400


def test_front(cliente):
    r = cliente.get("/")
    assert r.status_code == 200 and "Recon System" in r.text
    assert cliente.get("/static/js/app.js").status_code == 200

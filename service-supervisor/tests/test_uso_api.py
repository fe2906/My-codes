"""Consumo de API: custo, leitura incremental e janelas."""
import datetime as dt
import json

from supervisor_servicos.painel import uso_api as U

PRECOS = {"m": {"entrada": 3.0, "saida": 15.0, "cache_lido": 0.3}}


def linha(dia: dt.date, modelo="m", servico="bot", entrada=1_000_000, saida=0, cache_lido=0, cache_escrita=0) -> str:
    return json.dumps({"quando": f"{dia.isoformat()}T10:00:00", "servico": servico, "modelo": modelo, "entrada": entrada,
                       "saida": saida, "cache_lido": cache_lido, "cache_escrita": cache_escrita}) + "\n"


def test_custo():
    assert U.custo_usd("m", {"entrada": 1_000_000, "saida": 100_000}, PRECOS) == 3.0 + 1.5
    assert U.custo_usd("outro", {"entrada": 1}, PRECOS) is None              # modelo fora da tabela
    assert U.custo_usd("m", {"entrada": 1, "cache_escrita": 10}, PRECOS) is None   # categoria sem preço
    assert U.custo_usd("m", {"entrada": "1e999"}, PRECOS) == 0.0             # lixo vira 0, não derruba


def test_leitura_incremental_e_janelas(tmp_path):
    hoje = dt.date.today()
    arq = tmp_path / "bot_x.jsonl"
    arq.write_text(linha(hoje) + linha(hoje - dt.timedelta(days=3), saida=1_000_000) + "{quebrada\n"
                   + linha(hoje - dt.timedelta(days=20), modelo="sem-preco") + linha(hoje)[:30], encoding="utf-8")
    c = U.Coletor(tmp_path, PRECOS)
    foto = c.coletar()
    assert foto["linhas_ruins"] == 1 and sum(r["chamadas"] for r in foto["dias"]) == 3   # a meia linha espera
    with open(arq, "a", encoding="utf-8") as f:
        f.write(linha(hoje)[30:])                                  # terminou de escrever
    foto = c.coletar()
    r = U.resumo(foto, hoje, {"modelos": {"m": "Modelo M"}}, {"bot": "Meu bot"})
    assert r["totais"]["hoje"]["chamadas"] == 2 and r["totais"]["hoje"]["custo_usd"] == 6.0
    assert r["totais"]["7d"]["custo_usd"] == 6.0 + 3.0 + 15.0
    assert r["totais"]["30d"]["sem_preco"] == 1
    m = next(x for x in r["linhas"] if x["modelo"] == "m")
    assert m["titulo"] == "Meu bot" and m["modelo_nome"] == "Modelo M" and m["7d"]["pct"] == 100.0
    arq.write_text(linha(hoje), encoding="utf-8")                 # reescrito (menor): relido do zero
    assert sum(r["chamadas"] for r in c.coletar()["dias"]) == 1
    arq.unlink()
    assert c.coletar()["dias"] == []                              # sumiu: sai da conta


def test_sem_pasta_e_sem_dado():
    assert U.resumo(None, dt.date.today()) == {"disponivel": False}
    assert U.Coletor("pasta-que-nao-existe").coletar()["dias"] == []

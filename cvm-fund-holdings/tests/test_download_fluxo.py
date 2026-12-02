import io
import os
import time
import zipfile

import pandas as pd

from cvm_holdings import estado as est
from cvm_holdings.download import OrigemHTTP, OrigemLocal, extrair
from cvm_holdings.pipeline import executar
from cvm_holdings.relatorio import renderizar
from cvm_holdings.universo import construir_universo


def _zip(caminho, nome, texto):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(nome, texto)
    caminho.write_bytes(buf.getvalue())


def test_origem_local_revalida_meses_recentes(tmp_path):
    espelho, destino, csv = tmp_path / "espelho", tmp_path / "zip" / "inf.zip", tmp_path / "csv"
    espelho.mkdir()
    _zip(espelho / "inf.zip", "inf_diario_fi_202501.csv", "versao;1\n")
    origem = OrigemLocal(espelho)
    caminho, mudou = origem.obter("DOC/inf.zip", destino, revalidar=False)
    assert mudou and extrair(caminho, csv, ("inf_diario_fi_",), mudou)
    # a CVM republicou o arquivo do mês corrente
    time.sleep(0.05)
    _zip(espelho / "inf.zip", "inf_diario_fi_202501.csv", "versao;2\n")
    os.utime(espelho / "inf.zip", (time.time() + 10, time.time() + 10))
    assert origem.obter("DOC/inf.zip", destino, revalidar=False) == (destino, False)   # mês antigo: não revalida
    caminho, mudou = origem.obter("DOC/inf.zip", destino, revalidar=True)
    assert mudou
    extrair(caminho, csv, ("inf_diario_fi_",), mudou)
    assert (csv / "inf_diario_fi_202501.csv").read_text() == "versao;2\n"   # o original nunca atualizava


def test_zip_corrompido_e_apagado(tmp_path):
    ruim = tmp_path / "x.zip"
    ruim.write_bytes(b"isto nao e um zip")
    assert extrair(ruim, tmp_path / "csv", ("x",), True) == [] and not ruim.exists()


class _Resp:
    def __init__(self, status, conteudo=b""):
        self.status_code, self.content = status, conteudo

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(self.status_code)


class _Sessao:
    def __init__(self, respostas):
        self.respostas, self.headers, self.pedidos = list(respostas), {}, []

    def get(self, url, headers=None, timeout=None):
        self.pedidos.append(headers or {})
        return self.respostas.pop(0)


def test_origem_http_condicional(tmp_path):
    destino = tmp_path / "a.zip"
    sessao = _Sessao([_Resp(404), _Resp(200, b"novo"), _Resp(304)])
    o = OrigemHTTP("https://exemplo.invalido/FI", 10, "teste", horas_revalidar=0, sessao=sessao)
    assert o.obter("a.zip", destino, revalidar=True) == (None, False)          # ainda não publicado
    assert o.obter("a.zip", destino, revalidar=True) == (destino, True) and destino.read_bytes() == b"novo"
    assert o.obter("a.zip", destino, revalidar=True) == (destino, False)       # 304: não mudou
    assert "If-Modified-Since" in sessao.pedidos[-1]


def test_estado_nao_compartilha_objetos_com_o_padrao(tmp_path):
    a = est.carregar(tmp_path / "nao_existe.json")
    est.marcar(a, "cadastro")
    assert est.carregar(tmp_path / "nao_existe.json")["marcos"] == {}          # o original vazava entre cargas


def test_universo_filtra_classificacao_situacao_e_respeita_cnpjs(cfg_exemplo):
    executar(cfg_exemplo, ["download"])
    u = construir_universo(cfg_exemplo)
    assert len(u) == 6 and not u["Nome"].str.contains("RENDA FIXA|ENCERRADO").any()
    assert u["PL"].is_monotonic_decreasing and u["GESTOR"].notna().all()
    cfg_exemplo.universo.top_n = 2
    assert len(construir_universo(cfg_exemplo)) == 2
    cfg_exemplo.universo.cnpjs = [u["CNPJ_norm"].iloc[-1]]
    assert construir_universo(cfg_exemplo)["CNPJ_norm"].tolist() == [u["CNPJ_norm"].iloc[-1]]


def test_fluxo_completo_no_exemplo_sintetico(cfg_exemplo):
    saida = executar(cfg_exemplo)
    proc, out = cfg_exemplo.pasta_processado, cfg_exemplo.pasta_saida
    for nome in ("universo", "carteiras", "cotas", "precos", "estimativas", "estimativas_resumo", "backtest"):
        assert (proc / f"{nome}.parquet").exists(), nome
    for nome in ("relatorio.html", "carteiras_estimadas.csv", "backtest.csv", "execucao.log"):
        assert (out / nome).exists() or nome == "execucao.log", nome
    assert saida["estimados"] == 6

    u = pd.read_parquet(proc / "universo.parquet").set_index("Nome")["CNPJ_norm"]
    cart = pd.read_parquet(proc / "carteiras.parquet")
    # FIC: look-through traz ações dos dois fundos investidos (inclusive a do exterior, normalizada)
    fic = cart[cart["CNPJ_norm"] == u["FIC FIA SINTETICO GAMA"]]
    assert {"AXXA3", "LXXL34", "ZZZZ US"} <= set(fic["CD_ATIVO"]) and fic["origem"].str.contains("via_1FIC").all()
    # linhas que não são ação não entram
    assert not cart["CD_ATIVO"].isin(["DEBX11"]).any() and not cart["CD_ATIVO"].str.contains("F100").any()
    # subclasses: uma série só, sem saltos de escala
    cotas = pd.read_parquet(proc / "cotas.parquet")
    delta = cotas[cotas["CNPJ_norm"] == u["FIA SINTETICO DELTA"]]
    assert delta["ID_SUBCLASSE"].nunique() == 1 and delta["VL_QUOTA"].pct_change().abs().max() < 0.2
    # pesos estimados somam 1 por fundo
    e = pd.read_parquet(proc / "estimativas.parquet")
    assert (e.groupby("CNPJ_norm")["w_estimado"].sum() - 1).abs().max() < 1e-9

    html = (out / "relatorio.html").read_text(encoding="utf-8")
    assert "FIA SINTETICO ALFA" in html and "/*__DADOS__*/" not in html

    # segunda execução: nada novo para baixar
    assert executar(cfg_exemplo, ["download"])["download"] == {"cda": [], "inf_diario": []}


def test_relatorio_escapa_texto_dos_dados():
    payload = {"titulo": "<b>x</b>", "fundos": {}, "ativos": {}, "lista_fundos": [], "lista_ativos": [],
               "gestores": [], "backtest": None, "nome_malicioso": "</script><script>alert(1)</script>"}
    html = renderizar(payload)
    # o nome não consegue fechar o bloco <script> (só sobram as tags de fechamento do próprio modelo)
    assert "</script><script>alert" not in html and "<\\/script><script>alert(1)<\\/script>" in html
    assert html.count("</script>") == renderizar({**payload, "nome_malicioso": ""}).count("</script>")
    assert "&lt;b&gt;x&lt;/b&gt;" in html

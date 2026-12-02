"""Download incremental dos dados abertos da CVM (https://dados.cvm.gov.br).

Arquivos usados:
  - CDA (composição e diversificação das aplicações): carteira mensal de cada fundo, um zip por mês;
  - Informe diário: cota e patrimônio diários de cada fundo, um zip por mês;
  - Cadastro CVM 175 (registro_fundo_classe.zip) e, opcionalmente, o cadastro antigo (cad_fi.csv).

A CVM republica os arquivos dos meses mais recentes (o mês corrente do informe diário cresce todo dia e a
CDA recebe entregas atrasadas e retificações). Por isso os últimos `cvm.meses_reprocessar` meses são
revalidados a cada execução; os mais antigos são baixados uma vez só.

A origem pode ser o site da CVM (`http`) ou uma pasta local com os mesmos arquivos (`local`), usada pela
demonstração offline com dados sintéticos.
"""
from __future__ import annotations

import logging
import time
import zipfile
from abc import ABC, abstractmethod
from email.utils import formatdate
from pathlib import Path

import requests

from . import estado as est
from .config import Config
from .util import gravar_atomico, meses_ate

log = logging.getLogger(__name__)

CAMINHO_CDA = "DOC/CDA/DADOS/cda_fi_{mes}.zip"
CAMINHO_INF = "DOC/INF_DIARIO/DADOS/inf_diario_fi_{mes}.zip"
CAMINHO_REGISTRO = "CAD/DADOS/registro_fundo_classe.zip"
CAMINHO_CAD_LEGADO = "CAD/DADOS/cad_fi.csv"

# Só os blocos da CDA que o pipeline usa (o zip traz 8 blocos; o BLC_8, por exemplo, é grande e inútil aqui)
PREFIXOS_CDA = ("cda_fi_BLC_2_", "cda_fi_BLC_4_", "cda_fi_BLC_7_", "cda_fi_CONFID_", "cda_fi_PL_")
PREFIXOS_INF = ("inf_diario_fi_",)
PREFIXOS_REGISTRO = ("registro_fundo", "registro_classe")


class OrigemCVM(ABC):
    """De onde vêm os arquivos. `obter` devolve (caminho local ou None se não publicado, arquivo mudou?)."""

    @abstractmethod
    def obter(self, relativo: str, destino: Path, revalidar: bool) -> tuple[Path | None, bool]:
        ...


class OrigemHTTP(OrigemCVM):
    def __init__(self, url_base: str, timeout_s: int, user_agent: str, horas_revalidar: float,
                 sessao: requests.Session | None = None):
        self.url_base = url_base.rstrip("/")
        self.timeout_s = timeout_s
        self.horas_revalidar = horas_revalidar
        self.sessao = sessao or requests.Session()
        self.sessao.headers["User-Agent"] = user_agent

    def obter(self, relativo, destino, revalidar):
        existe = destino.exists()
        if existe and not revalidar:
            return destino, False
        if existe and (time.time() - destino.stat().st_mtime) < self.horas_revalidar * 3600:
            return destino, False
        url = f"{self.url_base}/{relativo}"
        headers = {"If-Modified-Since": formatdate(destino.stat().st_mtime, usegmt=True)} if existe else {}
        log.info("GET %s", url)
        r = self.sessao.get(url, headers=headers, timeout=self.timeout_s)
        if r.status_code == 304:
            destino.touch()
            return destino, False
        if r.status_code == 404:
            log.info("ainda não publicado: %s", url)
            return (destino if existe else None), False
        r.raise_for_status()
        gravar_atomico(destino, r.content)
        return destino, True


class OrigemLocal(OrigemCVM):
    """Pasta com os arquivos da CVM (com a mesma árvore do site ou só os arquivos, sem subpastas)."""

    def __init__(self, pasta: Path):
        self.pasta = pasta

    def obter(self, relativo, destino, revalidar):
        fonte = self.pasta / relativo
        if not fonte.exists():
            fonte = self.pasta / Path(relativo).name
        if not fonte.exists():
            log.debug("não existe no espelho local: %s", relativo)
            return (destino if destino.exists() else None), False
        if destino.exists() and (not revalidar or fonte.stat().st_mtime <= destino.stat().st_mtime):
            return destino, False
        gravar_atomico(destino, fonte.read_bytes())
        return destino, True


def criar_origem(cfg: Config) -> OrigemCVM:
    if cfg.cvm.origem == "local":
        return OrigemLocal(cfg.caminho(cfg.cvm.pasta_local))
    return OrigemHTTP(cfg.cvm.url_base, cfg.cvm.timeout_s, cfg.cvm.user_agent, cfg.cvm.horas_revalidar)


def extrair(zip_path: Path, pasta_csv: Path, prefixos: tuple[str, ...], sobrescrever: bool) -> list[Path]:
    """Extrai do zip os CSVs cujo nome começa com um dos prefixos. Zip corrompido é apagado (rebaixa depois)."""
    saida = []
    try:
        with zipfile.ZipFile(zip_path) as zf:
            for nome in zf.namelist():
                base = Path(nome).name
                if not base.lower().endswith(".csv") or not base.startswith(prefixos):
                    continue
                alvo = pasta_csv / base
                if sobrescrever or not alvo.exists():
                    gravar_atomico(alvo, zf.read(nome))
                saida.append(alvo)
    except zipfile.BadZipFile:
        log.error("zip corrompido, apagado (será baixado de novo): %s", zip_path.name)
        zip_path.unlink(missing_ok=True)
        return []
    return saida


def _baixar_mensais(cfg: Config, origem: OrigemCVM, modelo: str, meses: list[str],
                    prefixos: tuple[str, ...]) -> list[str]:
    n_recentes = cfg.cvm.meses_reprocessar
    atualizados = []
    for i, mes in enumerate(meses):
        relativo = modelo.format(mes=mes)
        destino = cfg.pasta_zip / Path(relativo).name
        recente = i >= len(meses) - n_recentes
        caminho, mudou = origem.obter(relativo, destino, revalidar=recente)
        if caminho is None:
            continue
        if extrair(caminho, cfg.pasta_csv, prefixos, sobrescrever=mudou) and mudou:
            atualizados.append(mes)
    return atualizados


def baixar_cda(cfg: Config, origem: OrigemCVM) -> list[str]:
    meses = meses_ate(cfg.hoje(), cfg.cvm.meses_cda)
    novos = _baixar_mensais(cfg, origem, CAMINHO_CDA, meses, PREFIXOS_CDA)
    log.info("CDA: %d meses na janela, %d baixados/atualizados nesta execução", len(meses), len(novos))
    return novos


def baixar_inf_diario(cfg: Config, origem: OrigemCVM) -> list[str]:
    meses = meses_ate(cfg.hoje(), cfg.cvm.meses_inf_diario)
    novos = _baixar_mensais(cfg, origem, CAMINHO_INF, meses, PREFIXOS_INF)
    log.info("Informe diário: %d meses na janela, %d baixados/atualizados nesta execução", len(meses), len(novos))
    return novos


def baixar_cadastro(cfg: Config, origem: OrigemCVM, estado: dict, forcar: bool = False) -> bool:
    """Cadastro CVM 175 (+ legado). Só baixa de novo depois de `cvm.dias_cadastro` dias (ou com `forcar`)."""
    idade = est.idade_dias(estado, "cadastro")
    tem_registro = (cfg.pasta_csv / "registro_classe.csv").exists()
    if not forcar and tem_registro and idade is not None and idade < cfg.cvm.dias_cadastro:
        log.info("cadastro com %.1f dia(s): mantido", idade)
        return False
    caminho, mudou = origem.obter(CAMINHO_REGISTRO, cfg.pasta_zip / "registro_fundo_classe.zip", revalidar=True)
    if caminho is None:
        raise FileNotFoundError("registro_fundo_classe.zip indisponível na origem configurada")
    extrair(caminho, cfg.pasta_csv, PREFIXOS_REGISTRO, sobrescrever=mudou or not tem_registro)
    if cfg.cvm.cadastro_legado:
        origem.obter(CAMINHO_CAD_LEGADO, cfg.pasta_csv / "cad_fi.csv", revalidar=True)
    est.marcar(estado, "cadastro")
    log.info("cadastro atualizado")
    return True


def executar(cfg: Config, estado: dict, forcar_cadastro: bool = False) -> dict:
    cfg.criar_pastas()
    origem = criar_origem(cfg)
    baixar_cadastro(cfg, origem, estado, forcar=forcar_cadastro)
    return {"cda": baixar_cda(cfg, origem), "inf_diario": baixar_inf_diario(cfg, origem)}

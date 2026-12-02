"""Leitura e gravação de arquivos de estado (JSON) de forma segura."""
from __future__ import annotations

import datetime as dt
import json
import os
import time
from pathlib import Path


def agora_iso(t: float | None = None) -> str:
    return dt.datetime.fromtimestamp(time.time() if t is None else t).isoformat(timespec="seconds")


def iso(t: float | dt.datetime | None) -> str | None:
    if t is None:
        return None
    if isinstance(t, (int, float)):
        t = dt.datetime.fromtimestamp(t)
    return t.isoformat(timespec="seconds")


def ler_json_obj(arq: Path) -> dict | None:
    """JSON que precisa ser um objeto; qualquer outra coisa (inexistente, vazio, lista, lixo) vira None."""
    try:
        d = json.loads(Path(arq).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    return d if isinstance(d, dict) else None


def gravar_json_atomico(arq: Path, dados, tentativas: int = 8, espera: float = 0.1, indent: int | None = None) -> None:
    """Grava em arquivo temporário e troca de uma vez (os.replace).

    Quem lê ao mesmo tempo (painel, 'supervisor status') nunca vê o arquivo pela metade, e uma queda no meio da
    gravação não destrói o estado anterior. No Windows, o os.replace falha se outro processo estiver com o arquivo
    aberto naquele instante (antivírus, indexador, um leitor): tenta de novo algumas vezes."""
    arq = Path(arq)
    arq.parent.mkdir(parents=True, exist_ok=True)
    tmp = arq.with_name(f"{arq.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(dados, ensure_ascii=False, default=str, indent=indent), encoding="utf-8")
    for i in range(tentativas):
        try:
            os.replace(tmp, arq)
            return
        except PermissionError:
            if i == tentativas - 1:
                try:
                    tmp.unlink()
                except OSError:
                    pass
                raise
            time.sleep(espera)


def cauda(arq: Path, max_bytes: int = 200_000) -> list[str]:
    """Últimas linhas completas de um arquivo de texto (barato mesmo com o arquivo grande)."""
    try:
        with open(arq, "rb") as f:
            f.seek(0, 2)
            tam = f.tell()
            f.seek(max(0, tam - max_bytes))
            dados = f.read()
    except OSError:
        return []
    linhas = dados.decode("utf-8", errors="replace").splitlines()
    return linhas[1:] if tam > max_bytes else linhas          # a 1a linha pode ter vindo cortada


def anexar_linha(arq: Path, texto: str, max_bytes: int = 5 * 1024 * 1024) -> None:
    """Acrescenta uma linha; acima de max_bytes, o arquivo vira .1 (um nível de rotação basta para estado local)."""
    arq = Path(arq)
    arq.parent.mkdir(parents=True, exist_ok=True)
    try:
        if arq.stat().st_size > max_bytes:
            os.replace(arq, arq.with_name(arq.name + ".1"))
    except OSError:
        pass
    with open(arq, "a", encoding="utf-8") as f:
        f.write(texto.rstrip("\n") + "\n")

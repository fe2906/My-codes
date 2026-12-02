"""
Painel: leitura do que pode morar num drive de rede (o inventário e os arquivos de estado dos bots).

Roda num processo SEPARADO, chamado pelo painel com prazo: se o drive cair ou travar, quem trava é este
processo (o painel mata e mostra "arquivos sem resposta"), nunca o servidor do painel. Só lê arquivos.
Não importa o pacote de propósito: é um script pequeno e autossuficiente.

Saída: UMA LINHA JSON POR SEÇÃO, na hora em que cada uma termina ({"secao", "dados", "erro", "ms"}). Se o prazo
estourar no meio, as seções que já saíram são aproveitadas.

    python coletor_isolado.py --inventario X --config Y --runtime Z --raiz W
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path

RE_VAR = re.compile(r"%([^%]+)%")


def _ler_json(caminho) -> dict:
    d = json.loads(Path(caminho).read_text(encoding="utf-8-sig"))      # -sig: aceita BOM do Bloco de Notas
    if not isinstance(d, dict):
        raise ValueError(f"{Path(caminho).name}: esperava um objeto JSON")
    return d


def _caminho(texto: str, extras: dict, raiz: Path) -> Path:
    base = {k.upper(): v for k, v in {**os.environ, **extras}.items()}
    p = Path(RE_VAR.sub(lambda m: base.get(m.group(1).upper(), m.group(0)), str(texto)))
    return p if p.is_absolute() else raiz / p


def inventario(args) -> dict:
    inv = _ler_json(args.inventario)
    campos = ("nome", "descricao", "ativo", "pasta", "script", "modulo", "batimento", "reinicio_diario", "memoria_max")
    # só campos de apresentação: o bloco "env" (que pode referenciar segredos) nunca sai daqui
    return {"servicos": [{k: s.get(k) for k in campos} for s in inv.get("servicos", []) if isinstance(s, dict)],
            "resumo_diario": (inv.get("alertas") or {}).get("resumo_diario")}


def estados(args) -> dict:
    """'último envio' / 'última execução' lidos de um campo de um JSON de estado do próprio bot (painel.json)."""
    cfg = _ler_json(args.config) if Path(args.config).exists() else {}
    extras = {"SUPERVISOR_RUNTIME": args.runtime, "SUPERVISOR_RAIZ": args.raiz}
    out: dict[str, dict] = {}
    cache: dict[str, dict] = {}
    for nome, c in (cfg.get("servicos") or {}).items():
        if not isinstance(c, dict):
            continue
        item = {}
        for chave in ("ultimo_envio", "ultima_execucao"):
            fonte = c.get(chave)
            if not isinstance(fonte, dict):
                continue
            try:
                arq = str(_caminho(fonte["arquivo"], extras, Path(args.raiz)))
                if arq not in cache:
                    cache[arq] = _ler_json(arq)
                v = cache[arq].get(fonte["campo"])
                item[chave] = v.get("quando") if isinstance(v, dict) else v
            except Exception as e:  # noqa: BLE001 - um arquivo ruim não derruba os outros
                item[chave] = None
                item[chave + "_erro"] = f"{type(e).__name__}: {e}"[:200]
        if item:
            out[nome] = item
    return out


SECOES = {"inventario": inventario, "estados": estados}      # do mais importante para o mais caro


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    for a in ("--inventario", "--config", "--runtime", "--raiz"):
        ap.add_argument(a, required=True)
    args = ap.parse_args(argv)
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass
    for nome, funcao in SECOES.items():
        t0 = time.perf_counter()
        try:
            linha = {"secao": nome, "dados": funcao(args), "erro": None}
        except Exception as e:  # noqa: BLE001 - cada seção falha sozinha
            linha = {"secao": nome, "dados": None, "erro": f"{type(e).__name__}: {e}"[:300]}
        linha["ms"] = round((time.perf_counter() - t0) * 1000)
        print(json.dumps(linha, ensure_ascii=False, default=str), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())

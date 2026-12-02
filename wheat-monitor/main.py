"""
Monitor de Trigo — orquestrador (v2, nov/2026).

Uso:
    python main.py                  # atualiza dados, refaz o teste se tiver mais de 30 dias, gera o relatório
    python main.py --abrir          # idem e abre o HTML no fim
    python main.py --sem-atualizar  # usa os dados já baixados em dados_hist/
    python main.py --estudo         # força refazer o teste de fatores (estudo_fatores.py)
    python main.py --sem-imagens    # pula as imagens de satélite (NASA Worldview)
    python main.py --sem-noticias   # pula o Google News

Saídas: reports/relatorio_trigo_AAAAMMDD_HHMMSS.html (+ .json de auditoria) e uma linha no score_historico.csv.
Falha de uma fonte não derruba o relatório: vira aviso no topo e o fator dela sai como n/d.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import traceback
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(os.path.abspath(__file__)).parent   # sem resolve(): ele troca L: pelo caminho UNC
sys.path.insert(0, str(ROOT))

DIAS_ESTUDO = 30
ESTUDO_JSON = ROOT / "dados_hist" / "estudo_fatores.json"
PRECOS_CSV = ROOT / "dados_hist" / "precos_diarios.csv"


def _etapa(nome, fn):
    t0 = time.time()
    print(f"[main] {nome} ...", flush=True)
    r = fn()
    print(f"[main] {nome}: ok ({time.time() - t0:.0f} s)", flush=True)
    return r


def _estudo_velho() -> bool:
    if not ESTUDO_JSON.exists():
        return True
    try:
        g = json.loads(ESTUDO_JSON.read_text(encoding="utf-8"))["gerado_em"]
        return (datetime.now() - datetime.strptime(g, "%Y-%m-%d %H:%M")).days > DIAS_ESTUDO
    except Exception:
        return True


def _json_default(o):
    import numpy as np
    import pandas as pd
    if isinstance(o, pd.DataFrame):
        return o.to_dict(orient="records")
    if isinstance(o, pd.Series):
        return None
    if isinstance(o, (pd.Timestamp, datetime)):
        return o.isoformat()
    if isinstance(o, (np.floating, np.integer)):
        v = o.item()
        return None if isinstance(v, float) and not np.isfinite(v) else v
    return str(o)


def run(args) -> Path:
    avisos = []
    if not args.sem_atualizar:
        import refresh_historico as rh
        for nome, fn in rh.ETAPAS.items():
            try:
                _etapa(f"atualizando {nome}", fn)
            except Exception as e:
                print(f"[main] atualizando {nome}: FALHOU ({e})", flush=True)
                avisos.append(f"Atualização de '{nome}' falhou ({str(e)[:120]}): usados os dados anteriores.")
            if nome == "precos" and not PRECOS_CSV.exists():
                raise RuntimeError("Sem dados_hist/precos_diarios.csv: o Bloomberg precisa responder ao menos uma vez "
                                   "(Terminal logado? fim de semana e antes de ~08:40 ele fica deslogado).")
    if not PRECOS_CSV.exists():
        raise RuntimeError("Sem dados_hist/precos_diarios.csv: rode sem --sem-atualizar com o Bloomberg logado.")

    if args.estudo or _estudo_velho():
        try:
            import estudo_fatores
            _etapa("teste de fatores (estudo_fatores.py)", estudo_fatores.main)
        except Exception as e:
            print(f"[main] teste de fatores: FALHOU ({e})", flush=True)
            if not ESTUDO_JSON.exists():
                raise
            avisos.append(f"O teste de fatores falhou ({str(e)[:120]}): usado o resultado anterior.")

    import score_engine
    from modules import relatorio, satellite_imagery
    from modules.regioes import REGIOES
    import estudo_fatores as EF

    res = _etapa("score", lambda: score_engine.compute_all(com_noticias=not args.sem_noticias))
    res["avisos"] = avisos + res["avisos"]

    imagens = {}
    if not args.sem_imagens:
        def _imgs():
            por_nome = {r.nome: r for r in REGIOES}
            for nome in res["clima"]["imagens"]:
                r = por_nome[nome]
                obj = SimpleNamespace(name=r.nome, country=r.pais, lat=r.lat, lon=r.lon)
                try:
                    imagens[nome] = {"ndvi": satellite_imagery.before_after_ndvi(obj),
                                     "truecolor": satellite_imagery.antes_depois_cor_real(obj)}
                except Exception as e:
                    res["avisos"].append(f"Imagens de satélite de {nome} falharam ({str(e)[:80]}).")
        _etapa(f"imagens de satélite ({len(res['clima']['imagens'])} regiões)", _imgs)
        if satellite_imagery.circuito_aberto():
            res["avisos"].append("NASA Worldview falhou várias vezes seguidas: parte das imagens ficou de fora.")

    ok, msg = score_engine.append_history(res)
    print(f"[main] histórico: {msg}")
    if not ok:
        res["avisos"].append(f"Histórico: {msg}")

    p = EF.carregar_precos()
    html = _etapa("relatório HTML", lambda: relatorio.render(res, imagens, p, imagens_puladas=args.sem_imagens))
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_dir = ROOT / "reports"
    out_dir.mkdir(exist_ok=True)
    html_path = out_dir / f"relatorio_trigo_{stamp}.html"
    html_path.write_text(html, encoding="utf-8")

    leve = {
        "gerado_em": res["gerado_em"], "veredito": res["veredito"], "avisos": res["avisos"],
        "direcao": {k: v for k, v in res["direcao"].items() if k not in ("hist",)},
        "pressao": res["pressao"], "precos": res["precos"],
        "clima": dict(res["clima"]), "noticias": dict(res["noticias"]), "estoques": res["estoques"],
    }
    try:
        (out_dir / f"relatorio_trigo_{stamp}.json").write_text(
            json.dumps(leve, default=_json_default, ensure_ascii=False, indent=1), encoding="utf-8")
    except Exception as e:
        print(f"[main] JSON de auditoria não gravado: {e}")
    print(f"\nVEREDITO: {res['veredito'][1]} · direção {score_engine.br(res['direcao']['score'], 2, True)} · "
          f"pressão {score_engine.br(res['pressao']['score'], 2, True)}")
    for a in res["avisos"]:
        print(f"  AVISO: {a}")
    print(f"\nRelatório: {html_path}")
    return html_path


def main() -> int:
    ap = argparse.ArgumentParser(description="Monitor de Trigo")
    ap.add_argument("--abrir", action="store_true", help="abre o HTML no fim")
    ap.add_argument("--sem-atualizar", action="store_true", help="usa os dados já baixados")
    ap.add_argument("--estudo", action="store_true", help="força refazer o teste de fatores")
    ap.add_argument("--sem-imagens", action="store_true", help="pula imagens de satélite")
    ap.add_argument("--sem-noticias", action="store_true", help="pula o Google News")
    args = ap.parse_args()
    try:
        path = run(args)
    except Exception as e:
        traceback.print_exc()
        print(f"\nERRO: {e}")
        return 1
    if args.abrir:
        try:
            os.startfile(str(path))  # type: ignore[attr-defined]
        except Exception as e:
            print(f"[main] não consegui abrir o relatório: {e}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

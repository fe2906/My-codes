"""
Vigia: roda dentro do PM2 como 'supervisor-vigia' e, a cada minuto:
  1. lê o inventário (mudanças valem sem reiniciar; inventário quebrado não para a vigilância: segue com a última
     versão válida e abre um incidente);
  2. lê o estado dos processos no PM2 (se a leitura falhar, NÃO conclui que os serviços sumiram);
  3. confere o batimento de cada serviço: processo vivo mas mudo (travado) é religado, no máximo 1x a cada 10 min;
  4. entrega os alertas (os dele e os que os bots pediram) pelos canais configurados, sem repetir;
  5. manda o resumo diário e grava status.json (lido pelo 'supervisor status' e pelo painel).

    python -m supervisor_servicos vigia            # modo normal (o PM2 roda assim)
    python -m supervisor_servicos vigia --uma-vez  # um ciclo só (teste)
"""
from __future__ import annotations

import datetime as dt
import logging
import socket
import sys
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path

from . import caminhos, cliente, inventario
from .notificadores import ROTULO_NIVEL, Despachante, Mensagem
from .pm2 import ErroPM2, criar_pm2
from .regras import avaliar_servico, fmt_dur, hora_do_dia, reinicios_novos, uptime_seg
from .util import agora_iso, gravar_json_atomico, ler_json_obj

log = logging.getLogger("vigia")
ESPERA_ENTRE_RELIGAMENTOS_MIN = 10
RETENTATIVA_SEG = 300            # alerta que nenhum canal entregou: tenta de novo a cada 5 min
MAX_FILA_HORAS = 24              # pedido de alerta de um bot que não sai em 24 h vai para fila_alertas/falhas
DIAS_USO_GUARDADOS = 40


class Vigia:
    CHAVES_ESTADO = ("incidentes", "reinicios", "contagem_pm2", "religado_em", "fila_enviada")

    def __init__(self, pm2=None, despachante: Despachante | None = None, agora=time.time,
                 arq_inventario: Path | None = None):
        self.pm2 = pm2 or criar_pm2()
        self.agora = agora
        self.arq_inventario = Path(arq_inventario or caminhos.arquivo_inventario())
        self.estado = ler_json_obj(caminhos.arquivo_estado_vigia()) or {}
        for chave in self.CHAVES_ESTADO:
            if not isinstance(self.estado.get(chave), dict):
                self.estado[chave] = {}
        self._desp_fixo = despachante                    # injetado (testes): não é refeito a cada ciclo
        self.desp = despachante or Despachante([])
        # na demonstração nenhum e-mail ou webhook de verdade sai, mesmo com as variáveis de ambiente definidas
        self.so_tipos = {"log", "arquivo"} if caminhos.pasta_demo() else None
        self.inventario_bom: dict | None = None
        self.nao_online: set[str] = set()
        self._tentativa_fila: dict[str, float] = {}
        self._tentativa_resumo = 0.0

    # ---- ciclo -----------------------------------------------------------------------------------------
    def ciclo(self) -> dict:
        inv, erro_inv = self._ler_inventario()
        cfg = (inv or {}).get("alertas") or {}
        if self._desp_fixo is None:
            self.desp = Despachante.do_inventario(inv or {}, so_tipos=self.so_tipos)
        if erro_inv:
            sufixo = "Sigo com a última versão válida." if inv else "Não há versão anterior: nada é vigiado até corrigir."
            self.abrir("_inventario", "invalido", "grave", f"Inventário inválido ({erro_inv}). {sufixo}", cfg)
        else:
            self.fechar("_inventario:invalido", cfg)

        servicos = [s for s in inventario.servicos_ativos(inv) if s.get("nome")] if inv else []
        try:
            procs = self.pm2.processos()
        except ErroPM2 as e:
            procs = None
            self.abrir("_pm2", "leitura", "critico",
                       f"Não consegui ler o estado do PM2 ({str(e)[:160]}). Nada foi religado neste ciclo.", cfg)
        if procs is not None:
            self.fechar("_pm2:leitura", cfg)
            self.nao_online = {s["nome"] for s in servicos if (procs.get(s["nome"]) or {}).get("status") != "online"}
            linhas = [self.checar(s, procs.get(s["nome"]), cfg) for s in servicos]
        else:
            linhas = [self._linha(s, pm2="sem leitura") for s in servicos]
        if inv:
            self._fechar_orfaos({s["nome"] for s in servicos}, cfg)
        self.entregar_fila(cfg)
        self._reenviar_pendentes()
        self.resumo_diario(cfg, linhas)
        self._manutencao()

        status = {
            "atualizado": agora_iso(self.agora()), "maquina": socket.gethostname(),
            "inventario": str(self.arq_inventario), "inventario_ok": erro_inv is None, "pm2_ok": procs is not None,
            "servicos": linhas,
            "incidentes": sorted(self.estado["incidentes"].values(), key=lambda i: i.get("desde", 0)),
            "canais": self.desp.descrever(), "avisos_alertas": self.desp.avisos,
        }
        gravar_json_atomico(caminhos.arquivo_status(), status, indent=1)
        gravar_json_atomico(caminhos.arquivo_estado_vigia(), self.estado, indent=1)
        cliente.batimento("ok", servico=caminhos.NOME_VIGIA, minimo_seg=0)
        return status

    def _ler_inventario(self) -> tuple[dict | None, str | None]:
        try:
            inv = inventario.carregar(self.arq_inventario)
        except inventario.InventarioInvalido as e:
            return self.inventario_bom, str(e)[:240]
        self.inventario_bom = inv
        return inv, None

    @staticmethod
    def _linha(s: dict, pm2: str = "ausente") -> dict:
        return {"servico": s["nome"], "descricao": s.get("descricao", ""), "pm2": pm2, "uptime": None,
                "reinicios_24h": None, "memoria_mb": None, "batimento_min": None, "estado": None}

    def checar(self, s: dict, p: dict | None, cfg: dict) -> dict:
        nome = s["nome"]
        agora = self.agora()
        linha = self._linha(s)
        reinicios_hora = 0
        if p is not None:
            up = uptime_seg(p, agora)
            linha.update(pm2=p.get("status"), memoria_mb=p.get("memoria_mb"), uptime=None if up is None else fmt_dur(up))
            # o PM2 conta todos os reinícios (queda, reinício preventivo, religamento do vigia)
            novos = reinicios_novos(self.estado["contagem_pm2"].get(nome), p.get("reinicios") or 0)
            if novos:
                self.estado["reinicios"].setdefault(nome, []).extend([agora] * novos)
            self.estado["contagem_pm2"][nome] = p.get("reinicios") or 0
            historico = [t for t in self.estado["reinicios"].get(nome, []) if agora - t < 86400]
            self.estado["reinicios"][nome] = historico
            linha["reinicios_24h"] = len(historico)
            reinicios_hora = sum(1 for t in historico if agora - t < 3600)
        idade, estado_bat = self.idade_batimento(nome, s.get("batimento") or {}, agora)
        linha.update(batimento_min=None if idade is None else round(idade / 60, 1), estado=estado_bat)

        d = avaliar_servico(s, p, idade, estado_bat, agora, reinicios_hora,
                            int(cfg.get("reinicios_para_alertar_por_hora", 4)))
        for a in d.abrir:
            self.abrir(nome, a.tipo, a.nivel, a.texto, cfg)
        for tipo in d.fechar:
            self.fechar(f"{nome}:{tipo}", cfg)
        for tipo in d.encerrar:
            self.fechar(f"{nome}:{tipo}", cfg, motivo="parado de propósito")
        if d.religar:
            self.religar(nome, d.religar, cfg)
        return linha

    @staticmethod
    def idade_batimento(nome: str, bat: dict, agora: float) -> tuple[float | None, str | None]:
        if bat.get("tipo") == "cliente":
            d = ler_json_obj(caminhos.pasta_batimentos() / f"{nome}.json")
            try:
                return (agora - float(d["ts"]), d.get("estado")) if d else (None, None)
            except (KeyError, TypeError, ValueError):
                return None, None
        if bat.get("tipo") == "arquivo":                 # bot legado: a idade do log é o sinal de vida
            caminho = caminhos.caminho_do_inventario(bat.get("caminho", ""))
            mais_novo = None
            for arq in caminho.parent.glob(caminho.name) if caminho.name else []:
                try:                                     # o arquivo pode ser rotacionado entre o glob e o stat
                    mtime = arq.stat().st_mtime
                except OSError:
                    continue
                mais_novo = mtime if mais_novo is None else max(mais_novo, mtime)
            return (None, None) if mais_novo is None else (agora - mais_novo, "ok")
        return None, None

    def religar(self, nome: str, motivo: str, cfg: dict) -> None:
        agora = self.agora()
        if agora - self.estado["religado_em"].get(nome, 0) < ESPERA_ENTRE_RELIGAMENTOS_MIN * 60:
            return
        ok, detalhe = self.pm2.reiniciar(nome)
        self.estado["religado_em"][nome] = agora
        log.warning("religando %s (%s): %s", nome, motivo, "ok" if ok else detalhe[:200])
        self.abrir(nome, "travado", "critico",
                   f"{nome} {motivo}: " + ("religado automaticamente." if ok else f"NÃO consegui religar ({detalhe[:120]})."), cfg)

    # ---- incidentes e alertas ---------------------------------------------------------------------------
    def abrir(self, servico: str, tipo: str, nivel: str, texto: str, cfg: dict) -> None:
        chave = f"{servico}:{tipo}"
        agora = self.agora()
        inc = self.estado["incidentes"].get(chave)
        if inc is None:
            inc = {"chave": chave, "servico": servico, "tipo": tipo, "nivel": nivel, "texto": texto,
                   "desde": agora, "ultimo_alerta": agora, "entregue": False}
            self.estado["incidentes"][chave] = inc
            inc["entregue"] = self._enviar(texto, servico, nivel)
            return
        inc.update(texto=texto, nivel=nivel)
        if inc.get("entregue") and agora - inc["ultimo_alerta"] > float(cfg.get("repetir_alerta_horas", 4)) * 3600:
            inc["ultimo_alerta"] = agora
            inc["entregue"] = self._enviar(f"(continua há {fmt_dur(agora - inc['desde'])}) {texto}", servico, nivel)

    def fechar(self, chave: str, cfg: dict, motivo: str | None = None) -> None:
        inc = self.estado["incidentes"].pop(chave, None)
        if not inc:
            return
        duracao = fmt_dur(self.agora() - inc.get("desde", self.agora()))
        if motivo or not inc.get("entregue"):
            # parado de propósito / saiu do inventário, ou o alerta nunca chegou a ninguém: só registra
            log.info("ENCERRADO (%s, %s): %s", motivo or "alerta nunca entregue", duracao, inc.get("texto"))
            return
        self._enviar(f"Resolvido ({duracao}): {inc.get('texto')}", inc.get("servico", "?"), inc.get("nivel", "grave"),
                     resolvido=True)

    def _fora(self) -> set[str]:
        return {i.get("servico") for i in self.estado["incidentes"].values()} | self.nao_online

    def _enviar(self, texto: str, servico: str, nivel: str, resolvido: bool = False, origem: str = "vigia",
                assunto: str | None = None) -> bool:
        rotulo = "ok" if resolvido else nivel
        primeira = (texto.splitlines() or [""])[0]
        if origem == "vigia":                            # o painel lê estas linhas como eventos do vigia
            log.warning("ALERTA [%s] %s", rotulo, primeira)
        else:                                            # pedido de um bot: o painel mostra pela entrega
            log.info("MENSAGEM de %s [%s]: %s", origem, rotulo, primeira)
        quem = servico.lstrip("_") or "supervisor"
        assunto = assunto or f"[supervisor] {ROTULO_NIVEL.get(rotulo, rotulo.upper())} · {quem}: {texto[:90]}"
        return self.desp.enviar(Mensagem(assunto, texto, nivel, servico, origem, resolvido), self._fora())

    def _reenviar_pendentes(self) -> None:
        agora = self.agora()
        for inc in self.estado["incidentes"].values():
            if not inc.get("entregue") and agora - inc.get("ultimo_alerta", 0) >= RETENTATIVA_SEG:
                inc["ultimo_alerta"] = agora
                inc["entregue"] = self._enviar(inc.get("texto", ""), inc.get("servico", "?"), inc.get("nivel", "grave"))

    def _fechar_orfaos(self, ativos: set[str], cfg: dict) -> None:
        """Incidente de serviço que saiu do inventário (ou foi desativado) é encerrado. No original ficava aberto
        para sempre."""
        for chave, inc in list(self.estado["incidentes"].items()):
            svc = str(inc.get("servico") or "")
            if not svc.startswith("_") and svc not in ativos:
                self.fechar(chave, cfg, motivo="saiu do inventário ou foi desativado")
        for k in ("contagem_pm2", "reinicios", "religado_em"):
            for svc in [s for s in self.estado[k] if s not in ativos]:
                del self.estado[k][svc]

    def entregar_fila(self, cfg: dict) -> None:
        """Alertas pedidos pelos bots (cliente.alerta / cliente.notificar), com o mesmo controle de repetição.
        O pedido só é apagado depois de entregue (no original era apagado mesmo com todos os canais falhando)."""
        pasta = caminhos.pasta_fila_alertas()
        agora = self.agora()
        repetir = float(cfg.get("repetir_alerta_horas", 4)) * 3600
        enviada = self.estado["fila_enviada"]
        for chave in [k for k, t in enviada.items() if agora - t > repetir]:   # sem isto o estado crescia sem fim
            del enviada[chave]
        if not pasta.is_dir():
            return
        for arq in sorted(pasta.glob("*.json")):
            a = ler_json_obj(arq)
            if a is None or not a.get("texto"):
                self._para_falhas(arq, "pedido ilegível")
                continue
            nivel = a.get("nivel") if a.get("nivel") in ROTULO_NIVEL else "grave"
            chave = str(a.get("chave") or f"{a.get('servico')}:{str(a['texto'])[:60]}")
            if nivel != "info" and agora - enviada.get(chave, -1e18) <= repetir:
                arq.unlink(missing_ok=True)                # repetido dentro da janela: descartado de propósito
                continue
            if agora - self._tentativa_fila.get(arq.name, -1e18) < RETENTATIVA_SEG:
                continue
            self._tentativa_fila[arq.name] = agora
            svc = str(a.get("servico") or "?")
            assunto = f"[supervisor] {svc}: {a.get('assunto') or str(a['texto'])[:90]}"
            if self._enviar(str(a["texto"]), svc, nivel, origem=svc, assunto=assunto):
                if nivel != "info":
                    enviada[chave] = agora
                arq.unlink(missing_ok=True)
                self._tentativa_fila.pop(arq.name, None)
            else:
                try:
                    velho = agora - arq.stat().st_mtime > MAX_FILA_HORAS * 3600
                except OSError:
                    velho = False
                if velho:
                    self._para_falhas(arq, f"nenhum canal entregou em {MAX_FILA_HORAS} h")

    @staticmethod
    def _para_falhas(arq: Path, motivo: str) -> None:
        destino = arq.parent / "falhas"
        try:
            destino.mkdir(exist_ok=True)
            arq.replace(destino / arq.name)
            log.error("pedido de alerta %s movido para falhas: %s", arq.name, motivo)
        except OSError as e:
            log.error("pedido de alerta %s: %s (%s)", arq.name, motivo, e)

    def resumo_diario(self, cfg: dict, linhas: list[dict]) -> None:
        hora = hora_do_dia(cfg.get("resumo_diario"))
        if hora is None:
            return
        agora = dt.datetime.fromtimestamp(self.agora())
        hoje = agora.date().isoformat()
        if agora.time() < hora or self.estado.get("ultimo_resumo") == hoje:
            return
        if self.agora() - self._tentativa_resumo < RETENTATIVA_SEG * 3:
            return
        self._tentativa_resumo = self.agora()
        partes = [f"Resumo do dia ({agora:%d/%m %H:%M})"]
        for li in linhas:
            partes.append(f"- {li['servico']}: {li['pm2']} há {li['uptime'] or 'n/d'}, "
                          f"{li['reinicios_24h'] if li['reinicios_24h'] is not None else 'n/d'} reinício(s) em 24 h"
                          + (f", último sinal há {li['batimento_min']} min" if li["batimento_min"] is not None else ""))
        abertos = list(self.estado["incidentes"].values())
        partes.append("Sem incidentes abertos." if not abertos
                      else "Incidentes abertos:\n" + "\n".join(f"- {i.get('texto')}" for i in abertos))
        if self._enviar("\n".join(partes), caminhos.NOME_VIGIA, "info", assunto="[supervisor] resumo do dia"):
            self.estado["ultimo_resumo"] = hoje

    def _manutencao(self) -> None:
        """Uma vez por dia: apaga registros de consumo de API com mais de 40 dias (o painel mostra até 30)."""
        hoje = dt.date.fromtimestamp(self.agora()).isoformat()
        if self.estado.get("ultima_manutencao") == hoje:
            return
        self.estado["ultima_manutencao"] = hoje
        limite = self.agora() - DIAS_USO_GUARDADOS * 86400
        pasta = caminhos.pasta_uso()
        for arq in pasta.glob("*.jsonl") if pasta.is_dir() else []:
            try:
                if arq.stat().st_mtime < limite:
                    arq.unlink()
            except OSError:
                pass


def configurar_log() -> None:
    pasta = caminhos.pasta_runtime()
    pasta.mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s | %(name)s | %(levelname)s | %(message)s")
    arquivo = RotatingFileHandler(caminhos.log_vigia(), maxBytes=5 * 1024 * 1024, backupCount=3, encoding="utf-8")
    arquivo.setFormatter(fmt)
    tela = logging.StreamHandler(sys.stdout)
    tela.setFormatter(fmt)
    logging.basicConfig(level=logging.INFO, handlers=[arquivo, tela], force=True)


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    configurar_log()
    vigia = Vigia()
    log.info("vigia iniciado (inventário: %s; runtime: %s%s)", vigia.arq_inventario, caminhos.pasta_runtime(),
             "; PM2 SIMULADO" if getattr(vigia.pm2, "simulado", False) else "")
    while True:
        try:
            vigia.ciclo()
        except Exception:  # noqa: BLE001 - o vigia nunca morre por um ciclo ruim
            log.exception("erro no ciclo do vigia")
        if "--uma-vez" in argv:
            return 0
        time.sleep(caminhos.intervalo_vigia())

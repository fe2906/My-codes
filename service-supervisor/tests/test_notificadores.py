"""Canais de alerta: escolha, falhas isoladas e segredos só no ambiente."""
import io
import json

from supervisor_servicos import notificadores as N
from supervisor_servicos.notificadores import Mensagem


class Canal(N.Notificador):
    tipo = "teste"

    def __init__(self, nome, falha=False, pronto=True, **kw):
        super().__init__(nome, **kw)
        self.falha, self.pronto, self.recebidas = falha, pronto, []

    def configurado(self):
        return self.pronto, "" if self.pronto else "falta X"

    def enviar(self, msg):
        if self.falha:
            raise ConnectionError("servidor recusou")
        self.recebidas.append(msg)


def msg(nivel="grave", servico="bot", resolvido=False):
    return Mensagem("[supervisor] teste", "texto", nivel, servico, "vigia", resolvido)


def test_nivel_minimo_e_canal_nao_configurado():
    info, grave, sem = Canal("info"), Canal("grave", nivel_minimo="grave"), Canal("sem", pronto=False)
    escolhidos, _ = N.selecionar([info, grave, sem], msg("aviso"))
    assert escolhidos == [info]
    escolhidos, _ = N.selecionar([info, grave, sem], msg("critico"))
    assert escolhidos == [info, grave]


def test_canal_que_depende_do_servico_com_problema():
    chat = Canal("chat", depende_de="bot-chat")
    email = Canal("email")
    escolhidos, pulados = N.selecionar([chat, email], msg("grave", servico="bot-chat"))
    assert escolhidos == [email] and pulados == [chat]            # o aviso sobre o próprio canal vai por fora
    escolhidos, _ = N.selecionar([chat, email], msg("grave", servico="bot-chat", resolvido=True))
    assert escolhidos == [chat, email]                            # o "Resolvido" vai por todos
    escolhidos, _ = N.selecionar([chat, email], msg("info", servico="outro"), fora={"bot-chat"})
    assert escolhidos == [email]                                  # enquanto o bot-chat estiver fora


def test_despachante_isola_falhas_e_registra(tmp_path):
    ruim, bom = Canal("ruim", falha=True), Canal("bom")
    registro = tmp_path / "entregas.jsonl"
    d = N.Despachante([ruim, bom], registro=registro)
    assert d.enviar(msg()) is True and len(bom.recebidas) == 1
    linhas = [json.loads(x) for x in registro.read_text(encoding="utf-8").splitlines()]
    assert [(x["canal"], x["ok"]) for x in linhas] == [("ruim", False), ("bom", True)]
    assert "ConnectionError" in linhas[0]["erro"]
    assert N.Despachante([Canal("r", falha=True)]).enviar(msg()) is False
    so_dependente = N.Despachante([Canal("chat", depende_de="bot")])
    assert so_dependente.enviar(msg(servico="bot")) is False      # tentar de novo quando o bot voltar
    assert N.Despachante([Canal("g", nivel_minimo="grave")]).enviar(msg("info")) is True   # filtrado: não é falha


def test_fabrica_de_canais_e_descricao_sem_segredos():
    env = {"SUPERVISOR_SMTP_HOST": "smtp.exemplo.com", "SUPERVISOR_SMTP_DE": "a@exemplo.com",
           "SUPERVISOR_SMTP_PARA": "b@exemplo.com", "SUPERVISOR_SMTP_USUARIO": "a", "SUPERVISOR_SMTP_SENHA": "s3nh4"}
    cfg = {"canais": [{"tipo": "log", "nome": "registro"}, {"tipo": "email", "nome": "email"},
                      {"tipo": "webhook", "nome": "chat", "ativo": False}, {"tipo": "fax"},
                      {"tipo": "log", "nome": "x", "campo_que_nao_existe": 1}]}
    ativos, inativos, avisos = N.criar_canais(cfg, env)
    assert [c.nome for c in ativos] == ["registro", "email"]
    assert inativos[0]["nome"] == "chat" and inativos[0]["motivo"] == "desativado no inventário"
    assert len(avisos) == 2
    desc = json.dumps(N.Despachante(ativos, inativos).descrever())
    assert "s3nh4" not in desc and "smtp.exemplo.com" not in desc
    assert [c.nome for c in N.criar_canais(None)[0]] == ["registro"]          # padrão: registro em arquivo
    ativos, inativos, _ = N.criar_canais(cfg, env, so_tipos={"log"})
    assert [c.nome for c in ativos] == ["registro"] and {i["nome"] for i in inativos} == {"chat", "email"}


def test_email_por_smtp_com_ambiente():
    chamadas = []

    class SMTPFalso:
        def __init__(self, host, porta, timeout):
            chamadas.append(("conectar", host, porta))

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def starttls(self, context=None):
            chamadas.append(("starttls",))

        def login(self, usuario, senha):
            chamadas.append(("login", usuario, len(senha)))

        def send_message(self, m):
            chamadas.append(("enviar", m["To"], m["Subject"]))

    sem_env = N.EmailNotificador("email", env={})
    assert sem_env.configurado()[0] is False and "SUPERVISOR_SMTP_HOST" in sem_env.configurado()[1]
    env = {"SUPERVISOR_SMTP_HOST": "smtp.exemplo.com", "SUPERVISOR_SMTP_DE": "a@exemplo.com",
           "SUPERVISOR_SMTP_USUARIO": "a", "SUPERVISOR_SMTP_SENHA": "segredo"}
    e = N.EmailNotificador("email", para="ops@exemplo.com", env=env, smtp_factory=SMTPFalso)
    assert e.configurado() == (True, "")
    e.enviar(msg())
    assert chamadas == [("conectar", "smtp.exemplo.com", 587), ("starttls",), ("login", "a", 7),
                        ("enviar", "ops@exemplo.com", "[supervisor] teste")]
    sem_senha = N.EmailNotificador("email", para="x@exemplo.com", env={**env, "SUPERVISOR_SMTP_SENHA": ""})
    assert "SUPERVISOR_SMTP_SENHA" in sem_senha.configurado()[1]


def test_webhook():
    pedidos = []

    class Resp(io.BytesIO):
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def abrir(req, timeout):
        pedidos.append((req.full_url, json.loads(req.data), req.get_method()))
        return Resp(b"ok")

    w = N.WebhookNotificador("chat", campo_texto="content", extra={"username": "supervisor"},
                             env={"SUPERVISOR_WEBHOOK_URL": "https://hooks.exemplo.com/abc"}, abrir_url=abrir)
    w.enviar(msg())
    url, corpo, metodo = pedidos[0]
    assert metodo == "POST" and corpo["content"].startswith("[supervisor] teste") and corpo["username"] == "supervisor"
    assert N.WebhookNotificador("x", env={"SUPERVISOR_WEBHOOK_URL": "ftp://x"}).configurado()[0] is False
    assert N.WebhookNotificador("x", env={}).configurado()[0] is False

    def falha(req, timeout):
        r = Resp(b"")
        r.status = 500
        return r

    w.abrir_url = falha
    try:
        w.enviar(msg())
        raise AssertionError("deveria falhar")
    except RuntimeError as e:
        assert "HTTP 500" in str(e)


def test_log_e_caixa_de_saida(tmp_path):
    log = N.LogNotificador("registro", arquivo=str(tmp_path / "alertas.jsonl"))
    caixa = N.ArquivoNotificador("caixa", pasta=str(tmp_path / "caixa"))
    m = msg()
    log.enviar(m)
    caixa.enviar(m)
    assert json.loads((tmp_path / "alertas.jsonl").read_text(encoding="utf-8"))["id"] == m.id
    arqs = list((tmp_path / "caixa").glob("*.txt"))
    assert len(arqs) == 1 and arqs[0].name.endswith("_bot.txt") and "texto" in arqs[0].read_text(encoding="utf-8")
    assert not list((tmp_path / "caixa").glob("*.tmp"))

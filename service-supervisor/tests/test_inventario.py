"""Validação do inventário: pega antes do PM2 o que ele não mostraria."""
import json
import sys

import pytest

from conftest import RAIZ
from supervisor_servicos import inventario as I


def base(**servico):
    s = {"nome": "bot", "pasta": str(RAIZ / "exemplos" / "bots"), "script": "coletor_precos.py",
         "batimento": {"tipo": "cliente", "max_min": 5}}
    s.update(servico)
    return {"python_padrao": sys.executable, "servicos": [s]}


def erros(inv, **kw):
    return [p for p in I.validar(inv, **kw) if p.nivel == "erro"]


def test_inventario_de_exemplo_e_valido():
    inv = I.carregar(RAIZ / "config" / "servicos.example.json")
    inv["python_padrao"] = sys.executable                         # o PATH de quem roda o teste pode não ter 'python'
    assert erros(inv) == []
    assert I.nomes_esperados(inv)[-1] == "supervisor-vigia"


def test_bom_do_bloco_de_notas_e_json_quebrado(tmp_path):
    arq = tmp_path / "inv.json"
    arq.write_bytes(b"\xef\xbb\xbf" + json.dumps({"servicos": []}).encode())
    assert I.carregar(arq) == {"servicos": []}
    arq.write_text("{", encoding="utf-8")
    with pytest.raises(I.InventarioInvalido):
        I.carregar(arq)
    with pytest.raises(I.InventarioInvalido):
        I.carregar(tmp_path / "nao_existe.json")


@pytest.mark.parametrize("campo, valor, trecho", [
    ("nome", "Meu Bot", "sem espaço"),
    ("nome", "supervisor-vigia", "reservado"),
    ("nome", "pm2-logrotate", "reservado"),
    ("memoria_max", "300MB", "formato do PM2"),
    ("reinicio_diario", "todo dia 5h", "cron"),
    ("batimento", {"tipo": "heartbeat"}, "use cliente"),
    ("batimento", {"tipo": "arquivo"}, "obrigatório no tipo 'arquivo'"),
    ("batimento", {"tipo": "cliente", "max_min": 0}, "número >="),
    ("ativo", "sim", "true ou false"),
    ("args", "--x", "lista de textos"),
    ("python", "%VARIAVEL_QUE_NAO_EXISTE%\\python.exe", "variável de ambiente inexistente"),
    ("python", "C:\\nao\\existe\\python.exe", "interpretador não encontrado"),
    ("pasta", "pasta-que-nao-existe-xyz", "pasta não encontrada"),
    ("script", "nao_existe.py", "arquivo não encontrado"),
    ("env", {"API_TOKEN": "abc123"}, "segredo escrito no inventário"),
])
def test_erros_por_campo(campo, valor, trecho):
    probs = erros(base(**{campo: valor}))
    assert any(trecho in p.texto for p in probs), [str(p) for p in probs]


def test_segredo_por_referencia_e_ok_e_modulo_exclusivo():
    assert erros(base(env={"API_TOKEN": "%MEU_TOKEN%", "MODO": "producao"})) == []
    assert any("um dos dois" in p.texto for p in erros(base(modulo="pacote.mod")))
    assert erros(base(script=None, modulo="supervisor_servicos.painel")) == []


def test_nomes_repetidos_e_bloqueados():
    inv = base()
    inv["servicos"].append(dict(inv["servicos"][0]))
    inv["servicos"].append({"nome": "outro", "pasta": ".", "script": "x.py", "python": "%NAO_EXISTE_XYZ%"})
    probs = I.validar(inv)
    assert any("repetido" in p.texto for p in probs)
    assert I.bloqueados(probs) == {"bot", "outro"}
    assert I.tem_erro(probs, "outro") and I.tem_erro(probs)


def test_alertas_e_canais():
    inv = base()
    inv["alertas"] = {"resumo_diario": "8:30", "repetir_alerta_horas": 4}
    assert erros(inv) == []                                       # sem zero à esquerda é aceito
    inv["alertas"] = {"resumo_diario": "25:61", "reinicios_para_alertar_por_hora": 0, "canais": [
        {"tipo": "fax"}, {"tipo": "email", "senha": "123"}, {"tipo": "webhook", "url": "https://x/token"},
        {"tipo": "log", "nivel_minimo": "urgente"}]}
    textos = " | ".join(p.texto for p in erros(inv))
    for trecho in ("horário inválido", "número >= 1", "não existe", "segredo escrito no arquivo", "url_env", "use um de"):
        assert trecho in textos, trecho
    assert not I.bloqueados(erros(inv))                           # erro global não impede os serviços


def test_aviso_sem_batimento_e_campo_desconhecido():
    probs = I.validar(base(batimento={"tipo": "nenhum"}, xyz=1))
    assert {p.nivel for p in probs} == {"aviso"}


def test_servico_inativo_nao_checa_arquivos():
    assert erros(base(ativo=False, python="%NAO_EXISTE_XYZ%", pasta="nao-existe")) == []

"""
Normalização de identificadores e números: a "cola" entre as fontes.

Cada fonte nomeia o mesmo ativo de um jeito:

    Administrador (XML)   "ACME3"           código B3          | "NOVA US"  ticker Bloomberg estrangeiro
    Sistema interno       "ACME3 BZ"        Bloomberg BR       | "NOVA US"
    Broker (API local)    "ACME3"           código B3
    Broker (extrato IBKR) "NOVA" / "BRIXl"  símbolo da corretora, casado por ISIN

A chave canônica da conciliação é o ticker "limpo": sem o sufixo de tipo Bloomberg (" Equity",
" Index"...), sem o sufixo " BZ" das ações brasileiras, em caixa-alta e com espaços colapsados.
Assim "ACME3 BZ Equity", "ACME3 BZ" e "acme3" viram "ACME3", e "NOVA US" continua "NOVA US".
"""
from __future__ import annotations

import logging
import re

log = logging.getLogger(__name__)

_SUFIXOS_BBG = (" EQUITY", " INDEX", " COMDTY", " CURNCY", " CMDTY")
# ISIN "zerado" (ex.: KY0000000000) é usado por administradores para mascarar o ativo
_ISIN_MASCARADO = re.compile(r"^[A-Z]{2}0{9,10}$")
_ISIN_FORMATO = re.compile(r"^[A-Z]{2}[A-Z0-9]{9}\d$")


def norm_ticker(s) -> str:
    """Ticker canônico usado como chave entre ADM e sistema (e broker, quando o código é o mesmo)."""
    if s is None:
        return ""
    t = re.sub(r"\s+", " ", str(s).strip().upper())
    if not t:
        return ""
    for suf in _SUFIXOS_BBG:
        if t.endswith(suf):
            t = t[: -len(suf)].strip()
            break
    if t.endswith(" BZ"):
        t = t[:-3].strip()
    return t


def norm_isin(s) -> str:
    """ISIN em caixa-alta; vazio, mascarado ('****') ou zerado viram '' (não servem de chave)."""
    if s is None:
        return ""
    t = str(s).strip().upper()
    if not t or set(t) <= {"*"} or _ISIN_MASCARADO.match(t):
        return ""
    return t


_MESES_FUTURO = "FGHJKMNQUVXZ"   # códigos de vencimento (jan..dez), padrão CME/B3/Bloomberg
_RE_VENCIMENTO = re.compile(rf"^([A-Z][A-Z0-9]*?)[{_MESES_FUTURO}]\d{{1,2}}$")


def radical_futuro(codigo) -> str:
    """
    Raiz do contrato futuro, para casar ADM x sistema quando não há ISIN:
    'BGIM26' -> 'BGI', 'ESZ6 Index' -> 'ES', 'DI1F28' -> 'DI1', 'DOL' -> 'DOL'.

    Remove o sufixo Bloomberg e o par letra-do-mês + ano no fim do código. Código sem
    vencimento (o <ativo> do XML já vem só com a raiz) é devolvido inteiro.
    """
    if not codigo:
        return ""
    base = str(codigo).strip().upper()
    for suf in _SUFIXOS_BBG + (" COMMODITY",):
        if base.endswith(suf):
            base = base[: -len(suf)].strip()
            break
    base = base.split(" ")[0]
    m = _RE_VENCIMENTO.match(base)
    return m.group(1) if m else base


def digito_isin(base11: str) -> str:
    """Dígito verificador do ISIN (ISO 6166): letras viram números (A=10...Z=35) e aplica-se Luhn."""
    digitos = "".join(str(int(c, 36)) for c in base11.upper())
    total = 0
    for i, ch in enumerate(reversed(digitos)):
        d = int(ch)
        if i % 2 == 0:  # a partir da direita, dobra as posições ímpares (a do dígito ainda não existe)
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return str((10 - total % 10) % 10)


def isin_valido(isin: str) -> bool:
    t = (isin or "").strip().upper()
    return bool(_ISIN_FORMATO.match(t)) and digito_isin(t[:11]) == t[11]


_MILHAR_VIRGULA = re.compile(r"^\d{1,3}(,\d{3})+(\.\d+)?$")   # 1,234,567.89 (padrão US)
_MILHAR_PONTO = re.compile(r"^\d{1,3}(\.\d{3})+(,\d+)?$")     # 1.234.567,89 (padrão BR)


def to_float(x, default: float = 0.0) -> float:
    """
    Converte texto numérico das fontes em float.

    As fontes deste sistema usam PONTO decimal (XML ANBIMA e extrato IBKR), então o que o
    float() do Python aceita é lido direto ("1.500" = 1,5). Só se o float() falhar entram as
    regras de separador de milhar: "1,500" -> 1500 (US), "1.234,56" -> 1234,56 (BR),
    "12,5" -> 12,5 (vírgula decimal sem milhar). Negativo contábil "(1,234.00)" é aceito.
    Texto não numérico devolve `default` e gera aviso no log.
    """
    if x is None:
        return default
    if isinstance(x, (int, float)):
        return float(x)
    s = str(x).strip().replace(" ", "")
    if not s:
        return default
    negativo = s.startswith("(") and s.endswith(")")
    if negativo:
        s = s[1:-1]
    sinal = ""
    if s[:1] in "+-":
        sinal, s = s[0], s[1:]
    try:
        v = float(s)
    except ValueError:
        if _MILHAR_VIRGULA.match(s):
            v = float(s.replace(",", ""))
        elif _MILHAR_PONTO.match(s):
            v = float(s.replace(".", "").replace(",", "."))
        elif s.count(",") == 1 and "." not in s:
            v = float(s.replace(",", "."))
        else:
            log.warning("valor não numérico ignorado: %r", x)
            return default
    if sinal == "-":
        v = -v
    return -v if negativo else v

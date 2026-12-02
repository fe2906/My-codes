"""Calendário de dias úteis brasileiro, gerado por regra (sem lista de feriados fixa no código).

É o calendário de feriados nacionais usado na contagem de dias úteis (DU) dos contratos de juros
da B3 e na convenção DU/252:

- feriados fixos: 01/01, 21/04, 01/05, 07/09, 12/10, 02/11, 15/11, 20/11 (a partir de 2024) e 25/12;
- feriados móveis, calculados a partir da Páscoa (P): segunda e terça de Carnaval (P-48 e P-47),
  Sexta-feira Santa (P-2) e Corpus Christi (P+60).

Casos especiais:
- 20/11 (Dia Nacional de Zumbi e da Consciência Negra) é feriado nacional desde a Lei 14.759/2023,
  ou seja, a partir de 2024. Antes disso era feriado só em alguns estados/municípios e não entra.
- Carnaval e Corpus Christi são "ponto facultativo" na lei federal, mas não há liquidação
  financeira nesses dias: o mercado os trata como feriado (é o calendário da ANBIMA).
- Quarta-feira de Cinzas é dia útil (o pregão só abre mais tarde).
- Feriado que cai em fim de semana não é transferido. Em 2019, por exemplo, a Páscoa caiu em
  21/04 e Tiradentes não gerou dia a menos.
- O calendário de *negociação* da B3 pode ter fechamentos que não mudam a contagem de DU (em geral
  não há pregão em 24/12 e 31/12). Para isso, passe as datas em ``feriados_extras``.
- As regras são as atuais. Para datas muito antigas (antes de 1980, por exemplo) a lista legal era
  outra.
"""
from __future__ import annotations

from datetime import date, timedelta

import numpy as np
import pandas as pd

FERIADOS_FIXOS: tuple[tuple[int, int, str, int], ...] = (
    # (mês, dia, nome, primeiro ano em que vale)
    (1, 1, "Confraternização Universal", 0),
    (4, 21, "Tiradentes", 0),
    (5, 1, "Dia do Trabalho", 0),
    (9, 7, "Independência do Brasil", 0),
    (10, 12, "Nossa Senhora Aparecida", 0),
    (11, 2, "Finados", 0),
    (11, 15, "Proclamação da República", 0),
    (11, 20, "Dia Nacional de Zumbi e da Consciência Negra", 2024),
    (12, 25, "Natal", 0),
)

FERIADOS_MOVEIS: tuple[tuple[int, str], ...] = (
    # (dias em relação à Páscoa, nome)
    (-48, "Carnaval (segunda-feira)"),
    (-47, "Carnaval (terça-feira)"),
    (-2, "Sexta-feira Santa"),
    (60, "Corpus Christi"),
)


def pascoa(ano: int) -> date:
    """Domingo de Páscoa no calendário gregoriano (algoritmo de Meeus/Jones/Butcher)."""
    a = ano % 19
    b, c = divmod(ano, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    l = (32 + 2 * e + 2 * i - h - k) % 7  # noqa: E741 (nome do algoritmo original)
    m = (a + 11 * h + 22 * l) // 451
    mes, dia = divmod(h + l - 7 * m + 114, 31)
    return date(ano, mes, dia + 1)


def feriados_nacionais(ano: int) -> list[tuple[date, str]]:
    """Feriados nacionais de um ano, em ordem de data (inclusive os que caem em fim de semana)."""
    lista = [(date(ano, mes, dia), nome) for mes, dia, nome, desde in FERIADOS_FIXOS if ano >= desde]
    p = pascoa(ano)
    lista += [(p + timedelta(days=delta), nome) for delta, nome in FERIADOS_MOVEIS]
    return sorted(lista)


def _para_dias(x) -> np.ndarray:
    """Converte data(s) em ``datetime64[D]``. Aceita str ISO, date, datetime, Timestamp e arrays."""
    arr = np.atleast_1d(x)
    if np.issubdtype(arr.dtype, np.datetime64):
        return arr.astype("datetime64[D]")
    return pd.to_datetime(arr).values.astype("datetime64[D]")


def _para_date(d64: np.ndarray):
    datas = [pd.Timestamp(v).date() for v in d64]
    return datas[0] if len(datas) == 1 else np.array(datas, dtype=object)


class CalendarioBR:
    """Dias úteis com os feriados nacionais brasileiros.

    Usa ``numpy.busday_*``, então todas as operações são vetorizadas. As datas consultadas precisam
    estar entre ``ano_inicial`` e ``ano_final`` (fora disso não há feriados gerados e o resultado
    estaria errado, então é erro).
    """

    def __init__(self, ano_inicial: int = 1990, ano_final: int = 2100, feriados_extras=()):
        if ano_final < ano_inicial:
            raise ValueError("ano_final menor que ano_inicial")
        self.ano_inicial, self.ano_final = ano_inicial, ano_final
        nomes: dict[date, str] = {}
        for ano in range(ano_inicial, ano_final + 1):
            for d, nome in feriados_nacionais(ano):
                nomes[d] = nome if d not in nomes else f"{nomes[d]} / {nome}"
        for d in _para_dias(feriados_extras) if len(feriados_extras) else []:
            nomes.setdefault(pd.Timestamp(d).date(), "Feriado extra")
        self._nomes = dict(sorted(nomes.items()))
        self._feriados = np.array(sorted(nomes), dtype="datetime64[D]")
        self._busdaycal = np.busdaycalendar(weekmask="1111100", holidays=self._feriados)

    # ------------------------------------------------------------------ utilidades internas
    def _checar(self, d64: np.ndarray) -> None:
        anos = d64.astype("datetime64[Y]").astype(int) + 1970
        if anos.min() < self.ano_inicial or anos.max() > self.ano_final:
            raise ValueError(f"data fora do intervalo do calendário ({self.ano_inicial}-{self.ano_final})")

    # ------------------------------------------------------------------ consultas
    def feriados(self, ano: int | None = None) -> pd.DataFrame:
        """Tabela (data, nome, dia_semana) dos feriados de um ano, ou de todos os anos."""
        itens = [(d, n) for d, n in self._nomes.items() if ano is None or d.year == ano]
        df = pd.DataFrame(itens, columns=["data", "nome"])
        nomes_dia = ["segunda", "terça", "quarta", "quinta", "sexta", "sábado", "domingo"]
        df["dia_semana"] = [nomes_dia[d.weekday()] for d in df["data"]]
        return df

    def eh_dia_util(self, datas):
        d = _para_dias(datas)
        self._checar(d)
        r = np.is_busday(d, busdaycal=self._busdaycal)
        return bool(r[0]) if np.ndim(datas) == 0 else r

    def dias_uteis(self, inicio, fim):
        """Número de dias úteis em [inicio, fim).

        Quando as duas datas são úteis, é igual à contagem em (inicio, fim], que é a convenção da B3
        para o prazo de um DI1 (do pregão até o vencimento). Se ``fim < inicio`` o resultado é negativo.
        """
        a, b = _para_dias(inicio), _para_dias(fim)
        self._checar(a)
        self._checar(b)
        r = np.busday_count(a, b, busdaycal=self._busdaycal)
        return int(r[0]) if np.ndim(inicio) == 0 and np.ndim(fim) == 0 else r

    def somar_dias_uteis(self, datas, n):
        """n-ésimo dia útil depois (n > 0) ou antes (n < 0) de cada data.

        Se a data não for útil: sábado + 1 DU = segunda, sábado - 1 DU = sexta. Com n = 0 a data é
        ajustada para o próximo dia útil.
        """
        d = _para_dias(datas)
        self._checar(d)
        n_arr = np.broadcast_to(np.asarray(n, dtype=int), d.shape) if np.ndim(n) == 0 else np.asarray(n, dtype=int)
        para_frente = np.busday_offset(d, n_arr, roll="backward", busdaycal=self._busdaycal)
        para_tras = np.busday_offset(d, n_arr, roll="forward", busdaycal=self._busdaycal)
        r = np.where(n_arr > 0, para_frente, para_tras)
        return _para_date(r) if np.ndim(datas) == 0 and np.ndim(n) == 0 else r

    def ajustar(self, datas, convencao: str = "seguinte"):
        """Ajusta datas não úteis: ``seguinte``, ``anterior`` ou ``seguinte_modificado``."""
        d = _para_dias(datas)
        self._checar(d)
        if convencao == "seguinte":
            r = np.busday_offset(d, 0, roll="forward", busdaycal=self._busdaycal)
        elif convencao == "anterior":
            r = np.busday_offset(d, 0, roll="backward", busdaycal=self._busdaycal)
        elif convencao == "seguinte_modificado":
            r = np.busday_offset(d, 0, roll="modifiedfollowing", busdaycal=self._busdaycal)
        else:
            raise ValueError(f"convenção desconhecida: {convencao}")
        return _para_date(r) if np.ndim(datas) == 0 else r

    def ultimo_dia_util(self, ate=None) -> date:
        """Último dia útil estritamente anterior a ``ate`` (padrão: hoje)."""
        return self.somar_dias_uteis(ate or date.today(), -1)

    def primeiro_dia_util_do_mes(self, ano: int, mes: int) -> date:
        return self.ajustar(date(ano, mes, 1), "seguinte")

    def dias_uteis_no_ano(self, ano: int) -> int:
        return self.dias_uteis(date(ano, 1, 1), date(ano + 1, 1, 1))

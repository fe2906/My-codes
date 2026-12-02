from datetime import date

import numpy as np
import pytest

from derivbr import CalendarioBR, feriados_nacionais, pascoa


@pytest.fixture(scope="module")
def cal():
    return CalendarioBR()


@pytest.mark.parametrize("ano,esperado", [
    (2000, date(2000, 4, 23)), (2008, date(2008, 3, 23)), (2019, date(2019, 4, 21)), (2024, date(2024, 3, 31)),
    (2025, date(2025, 4, 20)), (2026, date(2026, 4, 5)), (2038, date(2038, 4, 25)),  # 2038: a mais tardia possível
    (1818, date(1818, 3, 22)), (2285, date(2285, 3, 22)),                            # a mais cedo possível
])
def test_pascoa(ano, esperado):
    assert pascoa(ano) == esperado


def test_feriados_moveis_2024_e_2026():
    f24 = dict(feriados_nacionais(2024))
    assert f24[date(2024, 2, 12)].startswith("Carnaval") and f24[date(2024, 2, 13)].startswith("Carnaval")
    assert f24[date(2024, 3, 29)] == "Sexta-feira Santa"
    assert f24[date(2024, 5, 30)] == "Corpus Christi"
    f26 = dict(feriados_nacionais(2026))
    for d in (date(2026, 2, 16), date(2026, 2, 17), date(2026, 4, 3), date(2026, 6, 4)):
        assert d in f26


def test_consciencia_negra_so_a_partir_de_2024():
    assert date(2023, 11, 20) not in dict(feriados_nacionais(2023))
    assert date(2024, 11, 20) in dict(feriados_nacionais(2024))


def test_quarta_de_cinzas_e_dia_util(cal):
    assert cal.eh_dia_util(date(2026, 2, 18))
    assert not cal.eh_dia_util(date(2026, 2, 17))
    # sexta antes do Carnaval + 1 DU = quarta de cinzas
    assert cal.somar_dias_uteis(date(2026, 2, 13), 1) == date(2026, 2, 18)


@pytest.mark.parametrize("ano,du", [(2019, 253), (2023, 249), (2024, 253), (2025, 252), (2026, 249)])
def test_dias_uteis_no_ano(cal, ano, du):
    # Conferido contra o calendário ANBIMA (pacote bizdays, que conta (início, fim] e por isso dá 1 a menos
    # quando o 1º de janeiro é ajustado para o 2 de janeiro).
    assert cal.dias_uteis_no_ano(ano) == du


def test_contagem_de_du_convencao_b3(cal):
    # sexta 03/04/2026 é Sexta-feira Santa: de quinta 02/04 a segunda 06/04 há 1 DU
    assert cal.dias_uteis(date(2026, 4, 2), date(2026, 4, 6)) == 1
    assert cal.dias_uteis(date(2026, 4, 6), date(2026, 4, 2)) == -1
    assert cal.dias_uteis("2026-01-02", "2026-01-02") == 0
    v = cal.dias_uteis(date(2026, 1, 2), np.array(["2026-01-05", "2026-02-02"], dtype="datetime64[D]"))
    assert list(v) == [1, 21]  # [02/01, 02/02): a sexta 02/01 e mais 4 semanas cheias


def test_somar_dias_uteis_a_partir_de_fim_de_semana(cal):
    sabado = date(2026, 3, 7)
    assert cal.somar_dias_uteis(sabado, 1) == date(2026, 3, 9)
    assert cal.somar_dias_uteis(sabado, -1) == date(2026, 3, 6)
    assert cal.somar_dias_uteis(sabado, 0) == date(2026, 3, 9)
    assert cal.ultimo_dia_util(date(2026, 1, 2)) == date(2025, 12, 31)


def test_ajustes(cal):
    assert cal.ajustar(date(2026, 1, 1), "seguinte") == date(2026, 1, 2)
    assert cal.ajustar(date(2026, 1, 1), "anterior") == date(2025, 12, 31)
    # 31/05/2026 é domingo: o seguinte (01/06) muda de mês, então o modificado volta para sexta 29/05
    assert cal.ajustar(date(2026, 5, 31), "seguinte_modificado") == date(2026, 5, 29)
    assert cal.primeiro_dia_util_do_mes(2027, 1) == date(2027, 1, 4)


def test_feriados_extras_e_tabela(cal):
    cal_b3 = CalendarioBR(2020, 2030, feriados_extras=[date(2026, 12, 24), date(2026, 12, 31)])
    assert cal.eh_dia_util(date(2026, 12, 24)) and not cal_b3.eh_dia_util(date(2026, 12, 24))
    tab = cal.feriados(2026)
    assert len(tab) == 13 and {"data", "nome", "dia_semana"} <= set(tab.columns)


def test_data_fora_do_intervalo_e_erro():
    cal = CalendarioBR(2020, 2030)
    with pytest.raises(ValueError):
        cal.dias_uteis(date(2019, 1, 1), date(2020, 6, 1))

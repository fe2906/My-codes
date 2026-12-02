"""
Regiões de trigo usadas no fator de clima e na escolha das imagens de satélite.

Cada região tem:
  pais         país (o peso do país vem da participação nas EXPORTAÇÕES mundiais,
               calculada do USDA PSD; não é digitado aqui)
  lat, lon     ponto representativo do cinturão triticultor
  tipo         "inverno" ou "primavera"
  sens         sensibilidade da lavoura ao clima em cada mês (jan..dez), 0 a 1.
               1 = floração/enchimento de grão (cada semana seca ou quente tira
               produtividade); 0 = sem lavoura no campo ou dormência.
  fases        nome da fase em cada mês (jan..dez)

sens e fases vêm de um PERFIL de calendário (aproximação mensal dos calendários agrícolas
do USDA/IPAD: ipad.fas.usda.gov/ogamaps/cropcalendar.aspx). Para mudar o calendário de um
grupo de regiões, edite o perfil (as duas tuplas andam juntas).

Índia e China entram para COMPARAÇÃO com os exportadores: o peso delas no fator vem da
exportação, que é quase zero. Seca lá quase não chega ao preço de Chicago, a não ser via
política (ban de exportação, importação).
"""
from __future__ import annotations

from dataclasses import dataclass

_D, _E, _S = "dormência", "entressafra", "sem lavoura"

# Perfil = (sensibilidade jan..dez, nome da fase jan..dez)
#                        jan  fev  mar  abr  mai  jun  jul  ago  set  out  nov  dez
RU_SUL = ((0.0, 0.0, 0.2, 0.5, 1.0, 1.0, 0.3, 0.0, 0.4, 0.4, 0.1, 0.0),       # inverno: Krasnodar/Rostov/Stavropol
          (_D, _D, "retomada", "perfilhamento", "floração", "enchimento", "colheita", _E, "plantio",
           "plantio/emergência", "estabelecimento", _D))
RU_VOLGA = ((0.0, 0.0, 0.0, 0.3, 0.7, 1.0, 0.6, 0.1, 0.3, 0.3, 0.0, 0.0),     # inverno: Volga/Centro
            (_D, _D, _D, "retomada", "perfilhamento", "floração/enchimento", "enchimento/colheita", "colheita",
             "plantio", "emergência", _D, _D))
PRIMAVERA_N = ((0.0, 0.0, 0.0, 0.0, 0.2, 0.6, 1.0, 0.6, 0.1, 0.0, 0.0, 0.0),  # Sibéria/Urais/Cazaquistão/Canadá/Dakota
               (_S, _S, _S, _S, "plantio", "perfilhamento", "floração/enchimento", "enchimento/colheita",
                "colheita", _S, _S, _S))
UCRANIA = ((0.0, 0.0, 0.2, 0.5, 1.0, 1.0, 0.3, 0.0, 0.3, 0.3, 0.0, 0.0),
           (_D, _D, "retomada", "perfilhamento", "floração", "enchimento", "colheita", _E, "plantio",
            "plantio/emergência", _D, _D))
UE_OESTE = ((0.0, 0.0, 0.2, 0.5, 1.0, 1.0, 0.3, 0.0, 0.0, 0.2, 0.1, 0.0),     # França/Alemanha/Polônia
            (_D, _D, "retomada", "elongação", "floração", "enchimento", "colheita", _E, _E, "plantio",
             "emergência", _D))
UE_LESTE = ((0.0, 0.0, 0.3, 0.6, 1.0, 0.8, 0.2, 0.0, 0.2, 0.3, 0.0, 0.0),     # Romênia/Bulgária
            (_D, _D, "retomada", "elongação", "floração/enchimento", "enchimento", "colheita", _E, "plantio",
             "plantio/emergência", "estabelecimento", _D))
EUA_HRW = ((0.0, 0.1, 0.5, 1.0, 1.0, 0.3, 0.0, 0.0, 0.3, 0.3, 0.2, 0.0),      # Kansas/Oklahoma/Texas
           (_D, _D, "retomada", "espigamento", "floração/enchimento", "colheita", "colheita", _E, "plantio",
            "plantio/emergência", "estabelecimento", _D))
EUA_PNW = ((0.0, 0.0, 0.2, 0.4, 0.8, 1.0, 0.5, 0.0, 0.0, 0.0, 0.0, 0.0),      # Washington
           (_D, _D, "retomada", "elongação", "espigamento", "floração/enchimento", "enchimento/colheita",
            "colheita", "plantio", "emergência", _D, _D))
AUSTRALIA = ((0.0, 0.0, 0.0, 0.0, 0.3, 0.4, 0.5, 0.8, 1.0, 1.0, 0.3, 0.0),
             (_E, _E, _E, _E, "plantio", "estabelecimento", "perfilhamento", "elongação", "floração",
              "enchimento", "colheita", "colheita"))
ARGENTINA = ((0.0, 0.0, 0.0, 0.0, 0.0, 0.2, 0.4, 0.6, 0.8, 1.0, 0.7, 0.2),
             (_E, _E, _E, _E, _E, "plantio", "estabelecimento", "perfilhamento", "elongação",
              "floração/enchimento", "enchimento/colheita", "colheita"))
INDIA = ((0.4, 0.8, 1.0, 0.3, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.1, 0.2),        # rabi, quase todo irrigado
         ("perfilhamento", "floração", "enchimento", "colheita", _E, _E, _E, _E, _E, _E, "plantio",
          "estabelecimento"))
CHINA = ((0.0, 0.1, 0.5, 0.8, 1.0, 0.3, 0.0, 0.0, 0.0, 0.2, 0.1, 0.0),
         (_D, "retomada", "elongação", "espigamento", "floração/enchimento", "colheita", _E, _E, _E,
          "plantio", "emergência", _D))

MESES_PT = ("jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez")


@dataclass(frozen=True)
class RegiaoTrigo:
    nome: str
    pais: str
    lat: float
    lon: float
    tipo: str
    sens: tuple
    fases: tuple

    def sens_mes(self, mes: int) -> float:
        return float(self.sens[mes - 1])

    def fase_mes(self, mes: int) -> str:
        return self.fases[mes - 1] if len(self.fases) == 12 else "n/d"


def _r(nome, pais, lat, lon, tipo, perfil) -> RegiaoTrigo:
    sens, fases = perfil
    assert len(sens) == 12 and len(fases) == 12, f"perfil de {nome} precisa de 12 meses"
    return RegiaoTrigo(nome, pais, lat, lon, tipo, tuple(sens), tuple(fases))


REGIOES: list[RegiaoTrigo] = [
    # Rússia — maior exportador; o Sul escoa pelos portos do Mar Negro
    _r("Krasnodar",          "Russia",     45.0,  39.0, "inverno",   RU_SUL),
    _r("Rostov",             "Russia",     47.2,  39.7, "inverno",   RU_SUL),
    _r("Stavropol",          "Russia",     45.0,  41.9, "inverno",   RU_SUL),
    _r("Volgograd",          "Russia",     48.7,  44.5, "inverno",   RU_VOLGA),
    _r("Saratov",            "Russia",     51.5,  46.0, "inverno",   RU_VOLGA),
    _r("Kursk_Centro",       "Russia",     51.7,  36.2, "inverno",   RU_VOLGA),
    _r("Orenburg",           "Russia",     51.8,  55.1, "primavera", PRIMAVERA_N),
    _r("Altai_Siberia",      "Russia",     52.5,  82.0, "primavera", PRIMAVERA_N),
    # Ucrânia
    _r("Odesa",              "Ukraine",    46.5,  30.7, "inverno",   UCRANIA),
    _r("Kirovohrad",         "Ukraine",    48.5,  32.3, "inverno",   UCRANIA),
    _r("Kharkiv",            "Ukraine",    49.9,  36.2, "inverno",   UCRANIA),
    _r("Kyiv",               "Ukraine",    50.0,  30.5, "inverno",   UCRANIA),
    # Cazaquistão (trigo de primavera)
    _r("Kostanay",           "Kazakhstan", 53.2,  63.6, "primavera", PRIMAVERA_N),
    _r("Akmola",             "Kazakhstan", 51.2,  71.4, "primavera", PRIMAVERA_N),
    _r("Cazaquistao_Norte",  "Kazakhstan", 54.9,  69.1, "primavera", PRIMAVERA_N),
    # União Europeia
    _r("Champagne_FR",       "EU",         49.0,   4.0, "inverno",   UE_OESTE),
    _r("Picardie_FR",        "EU",         49.8,   2.5, "inverno",   UE_OESTE),
    _r("Beauce_FR",          "EU",         48.1,   1.6, "inverno",   UE_OESTE),
    _r("BaixaSaxonia_DE",    "EU",         52.5,   9.5, "inverno",   UE_OESTE),
    _r("Baviera_DE",         "EU",         48.8,  11.5, "inverno",   UE_OESTE),
    _r("Polonia",            "EU",         52.0,  19.0, "inverno",   UE_OESTE),
    _r("Romenia",            "EU",         44.3,  26.0, "inverno",   UE_LESTE),
    _r("Bulgaria",           "EU",         43.6,  27.8, "inverno",   UE_LESTE),
    # Estados Unidos
    _r("Kansas_HRW",         "USA",        38.5, -98.0, "inverno",   EUA_HRW),
    _r("Oklahoma_HRW",       "USA",        35.5, -97.5, "inverno",   EUA_HRW),
    _r("Texas_HRW",          "USA",        34.5,-101.5, "inverno",   EUA_HRW),
    _r("DakotaNorte_HRS",    "USA",        47.5,-100.0, "primavera", PRIMAVERA_N),
    _r("Montana",            "USA",        47.5,-110.0, "primavera", PRIMAVERA_N),
    _r("Washington_SW",      "USA",        46.7,-118.0, "inverno",   EUA_PNW),
    # Canadá
    _r("Saskatchewan",       "Canada",     51.0,-105.0, "primavera", PRIMAVERA_N),
    _r("Alberta",            "Canada",     52.0,-113.0, "primavera", PRIMAVERA_N),
    _r("Manitoba",           "Canada",     50.0, -98.5, "primavera", PRIMAVERA_N),
    # Austrália
    _r("AustraliaOcidental", "Australia", -31.0, 117.0, "inverno",   AUSTRALIA),
    _r("NovaGalesSul",       "Australia", -33.0, 147.0, "inverno",   AUSTRALIA),
    _r("AustraliaSul",       "Australia", -33.8, 138.6, "inverno",   AUSTRALIA),
    _r("Victoria",           "Australia", -36.5, 142.5, "inverno",   AUSTRALIA),
    # Argentina
    _r("BuenosAires",        "Argentina", -37.0, -60.0, "inverno",   ARGENTINA),
    _r("Cordoba",            "Argentina", -32.0, -64.0, "inverno",   ARGENTINA),
    _r("SantaFe",            "Argentina", -31.5, -61.5, "inverno",   ARGENTINA),
    # Índia (comparação: grande produtora, exportação quase nula, ban desde mai/2022)
    _r("Punjab",             "India",      30.9,  75.8, "inverno",   INDIA),
    _r("Haryana",            "India",      29.0,  76.5, "inverno",   INDIA),
    _r("UttarPradesh",       "India",      26.8,  80.9, "inverno",   INDIA),
    _r("MadhyaPradesh",      "India",      23.0,  77.5, "inverno",   INDIA),
    # China (comparação: maior produtora, importadora líquida)
    _r("Henan",              "China",      34.0, 113.5, "inverno",   CHINA),
    _r("Shandong",           "China",      36.6, 117.0, "inverno",   CHINA),
    _r("Hebei",              "China",      38.0, 114.5, "inverno",   CHINA),
    _r("Anhui_Jiangsu",      "China",      33.0, 117.0, "inverno",   CHINA),
]

# Nome do país no USDA PSD (Country_Name) -> nome usado aqui
PSD_PAISES = {
    "Russia": "Russia",
    "European Union": "EU",
    "Ukraine": "Ukraine",
    "Kazakhstan": "Kazakhstan",
    "United States": "USA",
    "Canada": "Canada",
    "Australia": "Australia",
    "Argentina": "Argentina",
    "India": "India",
    "China": "China",
    "Turkey": "Turkey",
}

PAISES_NOME_PT = {
    "Russia": "Rússia", "Ukraine": "Ucrânia", "Kazakhstan": "Cazaquistão", "EU": "União Europeia",
    "USA": "EUA", "Canada": "Canadá", "Australia": "Austrália", "Argentina": "Argentina",
    "India": "Índia", "China": "China", "Turkey": "Turquia",
}

"""derivbr: precificação de derivativos com convenções brasileiras (DU/252, curva pré, DI1, B3)."""
from .black_scholes import (black76, black_scholes, gbs, gregas_black76, gregas_black_scholes, gregas_gbs,
                            paridade_put_call, taxa_continua)
from .calendario import CalendarioBR, feriados_nacionais, pascoa
from .curva import CurvaPre, curva_sintetica, nelson_siegel
from .di1 import codigo_di1, dv01_di1, proximos_contratos, pu_di1, taxa_di1, vencimento_di1
from .idi import opcao_idi
from .superficie import SuperficieVol, superficie_sintetica
from .vol_implicita import vol_implicita, vol_implicita_detalhada

__version__ = "1.0.0"

__all__ = [
    "black_scholes", "black76", "gbs", "gregas_black_scholes", "gregas_black76", "gregas_gbs",
    "paridade_put_call", "taxa_continua", "CalendarioBR", "feriados_nacionais", "pascoa", "CurvaPre",
    "curva_sintetica", "nelson_siegel", "codigo_di1", "dv01_di1", "proximos_contratos", "pu_di1", "taxa_di1",
    "vencimento_di1", "opcao_idi", "SuperficieVol", "superficie_sintetica", "vol_implicita",
    "vol_implicita_detalhada",
]

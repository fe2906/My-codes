"""Curva de juros pré (DI x pré) na convenção brasileira: taxa exponencial base 252 dias úteis.

Um vértice (DU, taxa) corresponde ao fator de capitalização

    f(DU) = (1 + taxa)^(DU/252)      fator de desconto = 1 / f(DU)

Interpolação:

- ``flat_forward`` (padrão do mercado brasileiro, "exponencial 252"): ln f é linear em DU entre
  vértices, ou seja, a taxa a termo é constante entre dois vértices consecutivos:

      f(du) = f_i · (f_{i+1} / f_i)^((du - du_i) / (du_{i+1} - du_i))

  Antes do primeiro vértice vale a taxa do primeiro vértice (equivale a ligar f(0) = 1 a f(du_1)).
  Depois do último, a última taxa a termo é mantida.
- ``spline``: spline cúbica natural sobre as taxas em função de DU, com taxa constante fora dos
  vértices (o script R original extrapolava o polinômio, que diverge). É suave, mas as taxas a termo
  podem oscilar e até ficar negativas: serve como alternativa e comparação, não para marcação.

Taxas sempre em decimal (0,1365 = 13,65% a.a.).
"""
from __future__ import annotations

import numpy as np
from scipy.interpolate import CubicSpline

from .calendario import CalendarioBR
from .di1 import VALOR_FACE, vencimento_di1

METODOS = ("flat_forward", "spline")


def nelson_siegel(du, beta0, beta1, beta2, tau):
    """Taxa de Nelson-Siegel com prazo t = DU/252 (em anos) e ``tau`` em anos.

    r(t) = β0 + β1·(1 - e^{-t/τ})/(t/τ) + β2·[(1 - e^{-t/τ})/(t/τ) - e^{-t/τ}]

    β0 é a taxa longa, β0 + β1 a taxa curtíssima, β2 controla a "barriga".
    """
    x = np.maximum(np.asarray(du, dtype=float) / 252.0 / tau, 1e-12)
    carga = -np.expm1(-x) / x   # (1 - e^{-x})/x sem cancelamento para x pequeno
    return beta0 + beta1 * carga + beta2 * (carga - np.exp(-x))


def curva_sintetica(vertices_du=(1, 21, 42, 63, 126, 189, 252, 378, 504, 756, 1008, 1260, 1764, 2520),
                    beta0=0.115, beta1=0.025, beta2=-0.020, tau=1.5) -> tuple[np.ndarray, np.ndarray]:
    """Vértices de uma curva pré SINTÉTICA (Nelson-Siegel), para exemplos e testes sem dados de mercado."""
    du = np.asarray(vertices_du, dtype=float)
    return du, np.round(nelson_siegel(du, beta0, beta1, beta2, tau), 8)


class CurvaPre:
    """Curva pré interpolada. ``du`` e ``taxas`` são os vértices (DU > 0, estritamente crescentes).

    Com ``data_base`` e ``calendario`` também aceita datas (via ``*_em``).
    """

    def __init__(self, du, taxas, metodo: str = "flat_forward", data_base=None, calendario=None):
        du, taxas = np.asarray(du, dtype=float).ravel(), np.asarray(taxas, dtype=float).ravel()
        if du.size == 0 or du.size != taxas.size:
            raise ValueError("du e taxas precisam ter o mesmo tamanho (pelo menos 1 vértice)")
        if np.any(du <= 0) or np.any(np.diff(du) <= 0):
            raise ValueError("os DU dos vértices precisam ser positivos e estritamente crescentes")
        if np.any(taxas <= -1) or not np.all(np.isfinite(taxas)):
            raise ValueError("taxas inválidas (precisam ser finitas e maiores que -100%)")
        if metodo not in METODOS:
            raise ValueError(f"método desconhecido: {metodo} (use {METODOS})")
        if metodo == "spline" and du.size < 2:
            raise ValueError("spline precisa de pelo menos 2 vértices")
        self.du, self.taxas, self.metodo = du, taxas, metodo
        self.data_base, self.calendario = data_base, calendario
        # ln do fator nos vértices, com o ponto (0, 0) na frente
        self._du0 = np.r_[0.0, du]
        self._lnf0 = np.r_[0.0, du / 252.0 * np.log1p(taxas)]
        self._spline = CubicSpline(du, taxas, bc_type="natural") if metodo == "spline" else None

    def com_metodo(self, metodo: str) -> "CurvaPre":
        return CurvaPre(self.du, self.taxas, metodo, self.data_base, self.calendario)

    # ------------------------------------------------------------------ núcleo
    def _ln_fator(self, du: np.ndarray) -> np.ndarray:
        if np.any(du < 0):
            raise ValueError("prazo negativo")
        if self.metodo == "spline":
            taxa = self._spline(np.clip(du, self.du[0], self.du[-1]))
            return du / 252.0 * np.log1p(taxa)
        lnf = np.interp(du, self._du0, self._lnf0)
        # depois do último vértice: mantém a última taxa a termo
        inclinacao = (self._lnf0[-1] - self._lnf0[-2]) / (self._du0[-1] - self._du0[-2])
        alem = du > self._du0[-1]
        return np.where(alem, self._lnf0[-1] + inclinacao * (du - self._du0[-1]), lnf)

    @staticmethod
    def _saida(x, escalar):
        return float(x) if escalar else x

    # ------------------------------------------------------------------ por DU
    def fator(self, du):
        """Fator de capitalização (1 + taxa)^(DU/252)."""
        d = np.asarray(du, dtype=float)
        return self._saida(np.exp(self._ln_fator(d)), np.ndim(du) == 0)

    def fator_desconto(self, du):
        d = np.asarray(du, dtype=float)
        return self._saida(np.exp(-self._ln_fator(d)), np.ndim(du) == 0)

    def taxa(self, du):
        """Taxa à vista (exponencial 252) para o prazo ``du``. Em DU = 0 vale o limite (taxa curtíssima)."""
        d = np.asarray(du, dtype=float)
        if self.metodo == "spline":
            r = self._spline(np.clip(d, self.du[0], self.du[-1]))
        else:
            with np.errstate(divide="ignore", invalid="ignore"):
                r = np.expm1(self._ln_fator(d) * 252.0 / d)
            r = np.where(d == 0, self.taxas[0], r)
        return self._saida(r, np.ndim(du) == 0)

    def taxa_termo(self, du1, du2):
        """Taxa a termo (exponencial 252) entre ``du1`` e ``du2``: (f(du2)/f(du1))^(252/(du2-du1)) - 1."""
        a, b = np.asarray(du1, dtype=float), np.asarray(du2, dtype=float)
        if np.any(b <= a):
            raise ValueError("du2 precisa ser maior que du1")
        r = np.expm1((self._ln_fator(b) - self._ln_fator(a)) * 252.0 / (b - a))
        return self._saida(r, np.ndim(du1) == 0 and np.ndim(du2) == 0)

    def taxa_continua(self, du):
        """Taxa contínua equivalente ln(1 + taxa), a usar no Black-Scholes com T = DU/252."""
        return self._saida(np.log1p(np.asarray(self.taxa(du))), np.ndim(du) == 0)

    def pu_di1(self, du, valor_face: float = VALOR_FACE):
        """PU teórico de um DI1 com ``du`` dias úteis até o vencimento."""
        return self._saida(valor_face * np.asarray(self.fator_desconto(du)), np.ndim(du) == 0)

    # ------------------------------------------------------------------ por data
    def du_ate(self, datas):
        if self.data_base is None or self.calendario is None:
            raise ValueError("defina data_base e calendario para usar datas")
        return self.calendario.dias_uteis(self.data_base, datas)

    def taxa_em(self, datas):
        return self.taxa(self.du_ate(datas))

    def fator_desconto_em(self, datas):
        return self.fator_desconto(self.du_ate(datas))

    # ------------------------------------------------------------------ construtores
    @classmethod
    def de_di1(cls, data_base, codigos, taxas, calendario: CalendarioBR | None = None,
               taxa_curta: float | None = None, metodo: str = "flat_forward") -> "CurvaPre":
        """Monta a curva a partir de taxas de contratos DI1 (ex.: {"F27": 0.1350, ...}).

        ``taxa_curta`` (opcional) entra como vértice de 1 DU (ex.: a taxa DI do dia).
        """
        cal = calendario or CalendarioBR()
        venc = [vencimento_di1(c, cal) for c in codigos]
        du = np.asarray(cal.dias_uteis(data_base, venc), dtype=float)
        tx = np.asarray(taxas, dtype=float)
        if np.any(du <= 0):
            raise ValueError("há contrato vencido ou vencendo na data-base")
        if taxa_curta is not None and du.min() > 1:
            du, tx = np.r_[1.0, du], np.r_[taxa_curta, tx]
        ordem = np.argsort(du)
        return cls(du[ordem], tx[ordem], metodo, data_base, cal)

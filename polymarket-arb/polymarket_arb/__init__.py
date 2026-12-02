"""Scanner de arbitragem e valor (fair-value) em mercados Polymarket.

Read-only: ingere dados públicos (Gamma + CLOB), detecta oportunidades e
gera um relatório com as melhores. NÃO envia ordens.

Dois trilhos, mantidos separados no relatório por terem perfis de risco distintos:

* Engine A — arbitragem estrutural (risk-free): inconsistências de preço
  precificadas contra o order book real (não o mid).
* Engine B — fair value / valor: estimativa independente de probabilidade
  (mercado sharp externo ou agente de pesquisa) comparada ao preço de mercado.
"""

__version__ = "0.0.1"

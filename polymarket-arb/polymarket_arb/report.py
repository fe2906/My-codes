"""Gerador de relatório Top-N em Markdown.

Mantém arbitragem (risk-free) e fair value (com risco de modelo) em seções
distintas, e um Top-N geral ranqueado por lucro esperado em USDC.
"""

from __future__ import annotations

from polymarket_arb.config import DEFAULT_SETTINGS, Settings
from polymarket_arb.engines.structural import NearMiss
from polymarket_arb.models import Opportunity, OppType

_TYPE_LABEL = {
    OppType.BINARY_UNDERPRICED: "Arb binária (YES+NO<$1)",
    OppType.NEGRISK_PARTITION: "Arb partição negRisk",
    OppType.FAIR_VALUE: "Valor (fair value)",
}


def _fmt_usd(x: float | None) -> str:
    return f"${x:,.2f}" if x is not None else "—"


def _fmt_pct(x: float | None) -> str:
    return f"{x * 100:,.1f}%" if x is not None else "—"


def _opp_block(idx: int, opp: Opportunity) -> str:
    lines: list[str] = []
    lines.append(f"### {idx}. {opp.title}")
    lines.append("")
    lines.append(f"- **Tipo:** {_TYPE_LABEL.get(opp.type, opp.type.value)}")
    lines.append(f"- **Lucro esperado:** {_fmt_usd(opp.expected_profit_usd)}")
    lines.append(f"- **Capital necessário:** {_fmt_usd(opp.capital_required)}")

    if opp.type == OppType.FAIR_VALUE:
        lines.append(
            f"- **Edge:** {_fmt_pct(opp.edge)} "
            f"(modelo {_fmt_pct(opp.model_prob)} vs mercado {_fmt_pct(opp.market_prob)})"
        )
        lines.append(f"- **Confiança:** {_fmt_pct(opp.confidence)}")
    else:
        lines.append(f"- **Payout garantido:** {_fmt_usd(opp.guaranteed_payout)}")
        lines.append(
            f"- **ROI:** {_fmt_pct(opp.roi)}  |  "
            f"**ROI anualizado:** {_fmt_pct(opp.annualized_roi)}"
        )

    if opp.days_to_resolution is not None:
        lines.append(f"- **Dias p/ resolução:** {opp.days_to_resolution:.0f}")

    lines.append("- **Pernas:**")
    for leg in opp.legs:
        lines.append(
            f"    - {leg.side} `{leg.shares:,.0f}` @ {leg.vwap:.3f} "
            f"({_fmt_usd(leg.cost)}) — {leg.market_question}"
        )

    if opp.sources:
        lines.append("- **Fontes:** " + "; ".join(opp.sources))
    if opp.notes:
        lines.append(f"- **Análise:** {opp.notes}")
    if opp.risks:
        lines.append("- **Riscos:**")
        for r in opp.risks:
            lines.append(f"    - {r}")
    lines.append("")
    return "\n".join(lines)


def build_report(
    ranked: list[Opportunity],
    *,
    generated_at: str,
    n_markets_scanned: int,
    settings: Settings = DEFAULT_SETTINGS,
    near: list[NearMiss] | None = None,
) -> str:
    top = ranked[: settings.top_n]
    arbs = [o for o in top if o.type != OppType.FAIR_VALUE]
    values = [o for o in top if o.type == OppType.FAIR_VALUE]

    out: list[str] = []
    out.append(f"# Polymarket — Top {settings.top_n} oportunidades")
    out.append("")
    out.append(f"*Gerado em {generated_at} · {n_markets_scanned} mercados analisados · read-only*")
    out.append("")
    out.append(
        "> **Leia o rótulo de cada oportunidade.** Arbitragem é lucro travado "
        "(risco de oráculo/liquidez). Fair value é lucro **esperado** — carrega "
        "risco de modelo e pode dar prejuízo. Preços já refletem a profundidade "
        "real do book no momento do scan; janelas de arb fecham rápido."
    )
    out.append("")
    out.append("## Top geral (por lucro esperado em USDC)")
    out.append("")
    if not top:
        out.append("_Nenhuma oportunidade acima dos limiares configurados neste scan._")
        out.append("")
    else:
        out.append("| # | Tipo | Mercado | Lucro esp. | Capital | Edge/ROI |")
        out.append("|---|------|---------|-----------:|--------:|---------:|")
        for i, opp in enumerate(top, 1):
            metric = _fmt_pct(opp.edge) if opp.type == OppType.FAIR_VALUE else _fmt_pct(opp.roi)
            title = opp.title if len(opp.title) <= 60 else opp.title[:57] + "..."
            out.append(
                f"| {i} | {_TYPE_LABEL.get(opp.type, '')} | {title} | "
                f"{_fmt_usd(opp.expected_profit_usd)} | "
                f"{_fmt_usd(opp.capital_required)} | {metric} |"
            )
        out.append("")

    if arbs:
        out.append("## Arbitragem estrutural (risk-free)")
        out.append("")
        for i, opp in enumerate(arbs, 1):
            out.append(_opp_block(i, opp))

    if values:
        out.append("## Valor / fair value (risco de modelo)")
        out.append("")
        for i, opp in enumerate(values, 1):
            out.append(_opp_block(i, opp))

    if near:
        out.append("## Diagnóstico — mercados mais próximos de arbitragem")
        out.append("")
        out.append(
            "_Soma dos melhores asks (YES+NO ou Σ YES). `gap` < 0 seria arbitragem; "
            "positivo é quão longe ficou — onde o book está mais apertado._"
        )
        out.append("")
        out.append("| Tipo | Mercado/Evento | Soma asks | Gap | Pernas |")
        out.append("|------|----------------|----------:|----:|-------:|")
        for nm in near:
            title = nm.title if len(nm.title) <= 55 else nm.title[:52] + "..."
            out.append(
                f"| {nm.kind} | {title} | {nm.total:.4f} | "
                f"{nm.gap * 100:+.2f}pp | {nm.n_legs} |"
            )
        out.append("")

    return "\n".join(out)

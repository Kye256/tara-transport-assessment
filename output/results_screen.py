"""What the results screen shows after an appraisal: the key figures, the charts and the equity card."""

from typing import Any, Optional

import dash_bootstrap_components as dbc
from dash import dcc, html


def metric_card(title: str, value: str, color: str = "primary") -> html.Div:
    """Build a small metric display using TARA CSS classes."""
    css_class = {
        "success": "positive",
        "danger": "negative",
        "warning": "warning",
        "info": "info",
        "primary": "",
    }.get(color, "")
    return html.Div([
        html.Div(title, className="tara-metric-label"),
        html.Div(value, className=f"tara-metric-value {css_class}"),
    ], className="tara-metric")


def verdict_badge(cba_results: dict) -> html.Div:
    """Whether the project is worth its cost, in capitals."""
    if cba_results["summary"]["economically_viable"]:
        return html.Div("ECONOMICALLY VIABLE", className="tara-verdict viable")
    return html.Div("NOT ECONOMICALLY VIABLE", className="tara-verdict not-viable")


def key_figures(cba_results: dict) -> html.Div:
    """NPV, EIRR, BCR and FYRR, each coloured by whether it passes its test."""
    s = cba_results["summary"]
    passes_rate = (s["eirr_pct"] or 0) > cba_results["discount_rate"] * 100
    return html.Div([
        metric_card("NPV (Net Present Value)", f"${cba_results['npv']:,.0f}", "success" if cba_results["npv"] > 0 else "danger"),
        metric_card("EIRR (Economic Internal Rate of Return)", f"{s['eirr_pct']}%", "success" if passes_rate else "warning"),
        metric_card("BCR (Benefit-Cost Ratio)", f"{cba_results['bcr']:.2f}", "success" if cba_results["bcr"] > 1 else "danger"),
        metric_card("FYRR (First Year Rate of Return)", f"{s['fyrr_pct']}%", "info"),
    ], className="metric-cards-row")


def _chart(figure: Any) -> html.Div:
    return html.Div(dcc.Graph(figure=figure, config={"displayModeBar": False}), className="chart-container")


def result_charts(cba_results: dict, cba_inputs: dict, condition_data: Optional[dict],
                  road_data: Optional[dict]) -> Any:
    """The appraisal's charts. One that cannot be drawn is replaced by the reason."""
    from output.charts import create_cashflow_chart, create_traffic_growth_chart, create_waterfall_chart

    try:
        charts = [_chart(create(cba_results)) for create in
                  (create_waterfall_chart, create_cashflow_chart, create_traffic_growth_chart)]
    except Exception as e:
        return dbc.Alert(f"The charts could not be drawn: {e}", color="danger")
    try:
        charts.append(_deterioration_chart(cba_results, cba_inputs, condition_data, road_data))
    except Exception as e:
        charts.append(dbc.Alert(f"No deterioration forecast: {e}", color="danger"))
    return html.Div(charts)


def _deterioration_chart(cba_results: dict, cba_inputs: dict, condition_data: Optional[dict],
                         road_data: Optional[dict]) -> Any:
    """The roughness forecast. Its summary and wording are added to cba_results for the PDF report."""
    from engine.deterioration import (
        create_deterioration_chart, get_deterioration_summary,
        generate_narrative as deterioration_narrative_fn, SURFACE_MAP,
    )
    # Extract IRI and surface from condition data
    det_iri = None
    det_surface = None
    if condition_data:
        det_iri = condition_data.get("iri") or condition_data.get("overall_iri_estimate")
        if isinstance(det_iri, dict):
            det_iri = det_iri.get("mid") or det_iri.get("max")
        raw_surface = condition_data.get("surface_type", "")
        if isinstance(raw_surface, str):
            det_surface = SURFACE_MAP.get(raw_surface.lower())

    if det_surface is None or not isinstance(det_iri, (int, float)):
        return dbc.Alert(
            "No deterioration forecast: the road's roughness or surface type is not known.", color="info")

    road_name = ""
    if road_data:
        road_name = road_data.get("name") or road_data.get("road_name") or "Road"
    det_fig = create_deterioration_chart(
        iri_current=float(det_iri),
        surface_type=det_surface,
        adt=float(cba_inputs["base_adt"]),
        analysis_period=cba_inputs["analysis_period"],
        construction_years=cba_inputs["construction_years"],
        base_year=cba_inputs["base_year"],
        road_name=road_name,
        new_road=cba_results["new_road"],
    )
    # Store summary and narrative in cba_results for PDF report
    det_summary = get_deterioration_summary(
        iri_current=float(det_iri),
        surface_type=det_surface,
        adt=float(cba_inputs["base_adt"]),
        analysis_period=cba_inputs["analysis_period"],
        construction_years=cba_inputs["construction_years"],
        road_name=road_name,
        road_length_km=cba_inputs["road_length_km"],
        new_road=cba_results["new_road"],
    )
    cba_results["deterioration_summary"] = det_summary
    cba_results["deterioration_narrative"] = deterioration_narrative_fn(det_summary)
    return _chart(det_fig)


def equity_card(equity_results: dict) -> dbc.Card:
    """The equity score with its two parts."""
    eq_score = equity_results.get("overall_score", 0)
    if eq_score <= 25:
        eq_label = "Critical \u2014 this corridor urgently needs investment"
    elif eq_score <= 50:
        eq_label = "High need \u2014 significant infrastructure gaps"
    elif eq_score <= 75:
        eq_label = "Moderate \u2014 some gaps remain"
    else:
        eq_label = "Well-served \u2014 meets most user needs"

    equity_children = [
        html.H6("Equity Assessment"),
        html.Small(
            "Population-based equity metrics are deferred pending a verified Uganda population methodology.",
            className="text-muted d-block mb-2",
        ),
    ]

    # Row 1: Composite score bar
    equity_children.extend([
        dbc.Progress(
            value=eq_score,
            label=f"{eq_score}/100",
            color="success" if eq_score >= 60 else "warning",
            className="mb-1", style={"height": "24px"},
        ),
        html.Small(eq_label, className="text-muted d-block mb-2"),
    ])

    # Row 2: Sub-index breakdown
    def _idx_color(v):
        if v >= 70:
            return "#2d5f4a"
        elif v < 40:
            return "#a83a2f"
        return "#9a6b2f"

    indices = [
        ("Accessibility", equity_results.get("accessibility_index", 0), "70%"),
        ("Facility Access", equity_results.get("facility_access_index", 0), "30%"),
    ]
    idx_rows = []
    for name, val, weight in indices:
        idx_rows.append(html.Div([
            html.Span(name, style={"flex": "1", "fontSize": "0.8rem"}),
            html.Span(f"{val}/100", style={
                "fontFamily": "'DM Mono', monospace", "fontWeight": "600",
                "color": _idx_color(val), "fontSize": "0.8rem", "width": "55px",
                "textAlign": "right",
            }),
            html.Span(weight, style={
                "fontSize": "0.72rem", "color": "#999", "width": "30px",
                "textAlign": "right",
            }),
        ], style={"display": "flex", "alignItems": "center", "gap": "6px", "padding": "2px 0"}))

    equity_children.append(html.Div(idx_rows, style={
        "borderTop": "1px solid #dee2e6", "paddingTop": "6px",
    }))

    return dbc.Card(dbc.CardBody(equity_children), className="mb-3")

"""
TARA: Transport Appraisal & Risk Analysis
Main Dash Application — 7-step wizard with persistent map.

"From road data to investment decision — in minutes, not months."
"""

import json
import os
import copy
from datetime import datetime
from typing import Optional

from dotenv import load_dotenv

import dash
from dash import html, dcc, Input, Output, State, callback, no_update, ctx, ALL, ClientsideFunction
import dash_bootstrap_components as dbc
import dash_leaflet as dl

load_dotenv()

from config.parameters import (
    EOCK,
    ANALYSIS_PERIOD,
    BASE_YEAR,
    DEFAULT_TRAFFIC_GROWTH_RATE,
    DEFAULT_CONSTRUCTION_YEARS,
    VEHICLE_CLASSES,
    VEHICLE_CLASS_LABELS,
    CONSTRUCTION_COST_BENCHMARKS,
    MAINTENANCE_COSTS,
    SENSITIVITY_VARIABLES,
)
from engine.inputs import (
    appraisal_inputs, describe_old_road_upkeep, known_road_length_km, surface_from_record, voc_without_project,
)
from engine.traffic import describe_congestion
from video.datasets import scan_datasets

# Pre-scan video datasets at startup
_DATASETS = scan_datasets()
_DATASETS_BY_VALUE = {d["value"]: d for d in _DATASETS}

# ============================================================
# App Setup
# ============================================================

GOOGLE_FONTS_URL = (
    "https://fonts.googleapis.com/css2?"
    "family=Source+Sans+3:wght@400;600;700&"
    "family=DM+Mono:wght@400;500&"
    "family=Libre+Franklin:wght@600;700&"
    "display=swap"
)

app = dash.Dash(
    __name__,
    external_stylesheets=[dbc.themes.FLATLY, GOOGLE_FONTS_URL],
    suppress_callback_exceptions=True,
    title="TARA — Transport Assessment & Road Appraisal",
)
server = app.server
server.config["MAX_CONTENT_LENGTH"] = 64 * 1024 * 1024  # the page's own data reaches a few MB; refuse far more

STEP_LABELS = [
    "Road",
    "Video",
    "Traffic",
    "Costs",
    "Results",
    "Risk",
    "Report",
]
STEP_TOOLTIPS = [
    "Select Road",
    "Video Analysis",
    "Traffic Data",
    "Project Costs",
    "Economic Results",
    "Risk Analysis",
    "Final Report",
]

# Default Uganda traffic split
DEFAULT_SPLIT = {"Cars": 0.55, "Buses_LGV": 0.25, "HGV": 0.15, "Semi_Trailers": 0.05}
DEFAULT_ADT = 3000

# Basemap: OSM standard tiles, or CARTO Voyager when TARA_CARTO_KEY is set
from config.parameters import TILE_MAX_ZOOM, basemap_tiles
TILE_URL, TILE_ATTR, TILE_SOURCE = basemap_tiles()
print(
    "Basemap: CARTO Voyager (TARA_CARTO_KEY set)" if TILE_SOURCE == "carto"
    else "Basemap: OpenStreetMap standard tiles (set TARA_CARTO_KEY to use CARTO)"
)


# ============================================================
# Helpers
# ============================================================

def _metric_card(title: str, value: str, color: str = "primary") -> html.Div:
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


def _make_serializable(obj):
    """Make an object JSON-serializable for dcc.Store."""
    if obj is None:
        return None
    try:
        json.dumps(obj)
        return obj
    except (TypeError, ValueError):
        return json.loads(json.dumps(obj, default=str))


# ============================================================
# Step Indicator
# ============================================================

def make_step_indicator(active_step: int = 1) -> html.Div:
    """Build a step bar with numbered circles and short labels (1-7)."""
    items = []
    for i, label in enumerate(STEP_LABELS, 1):
        if i < active_step:
            icon_cls = "step-icon completed"
            item_cls = "step-item completed"
        elif i == active_step:
            icon_cls = "step-icon active"
            item_cls = "step-item active"
        else:
            icon_cls = "step-icon future"
            item_cls = "step-item"

        tooltip = STEP_TOOLTIPS[i - 1] if i <= len(STEP_TOOLTIPS) else label
        items.append(
            html.Div([
                html.Div(str(i), className=icon_cls),
                html.Div(label, className="step-label"),
            ], className=item_cls, title=tooltip)
        )

    return html.Div(items, className="tara-step-bar")


# ============================================================
# Step Content Builders
# ============================================================

def _build_road_dropdown_options() -> list[dict]:
    """Pre-load road dropdown options from local database."""
    from skills.road_database import list_all_roads
    return [{"label": r["label"], "value": r["id"]} for r in list_all_roads()]


def build_step1():
    return html.Div([
        # Tagline
        html.Div([
            html.Div("Drive any road.", className="tara-tagline"),
            html.Div("Get a complete investment appraisal.", className="tara-tagline"),
        ], style={"marginBottom": "0"}),
        # Feature icons
        html.Div([
            html.Div([
                html.Div("\U0001f3a5", className="feature-circle"),
                html.Div("Video Analysis", className="feature-label"),
                html.Div("AI assesses every frame", className="feature-desc"),
            ], className="feature-item"),
            html.Div([
                html.Div("\U0001f4ca", className="feature-circle"),
                html.Div("Economic Returns", className="feature-label"),
                html.Div("NPV, BCR, EIRR, FYRR", className="feature-desc"),
            ], className="feature-item"),
            html.Div([
                html.Div("\U0001f465", className="feature-circle"),
                html.Div("Equity Impact", className="feature-label"),
                html.Div("People-centred appraisal", className="feature-desc"),
            ], className="feature-item"),
        ], className="feature-row"),
        # Road selector
        html.Div([
            dbc.Label("SELECT A ROAD"),
            dcc.Dropdown(
                id="road-select-dropdown",
                options=_build_road_dropdown_options(),
                placeholder="Type to search roads...",
                searchable=True,
                className="mb-2",
            ),
            dcc.Loading(type="circle", children=html.Div(id="road-search-result")),
            html.Div(
                dbc.Button("Begin Analysis \u2192", id="begin-analysis-btn",
                           className="tara-btn-amber mt-3", size="lg",
                           style={"width": "100%"}),
                id="begin-analysis-wrapper",
                style={"display": "none"},
            ),
        ]),
        # Or: dataset entry point
        html.Div("\u2014 or \u2014", style={"textAlign": "center", "color": "#8a8578",
            "fontSize": "12px", "margin": "16px 0"}),
        html.Div([
            html.Div("Start from dashcam footage", style={"fontSize": "13px",
                "color": "#5c5950", "marginBottom": "8px"}),
            dcc.Dropdown(
                id="landing-dataset-dropdown",
                options=[{"label": d["label"], "value": d["value"]} for d in _DATASETS],
                placeholder="Select a video dataset...",
            ),
        ]),
    ])


def build_step2():
    return dbc.Card(dbc.CardBody([
        html.H5("Analyse Road Condition", className="tara-heading"),
        html.P("Run video + GPS analysis to assess road condition, or enter details manually.", className="text-muted"),
        # --- Video Analysis (primary) ---
        dbc.Row([
            dbc.Col([
                dcc.Dropdown(
                    id="video-preset-dropdown",
                    options=[{"label": d["label"], "value": d["value"]} for d in _DATASETS],
                    placeholder="Select a preset dataset...",
                    className="mb-2",
                ),
            ], md=5),
            dbc.Col([
                dcc.Dropdown(
                    id="frame-interval-dropdown",
                    options=[
                        {"label": "Rapid (50m)", "value": 50},
                        {"label": "Standard (25m)", "value": 25},
                        {"label": "Detailed (10m)", "value": 10},
                    ],
                    value=25,
                    clearable=False,
                    style={"fontSize": "13px"},
                ),
            ], md=3),
            dbc.Col([
                dbc.Button("Run Video Analysis", id="run-video-btn",
                           className="tara-btn-amber", size="sm", disabled=True),
                html.Small("~5 min for a typical survey", className="tara-helper-text d-block mt-1"),
            ], md=4),
        ], className="mb-2"),
        # Hidden path inputs (populated by preset dropdown, read by callbacks)
        dbc.Input(id="video-path-input", type="hidden"),
        dbc.Input(id="gpx-path-input", type="hidden"),
        # Hidden upload components (preserve IDs for other callbacks)
        dcc.Upload(id="dashcam-video-upload", style={"display": "none"}),
        dcc.Upload(id="gpx-upload", style={"display": "none"}),
        html.Div(id="video-upload-status", className="mb-2"),
        html.Div(id="video-cache-status", className="mb-2"),
        html.Div([
            dbc.Button("Re-analyse (uses API credits)", id="reanalyse-video-btn",
                       color="outline-danger", size="sm", style={"display": "none"}),
            dcc.ConfirmDialog(
                id="reanalyse-confirm",
                message="Re-analysing will use approximately $10-15 in API credits. "
                        "The previous cached results will be replaced. Continue?",
            ),
        ]),
        dcc.Store(id="force-reanalyse-store", data=False),
        html.Div(id="video-pipeline-result"),
        # Pipeline progress with rotating quotes (minimum version — no polling)
        html.Div(id="pipeline-progress-container", children=[
            html.Div([
                html.Div(className="progress-bar-pulsing"),
            ], style={
                "width": "100%", "height": "4px", "background": "#e8e5de",
                "borderRadius": "2px", "marginBottom": "12px", "overflow": "hidden",
            }),
            html.Div("Analysing road condition\u2026", id="pipeline-progress-message", style={
                "fontFamily": "'DM Mono', monospace", "fontSize": "12px",
                "color": "#2c2a26", "marginBottom": "12px",
            }),
            html.Div(id="pipeline-progress-quote", style={
                "fontSize": "12px", "color": "#8a8578", "fontStyle": "italic",
                "lineHeight": "1.5", "borderTop": "1px solid #e8e5de",
                "paddingTop": "12px", "minHeight": "40px",
            }),
        ], style={"display": "none"}),
        html.Hr(),
        # --- Manual Condition Entry (collapsed) ---
        html.Div(
            html.A("Or enter condition manually \u25be", id="manual-condition-toggle",
                   href="#", className="tara-manual-toggle"),
        ),
        dbc.Collapse(
            html.Div([
                dbc.Row([
                    dbc.Col([
                        dbc.Label("Surface Type"),
                        dbc.Select(
                            id="surface-type-select",
                            options=[
                                {"label": "Asphalt", "value": "asphalt"},
                                {"label": "Gravel", "value": "gravel"},
                                {"label": "Earth/Dirt", "value": "earth"},
                                {"label": "Concrete", "value": "concrete"},
                                {"label": "Compacted", "value": "compacted"},
                            ],
                            placeholder="Choose the surface",
                        ),
                    ], md=6),
                    dbc.Col([
                        dbc.Label("Condition Rating"),
                        dbc.Select(
                            id="condition-rating-select",
                            options=[
                                {"label": "Good (IRI 2-4)", "value": "good"},
                                {"label": "Fair (IRI 4-8)", "value": "fair"},
                                {"label": "Poor (IRI 8-14)", "value": "poor"},
                                {"label": "Very Poor (IRI 14+)", "value": "very_poor"},
                            ],
                            placeholder="Choose the condition",
                        ),
                    ], md=6),
                ], className="mb-3"),
                dbc.Row([
                    dbc.Col([
                        dbc.Label("IRI (m/km) \u2014 optional override"),
                        html.Small("International Roughness Index: lower is smoother", className="tara-helper-text"),
                        dbc.Input(id="iri-input", type="number", placeholder="e.g. 10",
                                  min=1, max=30, step=0.5),
                    ], md=6),
                ], className="mb-3"),
            ]),
            id="manual-condition-collapse",
            is_open=False,
        ),
    ]), className="mb-3")


def build_step3():
    # Build vehicle class breakdown as an HTML table
    header = html.Thead(html.Tr([
        html.Th("Class"),
        html.Th("Share %"),
        html.Th("Vehicles per day"),
    ]))

    rows = []
    for vc in VEHICLE_CLASSES:
        label = VEHICLE_CLASS_LABELS[vc]
        pct = DEFAULT_SPLIT[vc]
        rows.append(html.Tr([
            html.Td(label),
            html.Td(
                dbc.Input(id={"type": "traffic-pct", "vc": vc}, type="number",
                          value=round(pct * 100, 1), min=0, max=100, step=0.1, size="sm"),
            ),
            html.Td(id={"type": "class-traffic", "vc": vc}, className="mono"),
        ]))

    return dbc.Card(dbc.CardBody([
        html.Div(id="video-success-banner-step3"),
        html.H5("Traffic", className="tara-heading"),
        html.P("Enter the total average daily traffic (ADT) and each vehicle class's share of it.", className="text-muted"),
        dbc.Row([
            dbc.Col([
                dbc.Label("Total ADT (Average Daily Traffic)"),
                html.Small("Vehicles per day in both directions", className="tara-helper-text"),
                dbc.Input(id="total-adt-input", type="number",
                          value=DEFAULT_ADT, min=100, step=100),
            ], md=6),
            dbc.Col([
                dbc.Label("Growth Rate (% p.a.)"),
                dbc.Input(id="growth-rate-input", type="number",
                          value=round(DEFAULT_TRAFFIC_GROWTH_RATE * 100, 1),
                          min=0, max=15, step=0.1),
            ], md=6),
        ], className="mb-3"),
        html.Table([header, html.Tbody(rows)], className="tara-table"),
        html.Div(id="traffic-warnings"),
    ]), className="mb-3")


def build_step4():
    return dbc.Card(dbc.CardBody([
        html.Div(id="video-success-banner-step4"),
        html.H5("Costs", className="tara-heading"),
        html.P("Enter project costs and timing.", className="text-muted"),
        dbc.Row([
            dbc.Col([
                dbc.Label("Total Construction Cost (USD)"),
                dbc.Input(id="total-cost-input", type="number",
                          value=5_000_000, min=100_000, step=100_000),
            ], md=6),
            dbc.Col([
                dbc.Label("Cost per km (auto-calculated)"),
                html.Div(id="cost-per-km-display", className="form-control-plaintext"),
            ], md=6),
        ], className="mb-3"),
        dbc.Row([
            dbc.Col([
                dbc.Label("Construction Period (years)"),
                dbc.Input(id="construction-years-input", type="number",
                          value=DEFAULT_CONSTRUCTION_YEARS, min=1, max=10, step=1),
            ], md=6),
            dbc.Col([
                dbc.Label("Discount Rate (%)"),
                html.Small("Rate used to convert future costs and benefits to present value", className="tara-helper-text"),
                dbc.Input(id="discount-rate-input", type="number",
                          value=round(EOCK * 100, 1), min=1, max=25, step=0.5),
            ], md=6),
        ], className="mb-3"),
        dbc.Row([
            dbc.Col([
                dbc.Label("Analysis Period (years)"),
                dbc.Input(id="analysis-period-input", type="number",
                          value=ANALYSIS_PERIOD, min=10, max=40, step=1),
            ], md=6),
            dbc.Col([
                dbc.Label("Base Year"),
                dbc.Input(id="base-year-input", type="number",
                          value=BASE_YEAR, min=2020, max=2035, step=1),
            ], md=6),
        ], className="mb-3"),
        html.H6("The old road if nothing is built", className="tara-heading"),
        html.P("The project saves this money, so a big repair here makes the project look better. "
               "Enter one only if it is really expected, such as regravelling or an overlay. "
               "Leave the repair empty if there is none.", className="text-muted"),
        dbc.Row([
            dbc.Col([
                dbc.Label("Routine upkeep (USD per km a year)"),
                dbc.Input(id="old-road-routine-input", type="number",
                          value=MAINTENANCE_COSTS["without_project"]["routine_annual"], min=0, step=10),
            ], md=6),
            dbc.Col([
                dbc.Label("Big repair (USD per km)"),
                dbc.Input(id="old-road-repair-input", type="number", min=0, step=1000, placeholder="None"),
            ], md=6),
            dbc.Col([
                dbc.Label("Year of the repair"),
                dbc.Input(id="old-road-repair-year-input", type="number", min=2020, max=2085, step=1,
                          placeholder="2031"),
            ], md=6),
            dbc.Col([
                dbc.Label("Repeated every (years)"),
                dbc.Input(id="old-road-repair-every-input", type="number", min=1, max=40, step=1, placeholder="Once only"),
            ], md=6),
        ], className="mb-3"),
        html.Div(id="cost-warnings"),
        html.Div(id="video-cost-breakdown"),
    ]), className="mb-3")


def build_step5():
    return dbc.Card(dbc.CardBody([
        html.H5("Results", className="tara-heading"),
        html.P("Run the economic cost-benefit analysis to determine whether this road investment is justified.", className="text-muted"),
        dbc.Button("Run Economic Analysis", id="run-cba-btn", className="tara-btn-amber mb-3",
                    size="lg"),
        dcc.Loading(type="default", children=html.Div(id="cba-results-area")),
        html.Hr(),
        html.Div(id="equity-summary-box"),
        html.Div(id="equity-section-table"),
        html.Div(id="equity-narrative-panel"),
    ]), className="mb-3")


def build_step6():
    return dbc.Card(dbc.CardBody([
        html.H5("Sensitivity Analysis", className="tara-heading"),
        html.P("Adjust parameters and see how results change.", className="text-muted"),
        html.Div(id="sensitivity-controls"),
        dcc.Loading(type="default", children=html.Div(id="sensitivity-results-area")),
        html.Hr(),
        dbc.Button("AI Interpretation", id="ai-interpret-btn", color="outline-info",
                    size="sm", className="mb-2"),
        dcc.Loading(type="circle", children=html.Div(id="ai-narrative")),
    ]), className="mb-3")


def build_step7():
    return dbc.Card(dbc.CardBody([
        html.H5("Report", className="tara-heading"),
        html.P("Generate and download the appraisal report.", className="text-muted"),
        html.Div(id="report-preview"),
        html.Div([
            dbc.Button("Generate PDF Report", id="gen-pdf-btn",
                        className="tara-btn-primary me-2"),
            dbc.Button("Export CSV Data", id="gen-csv-btn",
                        className="tara-btn-secondary"),
        ], className="mb-3"),
        dcc.Loading(type="circle", children=html.Div(id="report-result-area")),
        dcc.Download(id="download-pdf"),
        dcc.Download(id="download-csv"),
        html.Div(id="report-summary"),
    ]), className="mb-3")


# Pre-build all steps so component IDs exist in the layout
ALL_STEPS = {
    1: build_step1(),
    2: build_step2(),
    3: build_step3(),
    4: build_step4(),
    5: build_step5(),
    6: build_step6(),
    7: build_step7(),
}


# ============================================================
# Main Layout
# ============================================================

app.layout = html.Div([
    # Stores
    dcc.Store(id="current-step-store", data=1),
    dcc.Store(id="road-data-store", data=None),
    dcc.Store(id="facilities-data-store", data=None),
    dcc.Store(id="condition-store", data=None),
    dcc.Store(id="traffic-store", data=None),
    dcc.Store(id="cost-store", data=None),
    dcc.Store(id="results-store", data=None),
    dcc.Store(id="sensitivity-store", data=None),
    dcc.Store(id="population-store", data=None),
    dcc.Store(id="equity-store", data=None),
    dcc.Store(id="cba-inputs-store", data=None),
    dcc.Store(id="ai-narrative-store", data=None),
    dcc.Store(id="map-bounds-store", data=None),
    dcc.Store(id="video-condition-store", data=None),
    dcc.Store(id="video-success-store", data=None),

    # Header
    html.Div([
        html.Div([
            html.Span("TARA", className="tara-wordmark"),
            html.Span("Transport Appraisal & Risk Analysis", className="tara-subtitle d-none d-md-inline"),
        ]),
        html.Span("Built with Claude", className="tara-badge d-none d-md-inline"),
    ], className="tara-header"),

    # Two-panel layout
    html.Div([
        # Left: Wizard
        html.Div([
            html.Div(id="step-indicator"),
            # All steps are rendered but hidden via display style
            *[
                html.Div(step, id=f"step-panel-{i}", style={"display": "block" if i == 1 else "none"})
                for i, step in ALL_STEPS.items()
            ],
            # Nav buttons
            html.Div([
                dbc.Button("\u2190 Back", id="back-btn", color="secondary",
                           outline=True, size="sm"),
                dbc.Button("Next \u2192", id="next-btn", color="primary",
                           size="sm"),
            ], id="nav-buttons-container", className="tara-nav-buttons"),
        ], className="tara-left-panel"),

        # Right: Map + Results
        html.Div([
            html.Div(
                dl.Map(
                    id="main-map",
                    children=[dl.TileLayer(url=TILE_URL, attribution=TILE_ATTR, maxZoom=TILE_MAX_ZOOM)],
                    center=[0.35, 32.58],
                    zoom=10,
                    style={"height": "50vh", "width": "100%", "minHeight": "300px"},
                ),
                className="tara-map-container",
            ),
            html.Div(id="right-panel-results"),
        ], className="tara-right-panel"),
    ], className="tara-layout"),

    # Footer
    html.Div(
        "TARA \u2014 Built for the Anthropic Claude Code Hackathon | Feb 2026",
        className="tara-footer",
    ),
])


# ============================================================
# Clientside Callback: AI Typing Animation
# ============================================================

app.clientside_callback(
    ClientsideFunction(namespace="tara", function_name="typeText"),
    Output("ai-narrative", "children", allow_duplicate=True),
    Input("ai-narrative-store", "data"),
    prevent_initial_call=True,
)

# Clientside Callback: Show progress container with rotating quotes when video button clicked
app.clientside_callback(
    ClientsideFunction(namespace="tara", function_name="startProgress"),
    Output("run-video-btn", "className"),
    Input("run-video-btn", "n_clicks"),
    prevent_initial_call=True,
)

# Clientside Callback: Hide progress container when pipeline result appears
app.clientside_callback(
    """
    function(children) {
        if (children && children !== '') {
            var tara = window.dash_clientside.tara;
            if (tara && tara.stopProgress) tara.stopProgress();
        }
        return window.dash_clientside.no_update;
    }
    """,
    Output("pipeline-progress-message", "style"),
    Input("video-pipeline-result", "children"),
    prevent_initial_call=True,
)

# Clientside Callback: Map fitBounds
# dash-leaflet's `bounds` prop doesn't reliably trigger Leaflet's fitBounds().
# We use a store + clientside callback to invoke it via JS.
app.clientside_callback(
    ClientsideFunction(namespace="tara", function_name="fitBounds"),
    Output("main-map", "bounds"),
    Input("map-bounds-store", "data"),
    prevent_initial_call=True,
)


# ============================================================
# Callbacks
# ============================================================

# --- Step Navigation ---

@callback(
    Output("current-step-store", "data"),
    Input("back-btn", "n_clicks"),
    Input("next-btn", "n_clicks"),
    State("current-step-store", "data"),
    prevent_initial_call=True,
)
def navigate_steps(back_clicks, next_clicks, current_step):
    trigger = ctx.triggered_id
    if trigger == "back-btn" and current_step > 1:
        return current_step - 1
    elif trigger == "next-btn" and current_step < 7:
        return current_step + 1
    return no_update


@callback(
    Output("step-indicator", "children"),
    Output("step-indicator", "style"),
    Output("back-btn", "disabled"),
    Output("back-btn", "style"),
    Output("next-btn", "style"),
    *[Output(f"step-panel-{i}", "style") for i in range(1, 8)],
    Input("current-step-store", "data"),
)
def update_step_display(current_step):
    indicator = make_step_indicator(current_step)
    back_disabled = current_step <= 1
    styles = [
        {"display": "block"} if i == current_step else {"display": "none"}
        for i in range(1, 8)
    ]
    # Hide step bar and nav buttons on step 1 (landing state)
    if current_step == 1:
        indicator_style = {"display": "none"}
        back_style = {"display": "none"}
        next_style = {"display": "none"}
    else:
        indicator_style = {"display": "flex"}
        back_style = {}
        next_style = {}
    return indicator, indicator_style, back_disabled, back_style, next_style, *styles


# --- Step 1: Begin Analysis button visibility ---

@callback(
    Output("begin-analysis-wrapper", "style"),
    Input("road-data-store", "data"),
    prevent_initial_call=True,
)
def show_begin_analysis_btn(road_data):
    """Show the Begin Analysis button once a road is selected."""
    if road_data and road_data.get("found"):
        return {"display": "block"}
    return {"display": "none"}


@callback(
    Output("current-step-store", "data", allow_duplicate=True),
    Input("begin-analysis-btn", "n_clicks"),
    prevent_initial_call=True,
)
def begin_analysis_click(n_clicks):
    """Advance to Step 2 when Begin Analysis is clicked."""
    if n_clicks:
        return 2
    return no_update


# --- Step 1: Landing dataset dropdown → advance to step 2 ---

@callback(
    Output("current-step-store", "data", allow_duplicate=True),
    Output("video-preset-dropdown", "value"),
    Input("landing-dataset-dropdown", "value"),
    prevent_initial_call=True,
)
def landing_dataset_select(dataset_value):
    """When a dataset is selected on landing, advance to Step 2 with it pre-selected."""
    if dataset_value:
        return 2, dataset_value
    return no_update, no_update


# --- Step 2: Manual condition collapse toggle ---

@callback(
    Output("manual-condition-collapse", "is_open"),
    Input("manual-condition-toggle", "n_clicks"),
    State("manual-condition-collapse", "is_open"),
    prevent_initial_call=True,
)
def toggle_manual_condition(n_clicks, is_open):
    """Toggle the manual condition entry collapse."""
    if n_clicks:
        return not is_open
    return no_update


# --- Step 1: Road Selection ---

@callback(
    Output("road-search-result", "children"),
    Output("road-data-store", "data"),
    Output("facilities-data-store", "data"),
    Output("main-map", "children"),
    Output("main-map", "center"),
    Output("main-map", "zoom"),
    Output("map-bounds-store", "data"),
    Input("road-select-dropdown", "value"),
    prevent_initial_call=True,
)
def select_road(road_id):
    if not road_id:
        return (no_update,) * 7

    from skills.road_database import get_road_by_id
    from output.maps import create_road_map

    road_record = get_road_by_id(road_id)
    if not road_record:
        return (
            dbc.Alert("Road not found in database.", color="danger"),
            None, None, no_update, no_update, no_update, no_update,
        )

    # Convert road_database format → road_data format expected by rest of app
    surface_types = [s.strip() for s in (road_record["surface"] or "unknown").split(",")]
    road_data = {
        "road_name": road_record["name"],
        "name": road_record["name"],
        "found": True,
        "source": "local_database",
        "total_length_km": road_record["length_km"],
        "segment_count": road_record["segment_count"],
        "center": road_record["center"],
        "bbox": road_record["bbox"],
        "attributes": {
            "surface_types": surface_types,
            "highway_types": [road_record["highway_class"]],
            "avg_width_m": None,
            "lanes": [road_record["lanes"]] if road_record["lanes"] else [],
            "names_found": [road_record["name"]],
        },
        "segments": _build_segments_from_geometries(road_record),
        "coordinates_all": road_record["coordinates"],
    }

    # Load facilities from local data. A missing or unreadable data file stops
    # here with a visible error; it is never replaced by an empty facility list.
    from skills.osm_facilities import find_facilities, calculate_distances_to_road
    try:
        facilities_data = find_facilities(road_data["bbox"], buffer_km=3.0)
    except (FileNotFoundError, ValueError) as e:
        return (
            dbc.Alert(f"Facility data unavailable: {e}", color="danger"),
            None, None, no_update, no_update, no_update, no_update,
        )
    for cat, items in facilities_data["facilities"].items():
        if items and road_data.get("coordinates_all"):
            facilities_data["facilities"][cat] = calculate_distances_to_road(
                items, road_data["coordinates_all"]
            )

    map_result = create_road_map(road_data, facilities_data)

    # Road info as HTML table
    info_rows = [
        html.Tr([html.Td("Length"), html.Td(f"{road_data['total_length_km']} km")]),
    ]
    if road_record.get("road_ref"):
        info_rows.append(html.Tr([html.Td("Road Ref"), html.Td(road_record["road_ref"])]))
    if road_record.get("unra_class"):
        info_rows.append(html.Tr([html.Td("UNRA Class"), html.Td(road_record["unra_class"])]))
    else:
        info_rows.append(html.Tr([html.Td("Road Class"), html.Td(road_record["highway_class"].replace("_", " ").title())]))
    info_rows.append(html.Tr([html.Td("Surface"), html.Td(road_record["surface"] or "unknown")]))
    if road_record.get("unra_station"):
        info_rows.append(html.Tr([html.Td("Station"), html.Td(road_record["unra_station"])]))
    if road_record.get("segment_count", 0) > 1:
        info_rows.append(html.Tr([html.Td("Segments"), html.Td(f"{road_data['segment_count']}")]))
    # Enriched data rows (shown when enrichment pipeline has been run)
    if road_record.get("surface_predicted"):
        info_rows.append(html.Tr([html.Td("Predicted Surface"), html.Td(road_record["surface_predicted"])]))
    if road_record.get("pop_5km") is not None:
        info_rows.append(html.Tr([html.Td("Population (5km)"), html.Td(f"{road_record['pop_5km']:,}")]))
    if road_record.get("urban_pct") is not None:
        label = "Urban" if road_record["urban_pct"] > 50 else "Rural"
        info_rows.append(html.Tr([html.Td("Urban/Rural"), html.Td(f"{label} ({road_record['urban_pct']:.0f}% urban)")]))
    if road_record.get("feeder_road_km") is not None:
        info_rows.append(html.Tr([html.Td("Feeder Roads (5km)"), html.Td(f"{road_record['feeder_road_km']:,.0f} km")]))
    info_table = html.Table([html.Tbody(info_rows)], className="tara-road-info")

    result_ui = html.Div([
        dbc.Alert(
            html.Strong(f"Selected: {road_record['name']}"),
            color="success", className="py-2",
        ),
        info_table,
    ])

    return (
        result_ui,
        _make_serializable(road_data),
        _make_serializable(facilities_data),
        map_result["children"],
        map_result["center"],
        map_result["zoom"],
        map_result.get("bounds"),
    )


def _extract_segment_coords(geom: dict) -> list[tuple[float, float]]:
    """Extract (lat, lon) coords from a single GeoJSON geometry."""
    coords = []
    if geom.get("type") == "LineString":
        for lon, lat, *_ in geom.get("coordinates", []):
            coords.append((lat, lon))
    elif geom.get("type") == "MultiLineString":
        for line in geom.get("coordinates", []):
            for lon, lat, *_ in line:
                coords.append((lat, lon))
    return coords


def _haversine_pair(c1: tuple, c2: tuple) -> float:
    """Haversine distance between two (lat, lon) tuples in km."""
    import math
    R = 6371
    dlat = math.radians(c2[0] - c1[0])
    dlon = math.radians(c2[1] - c1[1])
    a = (math.sin(dlat / 2) ** 2 +
         math.cos(math.radians(c1[0])) * math.cos(math.radians(c2[0])) *
         math.sin(dlon / 2) ** 2)
    return R * 2 * math.asin(math.sqrt(a))


def _build_segments_from_geometries(road_record: dict) -> list[dict]:
    """Convert road_database geometries list into segments for create_road_map."""
    segments = []
    for i, geom in enumerate(road_record.get("geometries", [])):
        coords = _extract_segment_coords(geom)
        length = sum(
            _haversine_pair(coords[j], coords[j + 1])
            for j in range(len(coords) - 1)
        ) if len(coords) > 1 else 0.0
        osm_ids = road_record.get("osm_ids", [])
        segments.append({
            "osm_id": osm_ids[i] if i < len(osm_ids) else road_record.get("id", ""),
            "name": road_record["name"],
            "highway_type": road_record.get("unra_class_raw") or road_record["highway_class"],
            "surface": road_record["surface"] or "unknown",
            "width": road_record.get("width") or "N/A",
            "lanes": road_record.get("lanes") or "N/A",
            "road_ref": road_record.get("road_ref", ""),
            "coordinates": coords,
            "geometry": geom,
            "length_km": round(length, 3),
        })
    return segments


# --- Step 2: Pre-fill surface from the road record ---

@callback(
    Output("surface-type-select", "value"),
    Input("road-data-store", "data"),
    prevent_initial_call=True,
)
def prefill_surface(road_data):
    """The surface in the road record, or nothing when the record does not say which it is."""
    return surface_from_record(((road_data or {}).get("attributes") or {}).get("surface_types"))


# --- Step 2: Manual Condition Entry ---

IRI_DEFAULTS = {"good": 3.0, "fair": 6.0, "poor": 11.0, "very_poor": 16.0}


@callback(
    Output("condition-store", "data", allow_duplicate=True),
    Input("surface-type-select", "value"),
    Input("condition-rating-select", "value"),
    Input("iri-input", "value"),
    prevent_initial_call=True,
)
def store_manual_condition(surface_type, condition_rating, iri_override):
    """Store manual condition selections into condition-store, or nothing until both are chosen."""
    if not surface_type or condition_rating not in IRI_DEFAULTS:
        return None
    iri = float(iri_override) if iri_override else IRI_DEFAULTS[condition_rating]
    return {
        "source": "manual",
        "surface_type": surface_type,
        "condition_rating": condition_rating,
        "iri": iri,
        "overall_condition": _iri_to_score(iri),
    }


def _iri_to_score(iri: float) -> int:
    """Convert IRI (m/km) to a 0-100 condition score (higher = better)."""
    if iri <= 2:
        return 95
    elif iri <= 4:
        return 80
    elif iri <= 8:
        return 60
    elif iri <= 14:
        return 35
    else:
        return 15


# --- Step 2: Preset dropdown → path inputs ---

@callback(
    Output("video-path-input", "value"),
    Output("gpx-path-input", "value"),
    Input("video-preset-dropdown", "value"),
    prevent_initial_call=True,
)
def populate_preset_paths(preset):
    """Populate path inputs from preset dataset selection."""
    ds = _DATASETS_BY_VALUE.get(preset)
    if ds:
        return ds["clips_dir"], ds["gpx_path"]
    return "", ""


# --- Step 2: Video Pipeline Upload Status ---

@callback(
    Output("video-upload-status", "children"),
    Output("run-video-btn", "disabled"),
    Input("video-path-input", "value"),
    Input("gpx-path-input", "value"),
    prevent_initial_call=True,
)
def update_video_upload_status(video_path, gpx_path):
    """Name the chosen survey's files and enable the run button, only for a survey that was scanned at start."""
    if not _is_known_dataset(video_path, gpx_path):
        return html.Div(), True
    clips = [f for f in os.listdir(video_path) if f.lower().endswith((".mp4", ".avi", ".mov"))]
    return html.Div([
        html.Small(f"Video path: {len(clips)} clips in {os.path.basename(video_path)}/", className="text-success me-3"),
        html.Small(f"GPX path: {os.path.basename(gpx_path)}", className="text-success"),
    ]), False


# --- Step 2: Cache status ---

def _is_known_dataset(video_path: str | None, gpx_path: str | None) -> bool:
    """True when both paths belong to one scanned dataset. The page cannot point the app at any other file."""
    return any((d["clips_dir"], d["gpx_path"]) == (video_path, gpx_path) for d in _DATASETS)


def _check_cache_status(video_path: str, gpx_path: str) -> dict:
    """Check cache status for a dataset. Returns info dict."""
    from video.video_pipeline import _get_cache_path
    try:
        cache_path = _get_cache_path(video_path, gpx_path, 25)
        if not os.path.exists(cache_path):
            return {"exists": False}
        with open(cache_path) as f:
            data = json.load(f)
        meta = data.get("metadata", {})
        frames = data.get("frames", [])
        features = data.get("geojson", {}).get("features", [])
        # Check if equity data is present in frames
        has_equity = False
        for frame in frames[:5]:
            ap = frame.get("assessment", {}).get("activity_profile")
            if ap and ap.get("land_use") not in (None, "unknown", ""):
                has_equity = True
                break
        return {
            "exists": True,
            "timestamp": meta.get("timestamp", ""),
            "frames": meta.get("frames_sent_to_vision", len(frames)),
            "sections": len(features),
            "has_equity": has_equity,
            "distance_km": meta.get("total_distance_km", 0),
        }
    except Exception:
        return {"exists": False}


@callback(
    Output("video-cache-status", "children"),
    Output("reanalyse-video-btn", "style"),
    Input("video-path-input", "value"),
    Input("gpx-path-input", "value"),
    prevent_initial_call=True,
)
def show_cache_status(video_path, gpx_path):
    """Show cache status when dataset paths are set."""
    if not _is_known_dataset(video_path, gpx_path):
        return html.Div(), {"display": "none"}

    info = _check_cache_status(video_path.strip(), gpx_path.strip())
    if not info["exists"]:
        # Show nothing if no cache — user just clicks Run
        return html.Div(), {"display": "none"}

    # Format timestamp
    ts = info["timestamp"]
    if ts:
        try:
            from datetime import datetime as _dt
            dt = _dt.fromisoformat(ts)
            ts_display = dt.strftime("%d %b %Y")
        except Exception:
            ts_display = ts[:10]
    else:
        ts_display = "unknown"

    status = html.Div([
        html.Small([
            html.Span("\u2713 ", style={"color": "#2d5f4a", "fontWeight": "bold"}),
            f"Previous results available \u00b7 Analysed {ts_display}",
        ], style={"color": "#5c5950"}),
    ], style={
        "background": "#eaf2ee", "border": "1px solid #c8ddd0",
        "borderRadius": "4px", "padding": "6px 12px", "marginTop": "4px",
    })

    return status, {"display": "inline-block"}


# --- Step 2: Re-analyse confirmation flow ---

@callback(
    Output("reanalyse-confirm", "displayed"),
    Input("reanalyse-video-btn", "n_clicks"),
    prevent_initial_call=True,
)
def trigger_reanalyse_confirm(n_clicks):
    """Show confirmation dialog when re-analyse button clicked."""
    return True


@callback(
    Output("force-reanalyse-store", "data"),
    Input("reanalyse-confirm", "submit_n_clicks"),
    prevent_initial_call=True,
)
def confirm_reanalyse(submit_n_clicks):
    """Set force-reanalyse flag when user confirms."""
    if submit_n_clicks:
        return True
    raise dash.exceptions.PreventUpdate


# --- Step 2: Video Pipeline ---

@callback(
    Output("video-pipeline-result", "children"),
    Output("condition-store", "data", allow_duplicate=True),
    Output("video-condition-store", "data"),
    Output("main-map", "children", allow_duplicate=True),
    Output("map-bounds-store", "data", allow_duplicate=True),
    Output("current-step-store", "data", allow_duplicate=True),
    Output("video-success-store", "data"),
    Input("run-video-btn", "n_clicks"),
    Input("force-reanalyse-store", "data"),
    State("video-path-input", "value"),
    State("gpx-path-input", "value"),
    State("frame-interval-dropdown", "value"),
    State("road-data-store", "data"),
    State("main-map", "children"),
    prevent_initial_call=True,
)
def run_video_pipeline(n_clicks, force_reanalyse, video_path_input, gpx_path_input,
                       frame_interval_meters, road_data, current_map_children):
    """Run the full video + GPS analysis pipeline using local file paths."""
    trigger = ctx.triggered_id
    if trigger == "force-reanalyse-store" and not force_reanalyse:
        raise dash.exceptions.PreventUpdate
    if trigger == "run-video-btn" and not n_clicks:
        raise dash.exceptions.PreventUpdate

    video_path, gpx_path = video_path_input, gpx_path_input
    if not _is_known_dataset(video_path, gpx_path):
        return (
            dbc.Alert("Choose a survey from the list.", color="warning"),
            no_update, no_update, no_update, no_update, no_update, no_update,
        )

    try:
        # Delete cache if re-analyse was requested
        use_cache = True
        if trigger == "force-reanalyse-store" and force_reanalyse:
            from video.video_pipeline import _get_cache_path
            try:
                cache_path = _get_cache_path(video_path, gpx_path, frame_interval_meters or 25)
                if os.path.exists(cache_path):
                    os.remove(cache_path)
                    print(f"  Cache deleted for re-analysis: {cache_path}")
            except Exception as e:
                print(f"  Warning: Could not delete cache: {e}")
            use_cache = False

        from video.video_pipeline import run_pipeline
        result = run_pipeline(
            video_path=video_path,
            gpx_path=gpx_path,
            frame_interval_meters=frame_interval_meters or 25,
            use_mock=False,
            use_cache=use_cache,
        )

        # Handle pipeline error responses (size guards, memory errors, etc.)
        if result.get("error"):
            error_msg = result.get("message", "Unknown pipeline error")
            warnings = result.get("warnings", [])
            alert_children = [html.Strong("Pipeline Error: "), error_msg]
            if warnings:
                alert_children.append(html.Br())
                alert_children.append(html.Small("; ".join(warnings)))
            return (
                dbc.Alert(alert_children, color="danger"),
                no_update, no_update, no_update, no_update, no_update, no_update,
            )

        summary = result["summary"]
        geojson = result["geojson"]
        narrative = result.get("narrative", "")
        equity_narrative = result.get("equity_narrative", "")
        metadata = result.get("metadata", {})
        panel_data = result.get("panel_data", {})

        # --- Build result UI ---
        distress_list = summary.get("distress_types_found", [])
        distress_str = ", ".join(d.replace("_", " ").title() for d in distress_list) if distress_list else "None"

        # Condition bar — horizontal stacked bar from panel_data percentages
        cond_pcts = panel_data.get("condition_percentages", {})
        bar_colors = {"good": "#2d5f4a", "fair": "#9a6b2f", "poor": "#c4652a", "bad": "#a83a2f"}
        bar_segments = []
        for cond in ["good", "fair", "poor", "bad"]:
            pct = cond_pcts.get(cond, 0)
            if pct > 0:
                bar_segments.append(html.Div(
                    f"{pct}%",
                    style={
                        "width": f"{pct}%", "background": bar_colors[cond],
                        "color": "white", "textAlign": "center",
                        "fontSize": "0.7rem", "fontWeight": "600",
                        "padding": "2px 0", "display": "inline-block",
                    },
                ))
        condition_bar = html.Div(
            bar_segments,
            style={"display": "flex", "borderRadius": "3px", "overflow": "hidden",
                   "height": "22px", "marginBottom": "8px"},
        ) if bar_segments else html.Div()

        result_ui = html.Div([
            dbc.Alert([
                html.Strong("Video Analysis Complete"),
                html.Br(),
                html.Small(
                    f"{metadata.get('total_distance_km', '?')} km analysed in "
                    f"{metadata.get('processing_time_seconds', '?')}s"
                ),
            ], color="success", className="py-2"),
            dbc.Alert([html.Div(w) for w in result["warnings"]], color="warning", className="py-2")
            if result.get("warnings") else None,
            html.Div([
                _metric_card("Avg IRI", f"{summary.get('average_iri', '?')} m/km", "info"),
                _metric_card("Surface", summary.get("dominant_surface", "?").title(), "primary"),
                _metric_card("Condition", summary.get("dominant_condition", "?").title(),
                             "success" if summary.get("dominant_condition") == "good" else "warning"),
                _metric_card("Frames", str(summary.get("total_frames_assessed", 0)), "primary"),
            ], className="tara-metric-row"),
            condition_bar,
            html.Small(f"Distress: {distress_str}", className="text-muted d-block mb-2"),
            dbc.Card(dbc.CardBody([
                html.H6("Condition Narrative"),
                html.P(narrative, style={"fontSize": "0.85rem", "whiteSpace": "pre-line"}),
            ]), className="mb-2") if narrative else html.Div(),
        ])

        # --- Bridge to condition-store format ---
        # No defaults here: a missing value must stop the hand-off, not become gravel / poor / IRI 11.
        missing = [k for k in ("average_iri", "dominant_surface", "dominant_condition")
                   if summary.get(k) in (None, "", "unknown")]
        if missing:
            return (
                dbc.Alert([
                    html.Strong("Condition result incomplete: "),
                    f"the video analysis returned no value for {', '.join(missing)}. "
                    "Nothing was passed to the appraisal. Enter the condition manually or rerun the analysis.",
                ], color="danger"),
                no_update, no_update, no_update, no_update, no_update, no_update,
            )
        avg_iri = summary["average_iri"]

        # Build report-ready sections from geojson features + interventions
        intervention_sections = result.get("interventions", {}).get("sections", [])
        interv_by_idx = {s.get("section_index", i): s for i, s in enumerate(intervention_sections)}
        report_sections = []
        for feat in geojson.get("features", []):
            props = feat.get("properties", {})
            idx = props.get("section_index", 0)
            interv_sec = interv_by_idx.get(idx, {})
            interv = interv_sec.get("intervention", {})
            report_sections.append({
                "section_index": idx,
                "surface_type": props.get("surface_type", "unknown"),
                "condition_class": props.get("condition_class", "unknown"),
                "iri": props.get("avg_iri", 0),
                "intervention_name": interv.get("name", "N/A"),
                "intervention_code": interv.get("code", "N/A"),
                "length_km": props.get("length_km", 0),
            })

        condition_data = {
            "source": "video_pipeline",
            "surface_type": summary["dominant_surface"],
            "condition_rating": summary["dominant_condition"],
            "iri": avg_iri,
            "overall_condition": _iri_to_score(avg_iri),
            "defects": distress_list,
            "drainage_condition": "unknown",
            "sections": report_sections,
        }

        # --- Build map layer ---
        from output.maps import build_condition_layer
        condition_markers = build_condition_layer(geojson)

        # Preserve existing map children and append condition markers
        map_children = list(current_map_children) if current_map_children else [
            dl.TileLayer(url=TILE_URL, attribution=TILE_ATTR, maxZoom=TILE_MAX_ZOOM)
        ]
        map_children.extend(condition_markers)

        # Add a simple legend
        legend_html = html.Div([
            html.Div("Condition:", style={"fontWeight": "bold", "fontSize": "0.75rem"}),
            html.Div([
                html.Span("\u25cf", style={"color": "#2d5f4a"}), " Good ",
                html.Span("\u25cf", style={"color": "#9a6b2f"}), " Fair ",
                html.Span("\u25cf", style={"color": "#c4652a"}), " Poor ",
                html.Span("\u25cf", style={"color": "#a83a2f"}), " Bad",
            ], style={"fontSize": "0.7rem"}),
        ], style={
            "position": "absolute", "bottom": "10px", "right": "10px",
            "background": "rgba(255,255,255,0.9)", "padding": "6px 10px",
            "borderRadius": "4px", "zIndex": "1000", "border": "1px solid #ccc",
        })
        map_children.append(legend_html)

        # Calculate bounds from condition sections (LineString or Point)
        bounds = None
        features = geojson.get("features", [])
        if features:
            all_lats, all_lons = [], []
            for feat in features:
                geom = feat["geometry"]
                if geom["type"] == "LineString":
                    for coord in geom["coordinates"]:
                        all_lons.append(coord[0])
                        all_lats.append(coord[1])
                elif geom["type"] == "Point":
                    all_lons.append(geom["coordinates"][0])
                    all_lats.append(geom["coordinates"][1])
            if all_lats:
                bounds = [
                    [min(all_lats) - 0.005, min(all_lons) - 0.005],
                    [max(all_lats) + 0.005, max(all_lons) + 0.005],
                ]

        return (
            result_ui,
            condition_data,
            _make_serializable({
                "summary": summary, "geojson": geojson, "panel_data": panel_data,
                "interventions": result.get("interventions", {}),
                "equity_narrative": equity_narrative,
                "narrative": narrative,
                "metadata": result.get("metadata", {}),
            }),
            map_children,
            bounds,
            3,     # Auto-advance to Step 3 (Traffic)
            True,  # video-success-store
        )

    except Exception as e:
        import traceback
        traceback.print_exc()
        return (
            dbc.Alert(f"Video pipeline error: {str(e)}", color="danger"),
            no_update, no_update, no_update, no_update, no_update, no_update,
        )


# --- Navigation Gating ---

@callback(
    Output("next-btn", "disabled"),
    Input("current-step-store", "data"),
    Input("road-data-store", "data"),
    Input("condition-store", "data"),
    Input("total-adt-input", "value"),
    Input("total-cost-input", "value"),
    Input("results-store", "data"),
)
def gate_next_button(current_step, road_data, condition_data, adt, cost, results):
    """Whether Next is off. Only this sets it: with two, the slower answer won and could open a step too early."""
    if current_step == 1:
        return True  # Always disabled on step 1 (use Begin Analysis)
    elif current_step == 2:
        return not (condition_data and condition_data.get("source"))
    elif current_step == 3:
        return not (adt and adt > 0)
    elif current_step == 4:
        return not (cost and cost > 0)
    elif current_step == 5:
        return not results
    return current_step >= 7  # nothing after the report


# --- Steps 3-4: Video success banners ---

@callback(
    Output("video-success-banner-step3", "children"),
    Output("video-success-banner-step4", "children"),
    Input("video-success-store", "data"),
    prevent_initial_call=True,
)
def show_video_success_banners(success):
    """Show green banners on Steps 3 and 4 after successful video analysis."""
    if success:
        banner = dbc.Alert(
            "Road condition analysed successfully. Review and adjust the values below.",
            color="success", className="py-2 mb-2",
        )
        return banner, banner
    return html.Div(), html.Div()


# --- Step 4: Cost per km ---

@callback(
    Output("cost-per-km-display", "children"),
    Input("total-cost-input", "value"),
    Input("road-data-store", "data"),
    Input("video-condition-store", "data"),
)
def update_cost_per_km(total_cost, road_data, video_data):
    length = known_road_length_km(road_data, video_data)
    if total_cost and length:
        return html.Span(f"${total_cost / length:,.0f}/km", className="tara-metric-value positive",
                         style={"fontSize": "0.9rem"})
    return html.Span("\u2014")


# --- Step 4: Auto-populate cost from video pipeline ---

@callback(
    Output("total-cost-input", "value"),
    Input("video-condition-store", "data"),
    prevent_initial_call=True,
)
def auto_populate_costs(video_data):
    """Auto-fill construction cost from video pipeline interventions."""
    if not video_data or "interventions" not in video_data:
        raise dash.exceptions.PreventUpdate
    interventions = video_data["interventions"]
    route_summary = interventions.get("route_summary", {})
    total_cost = route_summary.get("total_cost")
    if total_cost and total_cost > 0:
        return round(total_cost)
    raise dash.exceptions.PreventUpdate


# --- Step 4: Video cost breakdown table ---

@callback(
    Output("video-cost-breakdown", "children"),
    Input("video-condition-store", "data"),
    Input("current-step-store", "data"),
    prevent_initial_call=True,
)
def show_video_cost_breakdown(video_data, current_step):
    """Show per-section cost breakdown from video pipeline in Step 4."""
    if current_step != 4 or not video_data or "interventions" not in video_data:
        return html.Div()
    interventions = video_data["interventions"]
    sections = interventions.get("sections", [])
    route_summary = interventions.get("route_summary", {})
    if not sections:
        return html.Div()

    # Get per-section IRI from GeoJSON features (1:1 with intervention sections)
    geojson_features = video_data.get("geojson", {}).get("features", [])

    header = html.Thead(html.Tr([
        html.Th("Section"), html.Th("Length"), html.Th("Surface"),
        html.Th("Condition"), html.Th("IRI"), html.Th("Intervention"),
        html.Th("Cost", style={"textAlign": "right"}),
    ]))
    rows = []
    for i, sec in enumerate(sections, 1):
        length_km = sec.get("length_km", 0)
        intervention = sec.get("intervention", {})
        # Get per-section IRI from matching GeoJSON feature
        feat_props = geojson_features[i - 1]["properties"] if i - 1 < len(geojson_features) else {}
        iri = feat_props.get("avg_iri", 0)
        rows.append(html.Tr([
            html.Td(f"{i}"),
            html.Td(f"{length_km:.1f} km", style={"fontFamily": "DM Mono"}),
            html.Td(sec.get("surface", "?").replace("_", " ").title()),
            html.Td(sec.get("condition", "?").title()),
            html.Td(f"{iri:.1f}", style={"fontFamily": "DM Mono"}),
            html.Td(intervention.get("name", "?")),
            html.Td(f"${intervention.get('section_cost', 0):,.0f}",
                     style={"textAlign": "right", "fontFamily": "DM Mono"}),
        ]))

    total_cost = route_summary.get("total_cost", 0)
    total_km = route_summary.get("total_length_km", 0)
    cost_per_km = total_cost / total_km if total_km > 0 else 0
    footer = html.Tr([
        html.Td("Total", style={"fontWeight": "bold"}),
        html.Td(f"{total_km:.1f} km", style={"fontWeight": "bold", "fontFamily": "DM Mono"}),
        html.Td(""), html.Td(""), html.Td(""), html.Td(""),
        html.Td(f"${total_cost:,.0f}", style={"fontWeight": "bold", "textAlign": "right", "fontFamily": "DM Mono"}),
    ])

    return html.Div([
        html.Hr(),
        html.H6("Video Pipeline Cost Estimate", className="tara-heading",
                 style={"fontSize": "0.85rem"}),
        html.Table([header, html.Tbody(rows), html.Tfoot([footer])],
                   className="tara-table"),
        html.Small(f"Average: ${cost_per_km:,.0f}/km", className="text-muted",
                   style={"fontFamily": "DM Mono"}),
        html.Small("Costs based on Uganda-calibrated intervention rates (UNRA 2024)",
                   className="text-muted d-block", style={"fontSize": "0.75rem"}),
    ], className="mt-2")


# --- Input Validation Warnings ---

@callback(
    Output("traffic-warnings", "children"),
    Input("total-adt-input", "value"),
)
def validate_traffic(adt):
    """Show warnings for unusual traffic values."""
    if not adt:
        return html.Div()
    warnings = []
    if adt > 50000:
        warnings.append("Traffic seems very high (>50,000 ADT) \u2014 please verify.")
    elif adt < 10:
        warnings.append("Traffic seems very low (<10 ADT) \u2014 please verify.")
    if not warnings:
        return html.Div()
    return html.Div([
        dbc.Alert(w, color="warning", className="py-1 mb-1", style={"fontSize": "0.85rem"})
        for w in warnings
    ])


@callback(
    Output("cost-warnings", "children"),
    Input("total-cost-input", "value"),
    Input("discount-rate-input", "value"),
    Input("analysis-period-input", "value"),
    State("road-data-store", "data"),
    State("video-condition-store", "data"),
)
def validate_costs(total_cost, discount_rate_pct, analysis_period, road_data, video_data):
    """Show warnings for unusual cost/parameter values."""
    warnings = []
    length = known_road_length_km(road_data, video_data)
    if total_cost and length:
        cost_per_km = total_cost / length
        if cost_per_km < 50000:
            warnings.append(f"Cost per km (${cost_per_km:,.0f}) seems very low for Uganda.")
        elif cost_per_km > 2000000:
            warnings.append(f"Cost per km (${cost_per_km:,.0f}) seems very high for Uganda.")
    if discount_rate_pct is not None:
        if discount_rate_pct < 6:
            warnings.append("Discount rate below 6% is unusually low.")
        elif discount_rate_pct > 18:
            warnings.append("Discount rate above 18% is unusually high.")
    if analysis_period is not None:
        if analysis_period > 30:
            warnings.append("Analysis period over 30 years may reduce reliability.")
        elif analysis_period < 10:
            warnings.append("Analysis period under 10 years is unusually short.")
    if not warnings:
        return html.Div()
    return html.Div([
        dbc.Alert(w, color="warning", className="py-1 mb-1", style={"fontSize": "0.85rem"})
        for w in warnings
    ])


# --- Step 3: Vehicles per day by class ---

@callback(
    Output({"type": "class-traffic", "vc": ALL}, "children"),
    Input("total-adt-input", "value"),
    Input({"type": "traffic-pct", "vc": ALL}, "value"),
)
def show_class_traffic(adt: float | None, shares: list[float | None]) -> list[str]:
    """Vehicles per day in each class, from the total and the shares scaled to 100 % as in the appraisal."""
    total = sum(share or 0 for share in shares)
    if not adt or not total:
        return ["\u2013"] * len(shares)
    return [f"{adt * (share or 0) / total:,.0f}" for share in shares]


# --- Step 5: Clear results that no longer match the inputs ---

@callback(
    Output("results-store", "data", allow_duplicate=True),
    Output("sensitivity-store", "data", allow_duplicate=True),
    Output("equity-store", "data", allow_duplicate=True),
    Output("cba-inputs-store", "data", allow_duplicate=True),
    Output("sensitivity-results-area", "children", allow_duplicate=True),
    Output("cba-results-area", "children", allow_duplicate=True),
    Output("right-panel-results", "children", allow_duplicate=True),
    Output("ai-narrative", "children", allow_duplicate=True),
    Input("road-data-store", "data"),
    Input("facilities-data-store", "data"),
    Input("condition-store", "data"),
    Input("video-condition-store", "data"),
    Input("total-adt-input", "value"),
    Input("growth-rate-input", "value"),
    Input({"type": "traffic-pct", "vc": ALL}, "value"),
    Input("total-cost-input", "value"),
    Input("construction-years-input", "value"),
    Input("discount-rate-input", "value"),
    Input("analysis-period-input", "value"),
    Input("base-year-input", "value"),
    Input("old-road-routine-input", "value"),
    Input("old-road-repair-input", "value"),
    Input("old-road-repair-year-input", "value"),
    Input("old-road-repair-every-input", "value"),
    prevent_initial_call=True,
)
def clear_old_results(*_changed: object) -> tuple:
    """Remove every result when an input changes, so a report never mixes old results with new inputs."""
    ask = dbc.Alert("Run the economic analysis to see results for these inputs.", color="info")
    return None, None, None, None, None, ask, None, None


# --- Step 5: Run CBA ---

@callback(
    Output("cba-results-area", "children"),
    Output("results-store", "data"),
    Output("right-panel-results", "children", allow_duplicate=True),
    Output("cba-inputs-store", "data"),
    Output("population-store", "data"),
    Output("equity-store", "data"),
    Input("run-cba-btn", "n_clicks"),
    State("road-data-store", "data"),
    State("facilities-data-store", "data"),
    State("condition-store", "data"),
    State("total-adt-input", "value"),
    State("growth-rate-input", "value"),
    State({"type": "traffic-pct", "vc": ALL}, "value"),
    State("total-cost-input", "value"),
    State("construction-years-input", "value"),
    State("discount-rate-input", "value"),
    State("analysis-period-input", "value"),
    State("base-year-input", "value"),
    State("old-road-routine-input", "value"),
    State("old-road-repair-input", "value"),
    State("old-road-repair-year-input", "value"),
    State("old-road-repair-every-input", "value"),
    State("video-condition-store", "data"),
    prevent_initial_call=True,
)
def run_cba_callback(
    n_clicks, road_data, facilities_data, condition_data,
    adt, growth_rate_pct, traffic_pct_values,
    total_cost, construction_years,
    discount_rate_pct, analysis_period, base_year,
    old_road_routine, repair_per_km, repair_year, repair_every_years,
    video_data,
):
    from engine.cba import run_cba
    from engine.equity import calculate_equity_score
    from output.charts import (
        create_waterfall_chart, create_cashflow_chart, create_traffic_growth_chart,
    )

    try:
        cba_inputs = appraisal_inputs(
            road_data=road_data, video_data=video_data, adt=adt, growth_rate_pct=growth_rate_pct,
            traffic_pct_values=traffic_pct_values, total_cost=total_cost,
            construction_years=construction_years, discount_rate_pct=discount_rate_pct,
            analysis_period=analysis_period, base_year=base_year,
            old_road_routine=old_road_routine, repair_per_km=repair_per_km, repair_year=repair_year,
            repair_every_years=repair_every_years,
        )
    except ValueError as e:
        return (
            dbc.Alert(str(e), color="warning"),
            no_update, no_update, no_update, no_update, no_update,
        )
    road_length = cba_inputs["road_length_km"]
    discount_rate = cba_inputs["discount_rate"]

    # A smoother road costs its users less, so the project saves them less
    iri = (condition_data or {}).get("iri")
    if iri is not None:
        cba_inputs["voc_without"] = voc_without_project(iri)

    try:
        cba_results = run_cba(**cba_inputs)
    except Exception as e:
        return (
            dbc.Alert(f"CBA Error: {str(e)}", color="danger"),
            no_update, no_update, no_update, no_update, no_update,
        )

    # Population integration deferred pending verified methodology.
    pop_data = None

    # Equity
    equity_results = None
    equity_ui = html.Div()
    try:
        equity_results = calculate_equity_score(
            road_data or {}, facilities_data, pop_data, cba_results
        )
    except ValueError as e:
        equity_ui = dbc.Alert(f"{str(e).capitalize()}.", color="info")

    s = cba_results.get("summary", {})
    viable = s.get("economically_viable", False)
    verdict_cls = "tara-verdict viable" if viable else "tara-verdict not-viable"
    verdict_text = "ECONOMICALLY VIABLE" if viable else "NOT ECONOMICALLY VIABLE"

    npv_color = "positive" if cba_results.get("npv", 0) > 0 else "negative"
    eirr_color = "positive" if (s.get("eirr_pct") or 0) > discount_rate * 100 else "warning"
    bcr_color = "positive" if cba_results.get("bcr", 0) > 1 else "negative"

    metric_row = html.Div([
        _metric_card("NPV (Net Present Value)", f"${cba_results.get('npv', 0):,.0f}", "success" if npv_color == "positive" else "danger"),
        _metric_card("EIRR (Economic Internal Rate of Return)", f"{s.get('eirr_pct', 'N/A')}%", "success" if eirr_color == "positive" else "warning"),
        _metric_card("BCR (Benefit-Cost Ratio)", f"{cba_results.get('bcr', 0):.2f}", "success" if bcr_color == "positive" else "danger"),
        _metric_card("FYRR (First Year Rate of Return)", f"{s.get('fyrr_pct', 'N/A')}%", "info"),
    ], className="metric-cards-row")

    verdict_badge = html.Div(verdict_text, className=verdict_cls)

    # Charts
    charts_ui = html.Div()
    try:
        waterfall = create_waterfall_chart(cba_results)
        cashflow = create_cashflow_chart(cba_results)
        traffic = create_traffic_growth_chart(cba_results)
        chart_children = [
            html.Div(
                dcc.Graph(figure=waterfall, config={"displayModeBar": False}),
                className="chart-container",
            ),
            html.Div(
                dcc.Graph(figure=cashflow, config={"displayModeBar": False}),
                className="chart-container",
            ),
            html.Div(
                dcc.Graph(figure=traffic, config={"displayModeBar": False}),
                className="chart-container",
            ),
        ]

        # Deterioration chart (IRI forecast)
        try:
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
                chart_children.append(dbc.Alert(
                    "No deterioration forecast: the road's roughness or surface type is not known.", color="info"))
            else:
                road_name = ""
                if road_data:
                    road_name = road_data.get("name") or road_data.get("road_name") or "Road"
                det_fig = create_deterioration_chart(
                    iri_current=float(det_iri),
                    surface_type=det_surface,
                    adt=float(adt),
                    analysis_period=analysis_period,
                    construction_years=construction_years,
                    base_year=base_year,
                    road_name=road_name,
                )
                chart_children.append(
                    html.Div(
                        dcc.Graph(figure=det_fig, config={"displayModeBar": False}),
                        className="chart-container",
                    )
                )
                # Store summary and narrative in cba_results for PDF report
                det_summary = get_deterioration_summary(
                    iri_current=float(det_iri),
                    surface_type=det_surface,
                    adt=float(adt),
                    analysis_period=analysis_period,
                    construction_years=construction_years,
                    road_name=road_name,
                    road_length_km=road_length,
                )
                cba_results["deterioration_summary"] = det_summary
                cba_results["deterioration_narrative"] = deterioration_narrative_fn(det_summary)
        except Exception as e:
            chart_children.append(dbc.Alert(f"No deterioration forecast: {e}", color="danger"))

        charts_ui = html.Div(chart_children)
    except Exception as e:
        charts_ui = dbc.Alert(f"The charts could not be drawn: {e}", color="danger")

    # Equity card with non-population inputs only
    if equity_results:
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

        equity_ui = dbc.Card(dbc.CardBody(equity_children), className="mb-3")

    congestion = describe_congestion(cba_results["traffic_forecast"])
    left_result = html.Div([
        verdict_badge, metric_row,
        html.P(describe_old_road_upkeep(cba_results["old_road_upkeep"]), className="text-muted"),
        dbc.Alert(congestion, color="warning") if congestion else None,
    ])
    right_panel = html.Div([metric_row, verdict_badge, equity_ui, charts_ui])

    return (
        left_result,
        _make_serializable(cba_results),
        right_panel,
        cba_inputs,
        _make_serializable(pop_data) if pop_data else None,
        _make_serializable(equity_results) if equity_results else None,
    )


# --- Step 6: Sensitivity Controls ---

@callback(
    Output("sensitivity-controls", "children"),
    Input("current-step-store", "data"),
    State("results-store", "data"),
)
def build_sensitivity_controls(current_step, results):
    if current_step != 6:
        return no_update
    if not results:
        return dbc.Alert("Run the economic analysis in Step 5 first.", color="warning")

    return html.Div([
        dbc.Label("Construction Cost Change (%)"),
        dcc.Slider(id="sens-cost-slider", min=-30, max=50, step=5, value=0,
                   marks={i: f"{i:+d}%" for i in range(-30, 51, 10)},
                   tooltip={"placement": "bottom"}),
        dbc.Label("Traffic Volume Change (%)", className="mt-3"),
        dcc.Slider(id="sens-traffic-slider", min=-40, max=30, step=5, value=0,
                   marks={i: f"{i:+d}%" for i in range(-40, 31, 10)},
                   tooltip={"placement": "bottom"}),
        dbc.Label("Growth Rate Change (pp)", className="mt-3"),
        dcc.Slider(id="sens-growth-slider", min=-2, max=2, step=0.5, value=0,
                   marks={i: f"{i:+.0f}pp" for i in range(-2, 3)},
                   tooltip={"placement": "bottom"}),
        dbc.Button("Run Full Sensitivity Analysis", id="run-sensitivity-btn",
                   className="tara-btn-amber mt-3"),
    ])


# --- Step 6: Sensitivity Live + Full ---

@callback(
    Output("sensitivity-results-area", "children"),
    Output("sensitivity-store", "data"),
    Input("sens-cost-slider", "value"),
    Input("sens-traffic-slider", "value"),
    Input("sens-growth-slider", "value"),
    Input("run-sensitivity-btn", "n_clicks"),
    State("cba-inputs-store", "data"),
    State("results-store", "data"),
    prevent_initial_call=True,
)
def update_sensitivity(cost_chg, traffic_chg, growth_chg,
                       full_clicks, cba_inputs, base_results):
    if not cba_inputs or not base_results:
        return dbc.Alert("Run the economic analysis in Step 5 first.", color="warning"), no_update

    trigger = ctx.triggered_id

    # Full sensitivity
    if trigger == "run-sensitivity-btn":
        from engine.sensitivity import run_sensitivity_analysis
        from output.charts import (
            create_scenario_chart, create_tornado_chart, format_switching_value, format_variable_name,
        )

        try:
            sens = run_sensitivity_analysis(cba_inputs)
        except Exception as e:
            return dbc.Alert(f"Sensitivity error: {str(e)}", color="danger"), no_update

        charts = html.Div()
        try:
            tornado = create_tornado_chart(sens)
            scenario = create_scenario_chart(sens)
            charts = dbc.Row([
                dbc.Col(dcc.Graph(figure=tornado, config={"displayModeBar": False}), md=6),
                dbc.Col(dcc.Graph(figure=scenario, config={"displayModeBar": False}), md=6),
            ])
        except Exception:
            pass

        sv = sens.get("switching_values", {})
        sv_rows = []
        for var, val in sv.items():
            sv_rows.append(html.Tr([
                html.Td(format_variable_name(var)), html.Td(format_switching_value(var, val), className="mono"),
            ]))

        sv_table = html.Div()
        if sv_rows:
            sv_table = html.Div([
                html.Table([
                    html.Thead(html.Tr([html.Th("Variable"), html.Th("Switching Value")])),
                    html.Tbody(sv_rows),
                ], className="tara-table mt-2"),
                html.Small(
                    "Switching values show how much each variable must change before the project becomes unviable (NPV = 0).",
                    className="tara-helper-text",
                ),
            ])

        summary = sens.get("summary", {})
        risk = dbc.Alert(summary.get("risk_assessment", ""), color="info", className="mt-2")

        return html.Div([charts, sv_table, risk]), _make_serializable(sens)

    # Live slider
    from engine.cba import run_cba as _run_cba

    modified = copy.deepcopy(cba_inputs)
    if cost_chg:
        modified["construction_cost_total"] *= (1 + cost_chg / 100.0)
    if traffic_chg:
        modified["base_adt"] *= (1 + traffic_chg / 100.0)
    if growth_chg:
        modified["growth_rate"] += growth_chg / 100.0

    try:
        new = _run_cba(**modified)
    except Exception as e:
        return dbc.Alert(f"Error: {str(e)}", color="danger"), no_update

    base_npv = base_results.get("npv", 0)
    new_npv = new.get("npv", 0)
    delta = new_npv - base_npv
    dc = "success" if delta >= 0 else "danger"
    ns = new.get("summary", {})

    comparison = html.Div([
        _metric_card("Adjusted NPV", f"${new_npv:,.0f}", dc),
        _metric_card("NPV Change", f"${delta:+,.0f}", dc),
        _metric_card("Adjusted BCR", f"{new.get('bcr', 0):.2f}",
                     "success" if new.get("bcr", 0) > 1 else "danger"),
        _metric_card("Adjusted EIRR", f"{ns.get('eirr_pct', 'N/A')}%", "info"),
    ], className="metric-cards-row")
    return comparison, no_update


# --- Step 6: AI Interpretation ---

@callback(
    Output("ai-narrative-store", "data"),
    Input("ai-interpret-btn", "n_clicks"),
    State("results-store", "data"),
    State("sensitivity-store", "data"),
    State("road-data-store", "data"),
    prevent_initial_call=True,
)
def ai_interpretation(n_clicks, cba_results, sensitivity_results, road_data):
    if not cba_results:
        return no_update

    try:
        from agent.orchestrator import create_agent, process_message_sync

        road_name = road_data.get("name", "the road") if road_data else "the road"
        s = cba_results.get("summary", {})
        prompt = (
            f"Provide a 3-4 paragraph expert interpretation of the CBA results for {road_name}. "
            f"Key results: NPV ${cba_results.get('npv', 0):,.0f}, "
            f"EIRR {s.get('eirr_pct', 'N/A')}%, BCR {cba_results.get('bcr', 0):.2f}. "
        )
        if sensitivity_results:
            sm = sensitivity_results.get("summary", {})
            prompt += (
                f"Sensitivity: most sensitive to {sm.get('most_sensitive_variable', 'unknown')}. "
                f"Risk: {sm.get('risk_assessment', 'unknown')}. "
            )
        congestion = describe_congestion(cba_results["traffic_forecast"])
        if congestion:
            prompt += f"{congestion} "
        prompt += "Be specific and actionable. Write for a decision-maker."

        agent = create_agent()
        text, _, _ = process_message_sync(agent, prompt)

        return {"text": text, "targetId": "ai-narrative"}
    except Exception as e:
        return {"text": f"Interpretation unavailable: {e}", "targetId": "ai-narrative"}


# Error fallback for AI interpretation
@callback(
    Output("ai-narrative", "children"),
    Input("ai-interpret-btn", "n_clicks"),
    State("results-store", "data"),
    prevent_initial_call=True,
)
def ai_interpretation_error_fallback(n_clicks, cba_results):
    """Show error states directly (non-typing)."""
    if not cba_results:
        return dbc.Alert("Run the appraisal first.", color="warning")
    # If we get here without the store firing, show a loading state
    return html.Div([
        html.Span(className="tara-typing-dot"),
        html.Small(" Generating interpretation...", className="text-muted"),
    ])


# --- Step 5: Equity & Social Impact (shown below CBA results) ---

@callback(
    Output("equity-summary-box", "children"),
    Output("equity-section-table", "children"),
    Output("equity-narrative-panel", "children"),
    Input("current-step-store", "data"),
    State("video-condition-store", "data"),
    State("condition-store", "data"),
)
def show_equity_step(current_step, video_data, condition_data):
    """Populate equity summary, section table, and narrative in Results step."""
    if current_step != 5:
        return html.Div(), html.Div(), html.Div()

    # Check if equity data is available
    if not video_data or "geojson" not in video_data:
        msg = html.Div(
            dbc.Alert(
                "Equity data not available for this survey. Re-run video analysis "
                "with the latest version to generate equity observations.",
                color="info",
            )
        )
        return msg, html.Div(), html.Div()

    features = video_data.get("geojson", {}).get("features", [])
    if not features:
        return html.Div(), html.Div(), html.Div()

    # ── Gather section equity data ─────────────────────────────────
    sections = []
    for feat in features:
        props = feat.get("properties", {})
        equity = props.get("equity", {})
        sections.append({
            "section_index": props.get("section_index", 0),
            "length_km": props.get("length_km", 0),
            "condition_class": props.get("condition_class", "?"),
            "surface_type": props.get("surface_type", "?"),
            "equity": equity,
        })

    # ── Compute highlights ─────────────────────────────────────────
    total_sections = len(sections)
    high_sections = [s for s in sections if s["equity"].get("equity_concern") == "high"]
    no_footpath = [s for s in sections if s["equity"].get("nmt_footpath") == "none"]
    trading_centres = [s for s in sections if s["equity"].get("dominant_land_use") == "trading_centre"]

    # Collect all facilities
    all_facilities = set()
    for s in sections:
        for f in s["equity"].get("facilities_seen", []):
            if f and f != "none":
                all_facilities.add(f.replace("_", " ").title())
    facility_count = len(all_facilities)

    # ── Section A: Header + Highlight Cards ────────────────────────
    summary_box = html.Div([
        html.H3("Who Benefits From This Road", style={
            "fontFamily": "Libre Franklin, sans-serif", "fontSize": "18px",
            "color": "#2c2a26", "marginBottom": "4px",
        }),
        html.P("Camera-observed equity indicators along the corridor", style={
            "fontSize": "12px", "color": "#8a8578", "marginBottom": "16px",
        }),
        # 2x2 highlight cards
        html.Div([
            html.Div([
                html.Div("\U0001f3e5", className="equity-card-icon"),
                html.Div(str(facility_count), className="equity-card-stat"),
                html.Div(
                    f"Facilities observed: {', '.join(sorted(all_facilities)) if all_facilities else 'none'}"
                    if facility_count <= 6 else f"Facilities observed along the corridor",
                    className="equity-card-label",
                ),
            ], className="equity-card"),
            html.Div([
                html.Div("\U0001f6b6", className="equity-card-icon"),
                html.Div(f"{len(no_footpath)} of {total_sections}", className="equity-card-stat"),
                html.Div(
                    "Sections with no footpath \u2014 pedestrians share the carriageway",
                    className="equity-card-label",
                ),
            ], className="equity-card concern"),
            html.Div([
                html.Div("\U0001f3ea", className="equity-card-icon"),
                html.Div(f"{len(trading_centres)} sections", className="equity-card-stat"),
                html.Div(
                    "Active trading centres \u2014 this road is a commercial lifeline",
                    className="equity-card-label",
                ),
            ], className="equity-card"),
            html.Div([
                html.Div("\u26a0\ufe0f", className="equity-card-icon"),
                html.Div(f"{len(high_sections)} sections", className="equity-card-stat"),
                html.Div(
                    "Flagged as high equity concern \u2014 vulnerable road users at risk",
                    className="equity-card-label",
                ),
            ], className="equity-card concern"),
        ], className="equity-highlights"),
    ])

    # ── Section B: Per-Section Equity Table ────────────────────────
    concern_colors = {"high": "#a83a2f", "moderate": "#9a6b2f", "low": "#5c5950"}
    concern_bg = {"high": "#a83a2f15", "moderate": "#9a6b2f15"}

    th_style = {
        "fontSize": "0.6rem", "fontFamily": "DM Mono, monospace",
        "textTransform": "uppercase", "color": "#8a8578",
        "padding": "6px 10px", "borderBottom": "2px solid #ddd9d1",
        "whiteSpace": "nowrap",
    }
    td_style = {"fontSize": "0.75rem", "padding": "6px 10px", "borderBottom": "1px solid #e8e5de"}

    header = html.Thead(html.Tr([
        html.Th("Section", style=th_style),
        html.Th("Length", style=th_style),
        html.Th("Land Use", style=th_style),
        html.Th("Activity", style=th_style),
        html.Th("Facilities Observed", style=th_style),
        html.Th("Pedestrians", style=th_style),
        html.Th("Footpath", style=th_style),
        html.Th("Vehicles", style=th_style),
        html.Th("Concern", style=th_style),
    ]))

    rows = []
    for s in sections:
        eq = s["equity"]
        concern = eq.get("equity_concern", "unknown")
        row_bg = concern_bg.get(concern, "transparent")

        facs = eq.get("facilities_seen", [])
        facs_str = ", ".join(f.replace("_", " ").title() for f in facs if f) if facs else "\u2014"

        footpath = eq.get("nmt_footpath", "unknown")
        nmt_display = footpath.title()
        if footpath == "none":
            nmt_display = "None \u26a0"

        vmix = eq.get("vehicle_mix_summary", {})
        veh_parts = []
        for vtype in ["boda_bodas", "bicycles", "minibus_taxi", "cars", "trucks"]:
            level = vmix.get(vtype)
            if level:
                veh_parts.append(f"{vtype.replace('_', ' ').title()} ({level})")
        veh_str = ", ".join(veh_parts[:3]) if veh_parts else "\u2014"

        rows.append(html.Tr([
            html.Td(str(s["section_index"] + 1), style=td_style),
            html.Td(f"{s['length_km']:.1f} km", style={**td_style, "fontFamily": "DM Mono"}),
            html.Td(eq.get("dominant_land_use", "?").replace("_", " ").title(), style=td_style),
            html.Td(eq.get("activity_level", "?").title(), style=td_style),
            html.Td(facs_str, style={**td_style, "maxWidth": "140px"}),
            html.Td(eq.get("pedestrian_presence", "?").title(), style=td_style),
            html.Td(nmt_display, style=td_style),
            html.Td(veh_str, style={**td_style, "maxWidth": "160px", "fontSize": "0.7rem"}),
            html.Td(concern.upper(), style={
                **td_style,
                "fontWeight": "bold",
                "color": concern_colors.get(concern, "#5c5950"),
            }),
        ], style={"background": row_bg}))

    table = html.Div([
        html.Div([
            html.Div("CAMERA OBSERVATIONS BY SECTION", style={
                "fontSize": "0.65rem", "fontFamily": "DM Mono, monospace",
                "textTransform": "uppercase", "letterSpacing": "0.05em",
                "color": "#8a8578", "marginBottom": "4px", "fontWeight": "600",
            }),
            html.Div("Highlighted sections have high equity concern", style={
                "fontSize": "11px", "color": "#8a8578", "marginBottom": "8px",
            }),
        ]),
        html.Div(
            html.Table([header, html.Tbody(rows)], style={
                "width": "100%", "borderCollapse": "collapse",
            }),
            style={"overflowX": "auto"},
        ),
    ], style={"marginBottom": "16px"})

    # ── Section C: AI Equity Narrative ─────────────────────────────
    equity_narrative = video_data.get("equity_narrative", "")

    # Needs-based score framing
    equity_score = video_data.get("equity_score")
    score_framing = ""
    if equity_score is not None:
        try:
            score_val = float(equity_score)
            if score_val <= 25:
                score_framing = "Critical \u2014 this corridor urgently needs investment for its users"
            elif score_val <= 50:
                score_framing = "High need \u2014 significant infrastructure gaps affect vulnerable users"
            elif score_val <= 75:
                score_framing = "Moderate \u2014 some infrastructure serves users but gaps remain"
            else:
                score_framing = "Well-served \u2014 existing infrastructure meets most user needs"
        except (ValueError, TypeError):
            pass

    if equity_narrative or score_framing:
        narrative_parts = []
        if score_framing:
            narrative_parts.append(html.Div(score_framing, style={
                "fontFamily": "Libre Franklin, sans-serif", "fontWeight": "600",
                "fontSize": "14px", "color": "#2c2a26", "marginBottom": "10px",
            }))
        if equity_narrative:
            narrative_parts.append(html.P(equity_narrative, style={
                "margin": "0", "fontSize": "13px", "lineHeight": "1.7",
            }))
        narrative_panel = html.Div([
            html.Div("EQUITY IMPACT ASSESSMENT", className="equity-narrative-label"),
            *narrative_parts,
        ], className="equity-narrative")
    else:
        narrative_panel = html.Div()

    return summary_box, table, narrative_panel


# --- Step 7: PDF ---

@callback(
    Output("download-pdf", "data"),
    Output("report-result-area", "children"),
    Input("gen-pdf-btn", "n_clicks"),
    State("road-data-store", "data"),
    State("facilities-data-store", "data"),
    State("population-store", "data"),
    State("results-store", "data"),
    State("sensitivity-store", "data"),
    State("equity-store", "data"),
    State("condition-store", "data"),
    State("video-condition-store", "data"),
    prevent_initial_call=True,
)
def generate_pdf_report(n_clicks, road_data, facilities_data, pop_data,
                        cba_results, sensitivity_results, equity_results,
                        condition_data, video_data):
    from output.report import generate_report_pdf, get_report_summary

    try:
        pdf_bytes = generate_report_pdf(
            road_data=road_data,
            facilities_data=facilities_data,
            population_data=pop_data,
            cba_results=cba_results,
            sensitivity_results=sensitivity_results,
            equity_results=equity_results,
            condition_data=condition_data,
            video_data=video_data,
        )
        # Use dataset name for filename if road name not available
        road_name = "Road"
        if road_data and road_data.get("name"):
            road_name = road_data["name"].replace(" ", "_")
        elif video_data and video_data.get("metadata", {}).get("dataset_name"):
            road_name = video_data["metadata"]["dataset_name"].replace(" ", "_")
        date_str = datetime.now().strftime("%Y%m%d")
        filename = f"TARA_Report_{road_name}_{date_str}.pdf"

        summary = get_report_summary(cba_results, sensitivity_results, equity_results)
        return (
            dcc.send_bytes(pdf_bytes, filename),
            dbc.Alert([html.Strong("Report generated! "), html.Span(summary)], color="success"),
        )
    except Exception as e:
        return no_update, dbc.Alert(f"Error generating report: {str(e)}", color="danger")


# --- Step 7: Report preview ---

@callback(
    Output("report-preview", "children"),
    Input("current-step-store", "data"),
    State("road-data-store", "data"),
    State("results-store", "data"),
    State("sensitivity-store", "data"),
    State("equity-store", "data"),
    State("condition-store", "data"),
    State("video-condition-store", "data"),
    prevent_initial_call=True,
)
def update_report_preview(current_step, road_data, cba_results, sensitivity_results,
                          equity_results, condition_data, video_data):
    if current_step != 7:
        raise dash.exceptions.PreventUpdate

    # Determine road name
    road_name = "Road Appraisal"
    if road_data and road_data.get("name"):
        road_name = road_data["name"]
    elif video_data and video_data.get("metadata", {}).get("dataset_name"):
        raw = video_data["metadata"]["dataset_name"]
        road_name = raw.replace("_", " ").replace("-", " ").title()

    # Determine length and sections
    total_length = 0
    n_sections = 0
    if condition_data and condition_data.get("sections"):
        sections = condition_data["sections"]
        n_sections = len(sections)
        total_length = sum(s.get("length_km", 0) for s in sections)
    elif video_data and video_data.get("metadata"):
        total_length = video_data["metadata"].get("total_distance_km", 0)
        n_sections = video_data["metadata"].get("sections_count", 0)

    date_str = datetime.now().strftime("%d %B %Y")

    preview_items = [
        html.H6("TARA Road Appraisal Report", style={
            "fontWeight": "700", "color": "#2d5f4a", "marginBottom": "4px"}),
        html.P(road_name, style={"fontWeight": "bold", "marginBottom": "2px"}),
        html.P(f"Generated: {date_str}", style={
            "fontStyle": "italic", "color": "#8a8578", "fontSize": "0.85rem",
            "marginBottom": "8px"}),
        html.Hr(style={"margin": "8px 0"}),
    ]

    if cba_results:
        s = cba_results.get("summary", {})
        npv = cba_results.get("npv", 0)
        eirr = s.get("eirr_pct", "N/A")
        bcr = cba_results.get("bcr", 0)
        viable = s.get("economically_viable", False)
        preview_items.append(html.P(
            f"NPV: ${npv:,.0f}  |  EIRR: {eirr}%  |  BCR: {bcr:.2f}",
            style={"fontSize": "0.85rem", "marginBottom": "2px"}))
        verdict_color = "#2d5f4a" if viable else "#a83a2f"
        preview_items.append(html.P(
            f"Verdict: {'ECONOMICALLY VIABLE' if viable else 'NOT VIABLE'}",
            style={"fontWeight": "bold", "color": verdict_color,
                   "fontSize": "0.85rem", "marginBottom": "2px"}))

    if equity_results:
        eq_score = equity_results.get("overall_score", "N/A")
        preview_items.append(html.P(
            f"Equity Score: {eq_score}/100",
            style={"fontSize": "0.85rem", "marginBottom": "2px"}))

    if total_length > 0:
        preview_items.append(html.P(
            f"Road Length: {total_length:.1f} km  |  Sections: {n_sections}",
            style={"fontSize": "0.85rem", "marginBottom": "2px"}))

    return html.Div(preview_items, style={
        "background": "#f8f7f5", "border": "2px solid #2d5f4a",
        "borderRadius": "8px", "padding": "12px 16px", "marginBottom": "12px"})


# --- Step 7: CSV ---

@callback(
    Output("download-csv", "data"),
    Input("gen-csv-btn", "n_clicks"),
    State("results-store", "data"),
    State("road-data-store", "data"),
    prevent_initial_call=True,
)
def export_csv(n_clicks, cba_results, road_data):
    if not cba_results or "yearly_cashflows" not in cba_results:
        return no_update

    import pandas as pd

    rows = []
    for cf in cba_results["yearly_cashflows"]:
        rows.append({
            "Year": cf["calendar_year"],
            "Construction_Cost": cf["costs"]["construction"],
            "Net_Maintenance": cf["costs"]["net_maintenance"],
            "VOC_Savings": cf["benefits"]["voc_savings"],
            "Time_Savings": cf["benefits"]["vot_savings"],
            "Accident_Savings": cf["benefits"]["accident_savings"],
            "Generated_Traffic": cf["benefits"]["generated_traffic"],
            "Residual_Value": cf["benefits"]["residual_value"],
            "Net_Benefit": cf["net_benefit"],
        })

    df = pd.DataFrame(rows)
    road_name = "Road"
    if road_data and road_data.get("name"):
        road_name = road_data["name"].replace(" ", "_")
    date_str = datetime.now().strftime("%Y%m%d")
    return dcc.send_data_frame(df.to_csv, f"TARA_Cashflows_{road_name}_{date_str}.csv", index=False)


# --- Step 7: Report Preview ---

@callback(
    Output("report-summary", "children"),
    Input("results-store", "data"),
    Input("current-step-store", "data"),
    State("road-data-store", "data"),
    State("facilities-data-store", "data"),
    State("population-store", "data"),
    State("sensitivity-store", "data"),
    State("equity-store", "data"),
    State("condition-store", "data"),
)
def show_report_summary(cba_results, current_step, road_data, facilities_data, population_data,
                        sensitivity_results, equity_results, condition_data):
    if current_step != 7 or not cba_results:
        return html.Div()

    from output.report import generate_report_markdown
    try:
        md = generate_report_markdown(
            road_data=road_data, facilities_data=facilities_data, population_data=population_data,
            cba_results=cba_results, sensitivity_results=sensitivity_results,
            equity_results=equity_results, condition_data=condition_data,
        )
        preview = md[:2000]
        if len(md) > 2000:
            preview += "\n\n*... (truncated \u2014 download PDF for full report)*"
        return dbc.Card(dbc.CardBody([
            html.H6("Report Preview"),
            dcc.Markdown(preview, style={"fontSize": "0.8rem", "maxHeight": "400px",
                                         "overflowY": "auto"}),
        ]), className="mt-3")
    except Exception:
        return html.Div()


# ============================================================
# Entry Point
# ============================================================

if __name__ == "__main__":
    # Debug mode runs any code typed into the page, so it is off unless asked for
    app.run(debug=os.environ.get("TARA_DEBUG") == "1", port=8050)

"""
TARA Sensitivity Analysis Engine
Tests how CBA results change when key input variables are varied.
"""

import copy
from typing import Optional
from config.parameters import DEFAULT_CONSTRUCTION_YEARS, SENSITIVITY_VARIABLES, VOC_RATES
from engine.cba import run_cba

MAX_COST_RISE = 5.0  # a switching value is looked for up to six times the cost
MAX_DELAY_YEARS = 5


def run_sensitivity_analysis(
    base_inputs: dict,
    variables_to_test: Optional[list[str]] = None,
) -> dict:
    """
    Run sensitivity analysis by varying key inputs and re-running CBA.

    Args:
        base_inputs: Dict of kwargs for run_cba() representing the base case
        variables_to_test: List of variable names to test.
            Defaults to all in SENSITIVITY_VARIABLES.

    Returns:
        Dict with single-variable results, switching values, and scenarios.

    Raises:
        ValueError: base_inputs has no base_adt, a variable is unknown, or run_cba refuses an input
    """
    if base_inputs.get("base_adt") is None:
        raise ValueError("base_adt is missing: the tests forecast traffic again from it")

    if variables_to_test is None:
        variables_to_test = list(SENSITIVITY_VARIABLES.keys())

    # Run base case
    base_result = run_cba(**base_inputs)
    base_npv = base_result["npv"]
    # Test changes to the growth the base case used
    base_inputs = base_inputs | {"growth_rate": base_result["traffic_forecast"]["growth_rate"]}

    single_variable_results = {}
    switching_values = {}

    unknown = sorted(set(variables_to_test) - set(SENSITIVITY_VARIABLES))
    if unknown:
        raise ValueError(f"variables_to_test has unknown names: {', '.join(unknown)}")

    for var_name in variables_to_test:
        setting = SENSITIVITY_VARIABLES[var_name]
        relative = "test_range" in setting
        rows = []
        for amount in setting["test_range"] if relative else setting["test_values"]:
            row = {"value": amount}
            if relative:
                growth = var_name == "traffic_growth"  # changed in percentage points, the others in percent
                row = {"change": amount, "change_pct": None if growth else round(amount * 100, 1),
                       "change_absolute": amount if growth else None}
            rows.append(row | _figures(run_cba(**_apply_change(base_inputs, var_name, amount))))
        single_variable_results[var_name] = rows

        switching = find_switching_value(var_name, base_inputs, base_npv)
        if switching is not None:
            switching_values[var_name] = switching

    scenarios = {}
    for scenario_type in ("optimistic", "pessimistic", "worst_case"):
        result = run_cba(**build_scenario(base_inputs, scenario_type))
        scenarios[scenario_type] = _figures(result) | {"viable": result["npv"] > 0}

    return {
        "base_case": _figures(base_result),
        "new_road": base_result["new_road"],
        "single_variable": single_variable_results,
        "switching_values": switching_values,
        "scenarios": scenarios,
        "summary": _build_summary(base_npv, single_variable_results, switching_values, scenarios),
    }


def _figures(result: dict) -> dict:
    """The three figures each test reports."""
    return {name: result[name] for name in ("npv", "eirr", "bcr")}


def find_switching_value(variable_name: str, base_inputs: dict, base_npv: float) -> Optional[float]:
    """
    The change in one variable that takes NPV from above zero to zero.

    Args:
        variable_name: Name of the variable to test
        base_inputs: Base case CBA inputs
        base_npv: Base case NPV

    Returns:
        A share of the variable (0.2 is 20 % more), percentage points as a decimal for traffic growth, whole
        years for a construction delay, or None if NPV is not above zero or stays above it in the range tried.
    """
    if base_npv <= 0 or variable_name == "discount_rate":  # the rate at which NPV is zero is the EIRR
        return None

    def npv(change: float) -> float:
        return run_cba(**_apply_change(base_inputs, variable_name, change))["npv"]

    if variable_name == "construction_delay":
        return next((years for years in range(1, MAX_DELAY_YEARS + 1) if npv(years) <= 0), None)

    if variable_name == "construction_cost":
        worst = MAX_COST_RISE
    elif variable_name == "traffic_growth":
        worst = -max(base_inputs["growth_rate"], 0.0)  # down to no growth
    else:
        worst = -0.99
    if npv(worst) > 0:
        return None

    safe = 0.0
    for _ in range(50):
        middle = (safe + worst) / 2
        value = npv(middle)
        if abs(value) < 1000:
            return round(middle, 4)
        safe, worst = (middle, worst) if value > 0 else (safe, middle)
    return round((safe + worst) / 2, 4)


# Change to construction cost, to traffic and to growth (percentage points), and extra construction years
SCENARIOS = {
    "optimistic": (-0.15, 0.15, 0.01, 0),
    "pessimistic": (0.20, -0.15, -0.01, 0),
    "worst_case": (0.30, -0.30, -0.015, 2),
}


def build_scenario(base_inputs: dict, scenario_type: str) -> dict:
    """The base inputs with every change of a named scenario: 'optimistic', 'pessimistic' or 'worst_case'."""
    cost, traffic, growth, delay = SCENARIOS[scenario_type]
    inputs = _apply_change(base_inputs, "construction_cost", cost)
    inputs = _apply_change(inputs, "traffic_volume", traffic)
    inputs = _apply_change(inputs, "traffic_growth", growth)
    return _apply_change(inputs, "construction_delay", delay)


def _apply_change(base_inputs: dict, variable_name: str, change: float) -> dict:
    """
    A copy of the inputs with one variable changed.

    The change is a share, except: percentage points as a decimal for traffic_growth, years for
    construction_delay, and the rate itself for discount_rate.
    """
    inputs = copy.deepcopy(base_inputs)
    inputs.pop("traffic_forecast", None)  # forecast again from the changed inputs

    if variable_name == "construction_cost":
        inputs["construction_cost_total"] *= 1 + change
    elif variable_name == "traffic_volume":
        inputs["base_adt"] *= 1 + change
    elif variable_name == "traffic_growth":
        inputs["growth_rate"] += change
    elif variable_name == "voc_savings":
        # Change the gap between the base case's own rates, which the app sets from surveyed condition
        without = inputs.get("voc_without") or VOC_RATES["without_project"]
        with_project = inputs.get("voc_with") or VOC_RATES["with_project"]
        inputs["voc_without"] = dict(without)
        inputs["voc_with"] = {vc: without[vc] - (without[vc] - with_project[vc]) * (1 + change) for vc in without}
    elif variable_name == "construction_delay":
        if change:  # no delay keeps the base case's spending profile
            years = inputs.get("construction_years", DEFAULT_CONSTRUCTION_YEARS) + int(change)
            inputs["construction_years"] = years
            inputs["construction_phasing"] = {year: 1.0 / years for year in range(1, years + 1)}
    elif variable_name == "discount_rate":
        inputs["discount_rate"] = change
    else:
        raise ValueError(f"unknown variable: {variable_name}")
    return inputs


def _build_summary(
    base_npv: float, single_variable: dict, switching_values: dict, scenarios: dict
) -> dict:
    """
    Build a human-readable summary of sensitivity results.

    The most sensitive variable is the one whose tests move NPV furthest, as in the tornado chart.
    """
    swings = {var: max(r["npv"] for r in tests) - min(r["npv"] for r in tests)
              for var, tests in single_variable.items() if tests}
    most_sensitive = max(swings, key=swings.get) if swings else None

    worst_viable = all(s["viable"] for s in scenarios.values())

    return {
        "most_sensitive_variable": most_sensitive,
        "most_sensitive_switching_value": switching_values.get(most_sensitive) if most_sensitive else None,
        "viable_under_all_scenarios": worst_viable,
        "risk_assessment": (
            "NOT VIABLE: The project is not viable on the values entered, before any test."
            if base_npv <= 0
            else "LOW RISK: Project is viable under all tested scenarios."
            if worst_viable
            else "MODERATE/HIGH RISK: Project becomes non-viable under some scenarios."
        ),
    }

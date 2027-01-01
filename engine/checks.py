"""Input checks shared by the appraisal engine: a missing or impossible value raises and names itself."""

import math
from numbers import Real
from typing import Mapping, Optional

from config.parameters import VEHICLE_CLASSES


def require_number(
    name: str, value: object, *, above: Optional[float] = None, at_least: Optional[float] = None,
) -> None:
    """Raise ValueError unless value is a finite number within the given limit."""
    if isinstance(value, bool) or not isinstance(value, Real) or not math.isfinite(value):
        raise ValueError(f"{name} must be a number, got {value!r}")
    if above is not None and value <= above:
        raise ValueError(f"{name} must be above {above:g}, got {value!r}")
    if at_least is not None and value < at_least:
        raise ValueError(f"{name} must be {at_least:g} or more, got {value!r}")


def require_years(name: str, value: object) -> None:
    """Raise ValueError unless value is a whole number of years, 1 or more."""
    require_number(name, value, at_least=1)
    if value != int(value):
        raise ValueError(f"{name} must be a whole number of years, got {value!r}")


def require_upkeep(name: str, upkeep: Mapping[str, float], first_year: int, last_year: int) -> None:
    """
    Raise ValueError unless the old road's upkeep is complete.

    routine_annual (USD per km a year) is needed. A big repair is optional: repair_per_km (USD) with
    repair_year (a calendar year of the appraisal) and, if it comes back, repair_every_years.
    """
    unknown = sorted(set(upkeep) - {"routine_annual", "repair_per_km", "repair_year", "repair_every_years"})
    if unknown:
        raise ValueError(f"{name} has unknown values: {', '.join(unknown)}")
    require_number(f"{name}[routine_annual]", upkeep.get("routine_annual"), at_least=0)
    if set(upkeep) == {"routine_annual"}:
        return
    require_number(f"{name}[repair_per_km]", upkeep.get("repair_per_km"), at_least=0)
    require_years(f"{name}[repair_year]", upkeep.get("repair_year"))
    if not first_year <= upkeep["repair_year"] <= last_year:
        raise ValueError(f"{name}[repair_year] must be in the appraisal, {first_year} to {last_year}, got {upkeep['repair_year']}")
    if "repair_every_years" in upkeep:
        require_years(f"{name}[repair_every_years]", upkeep["repair_every_years"])


def require_split(split: Mapping[str, float]) -> None:
    """Raise ValueError unless the vehicle shares are of known classes, 0 or more, and add up to 1."""
    unknown = sorted(set(split) - set(VEHICLE_CLASSES))
    if unknown:
        raise ValueError(f"vehicle_split has unknown classes: {', '.join(unknown)}")
    for vc, share in split.items():
        require_number(f"vehicle_split[{vc}]", share, at_least=0)
    if abs(sum(split.values()) - 1.0) > 0.01:
        raise ValueError(f"vehicle_split must add up to 1, got {sum(split.values()):.3f}")


def require_rates(name: str, rates: Mapping[str, float]) -> None:
    """Raise ValueError unless every vehicle class has a cost rate of 0 or more."""
    for vc in VEHICLE_CLASSES:
        require_number(f"{name}[{vc}]", rates.get(vc), at_least=0)

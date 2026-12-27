"""Case-sensitive registry of SI and engineering units used by GK Guardian.

Only explicitly listed spellings and aliases are recognized. Guardian compares
units but does not convert numerical values between different units.
"""

from __future__ import annotations

from types import MappingProxyType

_CANONICAL_UNITS = (
    # Length, area, volume, and second moment of area
    "m", "mm", "cm", "km", "um", "nm", "in", "ft", "yd", "mi",
    "m^2", "mm^2", "cm^2", "in^2", "ft^2",
    "m^3", "mm^3", "cm^3", "in^3", "ft^3", "L", "mL",
    "m^4", "mm^4", "cm^4", "in^4",
    # Force and distributed loads
    "N", "kN", "MN", "mN", "uN", "lbf", "kip", "kgf",
    "N/m", "kN/m", "N/mm", "kN/mm", "N/mm^2", "lbf/in", "lbf/ft",
    # Stress and pressure
    "Pa", "kPa", "MPa", "GPa", "hPa", "bar", "mbar", "psi", "ksi", "atm",
    "Pa/m", "kPa/m",
    # Energy, torque, and power
    "J", "kJ", "MJ", "Wh", "kWh", "BTU",
    "N*m", "kN*m", "N*mm", "ft*lbf", "in*lbf", "lbf*ft", "lbf*in",
    "W", "kW", "MW", "mW", "hp", "W/m^2",
    # Mass and density
    "kg", "g", "mg", "t", "lbm", "lb", "slug",
    "kg/m^3", "g/cm^3", "kg/L", "lbm/ft^3", "slug/ft^3",
    # Time, velocity, acceleration, and flow
    "s", "ms", "us", "ns", "min", "h",
    "m/s", "mm/s", "km/s", "km/h", "ft/s", "mph", "kt",
    "m/s^2", "mm/s^2", "ft/s^2", "g0",
    "m^2/s", "mm^2/s", "ft^2/s",
    "m^3/s", "L/s", "L/min", "kg/s", "kg/h", "lbm/s",
    # Temperature and thermal properties
    "K", "C", "F", "R",
    "W/(m*K)", "J/(kg*K)", "J/kg", "kJ/kg", "1/K",
    # Angle, frequency, and angular motion
    "rad", "deg", "mrad", "sr",
    "Hz", "kHz", "MHz", "GHz", "rad/s", "rad/s^2", "deg/s", "rpm",
    # Viscosity, momentum, and electrical quantities
    "Pa*s", "mPa*s", "P", "cP",
    "kg*m/s", "N*s", "kg*m^2",
    "A", "mA", "V", "kV", "mV", "ohm",
    # Dimensionless quantities
    "dimensionless", "%", "ratio", "strain", "Mach", "ppm", "dB",
)

_ALIASES = {
    "µm": "um",
    "μm": "um",
    "µN": "uN",
    "μN": "uN",
    "µs": "us",
    "μs": "us",
    "N.m": "N*m",
    "N·m": "N*m",
    "N⋅m": "N*m",
    "Nm": "N*m",
    "kN.m": "kN*m",
    "kN·m": "kN*m",
    "kN⋅m": "kN*m",
    "kNm": "kN*m",
    "N.mm": "N*mm",
    "N·mm": "N*mm",
    "ft.lbf": "ft*lbf",
    "ft·lbf": "ft*lbf",
    "lbf.ft": "lbf*ft",
    "lbf·ft": "lbf*ft",
    "in.lbf": "in*lbf",
    "in·lbf": "in*lbf",
    "m²": "m^2",
    "mm²": "mm^2",
    "cm²": "cm^2",
    "in²": "in^2",
    "ft²": "ft^2",
    "m³": "m^3",
    "mm³": "mm^3",
    "cm³": "cm^3",
    "m**2": "m^2",
    "m**3": "m^3",
    "m/s²": "m/s^2",
    "m/s**2": "m/s^2",
    "ft/s²": "ft/s^2",
    "m²/s": "m^2/s",
    "kg/m³": "kg/m^3",
    "N/mm²": "N/mm^2",
    "°C": "C",
    "degC": "C",
    "℃": "C",
    "°F": "F",
    "degF": "F",
    "℉": "F",
    "°R": "R",
    "degR": "R",
    "°": "deg",
    "Pa.s": "Pa*s",
    "Pa·s": "Pa*s",
    "Ω": "ohm",
    "1": "dimensionless",
    "-": "dimensionless",
    "none": "dimensionless",
    "unitless": "dimensionless",
}

UNIT_REGISTRY = MappingProxyType(
    {**{unit: unit for unit in _CANONICAL_UNITS}, **_ALIASES}
)

OFFSET_TEMPERATURE_UNITS = frozenset({"C", "F"})

UNIT_SUFFIXES: tuple[tuple[str, str], ...] = (
    ("_m_s2", "m/s^2"),
    ("_m2_s", "m^2/s"),
    ("_m_s", "m/s"),
    ("_gpa", "GPa"),
    ("_mpa", "MPa"),
    ("_kpa", "kPa"),
    ("_pct", "%"),
    ("_ratio", "dimensionless"),
    ("_deg", "deg"),
    ("_rad", "rad"),
    ("_mm", "mm"),
    ("_cm", "cm"),
    ("_um", "um"),
    ("_in", "in"),
    ("_ft", "ft"),
    ("_pa", "Pa"),
    ("_kn", "kN"),
    ("_nm", "N*m"),
    ("_ms", "ms"),
    ("_hz", "Hz"),
    ("_kg", "kg"),
    ("_kw", "kW"),
    ("_m", "m"),
    ("_n", "N"),
    ("_k", "K"),
    ("_c", "C"),
    ("_s", "s"),
    ("_g", "g"),
    ("_w", "W"),
    ("_j", "J"),
)


def canonical_unit(value: object) -> str | None:
    """Return the canonical unit for an exact registered spelling, otherwise None."""
    if not isinstance(value, str) or not value:
        return None
    return UNIT_REGISTRY.get(value)


def units_equivalent(left: object, right: object) -> bool:
    """Return True when two registered labels denote exactly the same unit."""
    a = canonical_unit(left)
    b = canonical_unit(right)
    return a is not None and a == b


def is_offset_temperature(value: object) -> bool:
    """Return True for Celsius and Fahrenheit temperature scales."""
    return canonical_unit(value) in OFFSET_TEMPERATURE_UNITS


def infer_unit_from_key(metric_key: str) -> str | None:
    """Infer a unit from a metric-key suffix, preserving SI prefix case."""
    if not isinstance(metric_key, str):
        return None
    if metric_key.endswith("_mN"):
        return "mN"
    if metric_key.endswith("_MN"):
        return "MN"
    lowered = metric_key.lower()
    if lowered.endswith("_mn"):
        return None
    for suffix, unit in UNIT_SUFFIXES:
        if lowered.endswith(suffix):
            return unit
    return None


def suffix_problem(metric_key: str) -> str | None:
    """Describe an ambiguous or incorrectly cased unit suffix in a metric key."""
    if not isinstance(metric_key, str):
        return None
    if metric_key.endswith(("_mN", "_MN")):
        return None
    lowered = metric_key.lower()
    if lowered.endswith("_mn"):
        return (
            f"Metric '{metric_key}' has an ambiguous force suffix; "
            "use '_mN' for millinewtons or '_MN' for meganewtons."
        )
    for suffix, unit in UNIT_SUFFIXES:
        if lowered.endswith(suffix):
            actual = metric_key[-len(suffix):]
            if actual in (suffix, "_" + unit):
                return None
            return (
                f"Metric '{metric_key}' has an incorrectly cased unit suffix "
                f"'{actual}'; expected '{suffix}'."
            )
    return None

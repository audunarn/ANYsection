"""Resolve beam-section properties through the solver's own conventions.

ANYfem does not store area, inertias or torsion constant on a beam section; it
resolves them from the profile and its four dimensions through ANYfeSolver
(``StiffenerCrossSection.from_geometry``), so that they cannot diverge from the
conventions the beam elements assume.  ANYsection follows the same rule: it does
not carry a second copy of those formulas.  Without ANYfeSolver installed the
properties are unavailable and :class:`PropertyResolverUnavailable` says so.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:  # pragma: no cover
    from .beams import BeamSection


class PropertyResolverUnavailable(RuntimeError):
    """The solver that owns the beam-section conventions is not importable."""


# key, label, dimension of the SI value (length exponent), unit label per length unit
PROPERTY_ROWS: tuple[tuple[str, str, int | None], ...] = (
    ("area", "Area  A", 2),
    ("Iy", "Second moment  Iy", 4),
    ("Iz", "Second moment  Iz", 4),
    ("J", "Torsion constant  J", 4),
    ("torsion_modulus", "Torsion modulus  Wt", 3),
    ("c_y", "Extreme fibre  c_y", 1),
    ("c_z", "Extreme fibre  c_z", 1),
    ("shear_factor_y", "Shear factor  y", None),
    ("shear_factor_z", "Shear factor  z", None),
)

_LENGTH_SCALE = {"m": 1.0, "mm": 1.0e3}


def resolve_properties(section: "BeamSection", orientation: str = "standing") -> dict[str, float]:
    """Section properties in SI units (m, m^2, m^4) as ANYfem resolves them.

    ``orientation`` only matters for flat bars (see
    :meth:`anysection.beams.BeamSection.anyfem_kwargs`).
    """
    try:
        from anyfesolver import StiffenerCrossSection
    except ImportError as exc:
        raise PropertyResolverUnavailable(
            "Section properties are resolved by ANYfeSolver (StiffenerCrossSection), "
            "which owns the beam conventions. Install ANYfeSolver to see them."
        ) from exc

    kwargs = section.anyfem_kwargs("m", orientation=orientation)
    resolved = StiffenerCrossSection.from_geometry(
        kwargs["profile"],
        float(kwargs.get("web_height", 0.0)),
        float(kwargs.get("web_thickness", 0.0)),
        float(kwargs["flange_width"]),
        float(kwargs["flange_thickness"]),
    )
    return {key: float(getattr(resolved, key)) for key, _label, _dim in PROPERTY_ROWS}


def scale_properties(properties: dict[str, float], units: str) -> dict[str, float]:
    """Express SI properties in ``units`` (``"m"`` or ``"mm"``) of length."""
    k = _LENGTH_SCALE[units]
    return {
        key: properties[key] * k**dim if dim else properties[key]
        for key, _label, dim in PROPERTY_ROWS
        if key in properties
    }


_SUPERSCRIPT = {2: "²", 3: "³", 4: "⁴"}


def property_unit(dimension: int | None, units: str) -> str:
    """Unit text for a quantity of the given length dimension, e.g. ``mm⁴``."""
    if not dimension:
        return ""
    return units if dimension == 1 else units + _SUPERSCRIPT[dimension]

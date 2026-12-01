import builtins

import pytest

from anysection.beams import BeamSection
from anysection.properties import (
    PROPERTY_ROWS,
    PropertyResolverUnavailable,
    property_unit,
    resolve_properties,
    scale_properties,
)

SI = {key: 1.0 for key, _label, _dim in PROPERTY_ROWS}


def test_scale_properties_by_length_dimension():
    mm = scale_properties(SI, "mm")
    assert mm["area"] == pytest.approx(1.0e6)
    assert mm["Iy"] == pytest.approx(1.0e12)
    assert mm["torsion_modulus"] == pytest.approx(1.0e9)
    assert mm["c_y"] == pytest.approx(1.0e3)
    assert mm["shear_factor_y"] == 1.0  # dimensionless
    assert scale_properties(SI, "m") == SI


def test_property_units():
    assert property_unit(4, "mm") == "mm⁴"
    assert property_unit(2, "m") == "m²"
    assert property_unit(1, "mm") == "mm"
    assert property_unit(None, "mm") == ""


def test_missing_solver_fails_closed(monkeypatch):
    real_import = builtins.__import__

    def no_solver(name, *args, **kwargs):
        if name == "anyfesolver":
            raise ImportError("no anyfesolver")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", no_solver)
    section = BeamSection("FL", "Flatbar", 90.0, 30.0, 0.0, 0.0)
    with pytest.raises(PropertyResolverUnavailable, match="ANYfeSolver"):
        resolve_properties(section)


def test_resolution_matches_the_solver_when_installed():
    pytest.importorskip("anyfesolver")
    from anyfesolver import StiffenerCrossSection

    section = BeamSection("EA", "Angle", 98.0, 12.0, 110.0, 12.0)
    resolved = resolve_properties(section)
    reference = StiffenerCrossSection.from_geometry("Angle", 0.098, 0.012, 0.110, 0.012)
    for key, _label, _dim in PROPERTY_ROWS:
        assert resolved[key] == pytest.approx(float(getattr(reference, key)))

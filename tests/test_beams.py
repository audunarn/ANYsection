from pathlib import Path

import pytest

from anysection import BeamSectionCatalog
from anysection.beams import build_beam_catalog

RAW = Path(__file__).parent / "fixtures" / "dlubal_raw_beams"


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    path = tmp_path_factory.mktemp("beams") / "beams.sqlite"
    report = build_beam_catalog(RAW, path)
    return BeamSectionCatalog(path), report


def test_only_representable_profiles_are_kept(built):
    catalog, report = built
    assert catalog.count() == 5
    assert report["kept_by_profile"] == {"T-bar": 1, "Angle": 2, "L-bulb": 1, "Flatbar": 1}
    # I-beams are not representable; lipped angles, a geometrically impossible T
    # and a bulb flat with inconsistent published data are skipped for a stated reason.
    assert report["not_representable_sections"] == 1
    reasons = {(r["category"], r["reason"]) for r in report["skipped"]}
    assert (
        "Bar Sections",
        "no equivalent angle for published A / Iz (inconsistent data)",
    ) in reasons
    assert ("L-Sections, Steel Angles", "lipped angle (no ANYfem profile)") in reasons
    assert ("T-Sections, Steel Tees", "flange not thinner than depth") in reasons


def test_t_bar_web_height_excludes_the_flange(built):
    catalog, _ = built
    section = catalog.get("1/2 HEA 360")
    assert section.profile == "T-bar"
    # overall depth 175 = hw + tf
    assert section.web_height == pytest.approx(175.0 - 17.5)
    assert section.web_height + section.flange_thickness == pytest.approx(175.0)
    assert (section.web_thickness, section.flange_width) == (10.0, 300.0)
    # idealised area vs Dlubal's published 71.40 cm^2 (fillets ignored)
    assert section.area_deviation == pytest.approx(
        (157.5 * 10 + 300 * 17.5) / 7140.0 - 1.0
    )


def test_angles_equal_and_unequal(built):
    catalog, _ = built
    equal = catalog.get("EA 110x110x12")
    assert equal.profile == "Angle"
    assert (equal.web_height, equal.web_thickness) == (98.0, 12.0)
    assert (equal.flange_width, equal.flange_thickness) == (110.0, 12.0)  # b defaults to h
    unequal = catalog.get("L 125x75x10")
    assert (unequal.web_height, unequal.flange_width) == (115.0, 75.0)


def test_flat_bar_is_stored_as_a_web(built):
    catalog, _ = built
    bar = catalog.get("FL 90x30")
    assert bar.profile == "Flatbar"
    assert (bar.web_height, bar.web_thickness) == (90.0, 30.0)  # width, thickness
    assert (bar.flange_width, bar.flange_thickness) == (0.0, 0.0)
    assert bar.area_deviation == pytest.approx(0.0)


def test_anyfem_flat_bar_stands_on_edge_by_default(built):
    catalog, _ = built
    bar = catalog.get("FL 90x30")
    # ANYfem Flatbar = flange_width (y) x flange_thickness (z, web direction):
    # a stiffener on edge is 30 wide and 90 high.
    standing = bar.anyfem_kwargs("mm")
    assert (standing["flange_width"], standing["flange_thickness"]) == (30.0, 90.0)
    assert "web_height" not in standing and "web_thickness" not in standing
    lying = bar.anyfem_kwargs("mm", orientation="flat")
    assert (lying["flange_width"], lying["flange_thickness"]) == (90.0, 30.0)
    with pytest.raises(ValueError):
        bar.anyfem_kwargs(orientation="sideways")
    assert catalog.get("EA 110x110x12").anyfem_kwargs(web_direction=(0, 0, 1))["web_direction"] == (0, 0, 1)


def test_unit_conversion_and_adapters(built):
    catalog, _ = built
    section = catalog.get("EA 110x110x12")
    assert section.dimensions("m")["web_height"] == pytest.approx(0.098)
    kwargs = section.anyfem_kwargs()
    assert kwargs == {
        "name": "EA 110x110x12", "profile": "Angle",
        "web_height": pytest.approx(0.098), "web_thickness": pytest.approx(0.012),
        "flange_width": pytest.approx(0.110), "flange_thickness": pytest.approx(0.012),
    }
    row = catalog.get("FL 90x30").anystructure_row("mm")
    assert row["stf_type"] == ["FB", ""]
    assert row["stf_web_height"] == [90.0, "mm"] and row["stf_web_thk"] == [30.0, "mm"]
    assert row["stf_flange_width"] == [0.0, "mm"]
    assert catalog.get("1/2 HEA 360").anystructure_row()["stf_type"] == ["T", ""]


def test_find_and_ambiguity(built):
    catalog, _ = built
    assert [s.name for s in catalog.find(profile="L-bulb")] == ["HP 240x12"]
    assert [s.name for s in catalog.find(profile="Angle")] == ["EA 110x110x12", "L 125x75x10"]
    assert [s.name for s in catalog.find(contains="HEA")] == ["1/2 HEA 360"]
    assert catalog.find(standard="EN 10058")[0].name == "FL 90x30"
    with pytest.raises(KeyError):
        catalog.get("nope")


def test_catalogue_is_tiny(built):
    _, report = built
    assert report["bytes"] < 100_000


def test_bulb_flat_equivalent_angle_reproduces_area_and_inertia(built):
    from anysection.beams import angle_properties

    catalog, report = built
    hp = catalog.get("HP 240x12")
    assert hp.profile == "L-bulb" and hp.derived
    # the angle keeps the overall height and the web thickness ...
    assert hp.web_height + hp.flange_thickness == pytest.approx(240.0)
    assert hp.web_thickness == 12.0
    # ... and matches Dlubal's published area (37.30 cm^2) and strong-axis inertia
    # (2130 cm^4) exactly
    area, inertia, z_c = angle_properties(hp.web_height, hp.web_thickness, hp.flange_width, hp.flange_thickness)
    assert area == pytest.approx(3730.0, rel=1e-9)
    assert inertia == pytest.approx(2130.0e4, rel=1e-6)
    assert hp.area_deviation == pytest.approx(0.0, abs=1e-9)
    # the centroid is not fitted: it lands near Dlubal's published e_y = 95.7 mm
    # (measured from the bulb end), which independently supports the idealisation
    assert 240.0 - z_c == pytest.approx(95.7, abs=0.04 * 240.0)
    assert 0.5 * hp.web_thickness < hp.flange_thickness and hp.flange_width > hp.web_thickness
    # catalogue geometry is not derived
    assert not catalog.get("FL 90x30").derived and not catalog.get("EA 110x110x12").derived
    err = report["bulb_equivalent_angle_centroid_error"]
    assert err["n"] == 1 and abs(err["median"]) < 0.04


def test_equivalent_angle_rejects_impossible_data():
    from anysection.beams import equivalent_bulb_angle

    assert equivalent_bulb_angle(240.0, 12.0, 3730.0, 2130.0e4) is not None
    assert equivalent_bulb_angle(240.0, 12.0, 3730.0, 1.0e3) is None  # inertia too small for the area
    assert equivalent_bulb_angle(240.0, 12.0, 100.0, 2130.0e4) is None  # area below the web's own
    assert equivalent_bulb_angle(0.0, 12.0, 3730.0, 2130.0e4) is None


def test_l_bulb_adapters(built):
    catalog, _ = built
    hp = catalog.get("HP 240x12")
    kwargs = hp.anyfem_kwargs()
    assert kwargs["profile"] == "L-bulb"
    assert kwargs["web_height"] + kwargs["flange_thickness"] == pytest.approx(0.240)
    row = hp.anystructure_row()
    assert row["stf_type"] == ["L-bulb", ""]
    assert row["stf_web_height"][0] + row["stf_flange_thk"][0] == pytest.approx(0.240)  # total = hw + tf


def test_qualified_name_tells_standards_apart(built):
    catalog, _ = built
    section = catalog.get("EA 110x110x12")
    assert section.qualified_name == "EA 110x110x12 [EA | EN 10056-1]"
    assert section.anyfem_kwargs(name=section.qualified_name)["name"] == section.qualified_name
    from anysection import SectionChoice

    assert SectionChoice(section).anyfem_kwargs()["name"] == section.qualified_name
    bare = type(section)("X", "Flatbar", 10.0, 2.0, 0.0, 0.0)
    assert bare.qualified_name == "X"

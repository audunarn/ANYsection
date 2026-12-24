"""The MCP provider, called directly and through the conformance check."""

from pathlib import Path

import pytest

from anysection import BeamSectionCatalog
from anysection.beams import build_beam_catalog
from anysection.mcp_provider import provider

TARGET = "anysection.mcp_provider:provider"
RAW = Path(__file__).parent / "fixtures" / "dlubal_raw_beams"


@pytest.fixture(scope="module")
def catalogue(tmp_path_factory):
    path = tmp_path_factory.mktemp("mcp") / "beams.sqlite"
    build_beam_catalog(RAW, path)
    return path


@pytest.fixture
def call(catalogue):
    session = provider().open({"resolve_read": lambda name: catalogue.parent / name})
    yield lambda operation, /, **arguments: session.call(operation, {"catalogue": "beams.sqlite", **arguments})
    session.close()


def test_conforms():
    pytest.importorskip("anyxmcp")
    from anyxmcp.check import check_target

    assert check_target("section", TARGET) == []


def test_contents_and_paging(call, catalogue):
    contents = call("catalogue", limit=1)
    assert contents["sections_by_profile"] == {"T-bar": 1, "Angle": 2, "L-bulb": 1, "Flatbar": 1}
    assert contents["meta"]["units"] == "mm" and len(contents["series"]) == 1
    everything = call("search")
    assert everything["total"] == BeamSectionCatalog(catalogue).count() == 5
    assert call("search", limit=2, offset=2)["sections"] == everything["sections"][2:4]


def test_search_by_type_name_and_range(call):
    angles = call("search", profile="Angle", order_by="flange_width_mm")
    assert [row["name"] for row in angles["sections"]] == ["L 125x75x10", "EA 110x110x12"]
    assert call("search", contains="ea 110")["total"] == 1
    ranged = call("search", filters=[{"property": "height_mm", "min": 175, "max": 175}])
    assert [row["name"] for row in ranged["sections"]] == ["1/2 HEA 360"]


def test_one_section(call, catalogue):
    direct = BeamSectionCatalog(catalogue).get("EA 110x110x12")
    result = call("get", name="EA 110x110x12")
    assert result["web_height_mm"] == 98.0 and result["web_thickness_mm"] == 12.0
    assert result["anyfem_m"] == direct.anyfem_kwargs("m", name=direct.qualified_name)
    assert call("get", id=result["id"])["name"] == "EA 110x110x12"


def test_resolved_properties_and_filter(call, catalogue):
    pytest.importorskip("anyfesolver")
    from anysection.properties import resolve_properties

    direct = resolve_properties(BeamSectionCatalog(catalogue).get("EA 110x110x12"))
    result = call("get", name="EA 110x110x12")["properties"]
    assert result["area_m2"] == direct["area"] and result["Iy_m4"] == direct["Iy"]
    # two rectangles: 12 x 98 + 110 x 12 mm
    assert result["area_m2"] == pytest.approx((12 * 98 + 110 * 12) * 1e-6)
    found = call("search", filters=[{"property": "area_m2", "min": direct["area"], "max": direct["area"]}])
    assert [row["name"] for row in found["sections"]] == ["EA 110x110x12"]
    assert found["orientation"] == "standing"


@pytest.mark.parametrize("name, arguments, code", [
    ("get", {"name": "HEB 1"}, "NOT_FOUND"),
    ("get", {}, "BAD_ARGUMENTS"),
    ("search", {"shape": "I"}, "BAD_ARGUMENTS"),
    ("search", {"limit": True}, "BAD_ARGUMENTS"),
    ("search", {"filters": [{"property": "height_mm"}]}, "BAD_ARGUMENTS"),
    ("search", {"catalogue": "none.sqlite"}, "CATALOGUE_NOT_FOUND"),
])
def test_refusals(call, name, arguments, code):
    with pytest.raises(ValueError) as caught:
        call(name, **arguments)
    assert caught.value.code == code


def test_reading_leaves_the_catalogue_unchanged(call, catalogue):
    before = catalogue.read_bytes()
    call("search")
    assert catalogue.read_bytes() == before


def test_without_the_solver_dimensions_remain_and_filters_refuse(call, monkeypatch):
    from anysection import properties

    def unavailable(*args):
        raise properties.PropertyResolverUnavailable("ANYfeSolver is not installed")

    monkeypatch.setattr(properties, "resolve_properties", unavailable)
    result = call("get", name="EA 110x110x12")
    assert result["properties"] is None and result["web_height_mm"] == 98.0
    with pytest.raises(ValueError) as caught:
        call("search", filters=[{"property": "area_m2", "min": 0}])
    assert caught.value.code == "PROPERTY_RESOLVER_UNAVAILABLE"


def _session(folder):
    return provider().open({"resolve_read": lambda name: folder / name})


@pytest.mark.parametrize("name", ["beams#2026.sqlite", "beams%41.sqlite"])
def test_catalogue_file_names_with_uri_characters(catalogue, tmp_path, name):
    (tmp_path / name).write_bytes(catalogue.read_bytes())
    found = _session(tmp_path).call("search", {"catalogue": name})
    assert found["total"] == 5
    assert [item.name for item in tmp_path.iterdir()] == [name]


def test_an_update_still_in_the_wal_is_seen(catalogue, tmp_path):
    import sqlite3

    path = tmp_path / "beams.sqlite"
    path.write_bytes(catalogue.read_bytes())
    writer = sqlite3.connect(path)
    try:
        writer.execute("PRAGMA journal_mode=WAL")
        writer.execute("PRAGMA wal_autocheckpoint=0")
        session = _session(tmp_path)
        arguments = {"catalogue": "beams.sqlite", "contains": "EA 110x110x12"}
        assert session.call("search", arguments)["sections"][0]["web_height_mm"] == 98.0
        before = path.stat()
        writer.execute("UPDATE beam_sections SET hw = 90 WHERE name = 'EA 110x110x12'")
        writer.commit()
        assert (path.stat().st_size, path.stat().st_mtime_ns) == (before.st_size, before.st_mtime_ns)
        assert session.call("search", arguments)["sections"][0]["web_height_mm"] == 90.0
    finally:
        writer.close()


def test_the_cache_holds_one_entry_per_catalogue_file(catalogue, tmp_path):
    import os

    path = tmp_path / "beams.sqlite"
    path.write_bytes(catalogue.read_bytes())
    session = _session(tmp_path)
    for step in range(1, 4):
        status = path.stat()
        os.utime(path, ns=(status.st_atime_ns, status.st_mtime_ns + step * 1_000_000_000))
        assert session.call("search", {"catalogue": "beams.sqlite"})["total"] == 5
    assert len(session._loaded) == 1

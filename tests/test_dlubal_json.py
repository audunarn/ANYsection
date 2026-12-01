import json
from pathlib import Path

from anysection import SectionCatalog
from anysection.importers.dlubal_json import (
    coverage_report,
    html_to_text,
    import_raw_dir,
    iter_sections,
    load_raw,
    parse_series_json,
)

RAW = Path(__file__).parent / "fixtures" / "dlubal_raw"


def _parse_62():
    manifest, payloads = load_raw(RAW)
    entry = next(e for e in manifest["series"] if e["id"] == 62)
    return parse_series_json(payloads[62], entry)


def test_html_to_text_matches_html_importer_notation():
    assert html_to_text("I<sub>y</sub>") == "I_{y}"
    assert html_to_text("cm<sup>4</sup>") == "cm^{4}"
    assert html_to_text("max S<sub>y</sub>") == "max S_{y}"
    assert html_to_text("&alpha;<sub>pl,y</sub>") == "α_{pl,y}"


def test_parse_series_json_properties_and_identity():
    parsed = _parse_62()
    assert [s.name for s in parsed.sections] == ["CE 100x11", "CE 100x12"]
    section = parsed.sections[0]
    assert section.series == "CE"
    assert section.standard == "NBR 15279"
    assert section.manufacturer is None  # Dlubal's "--"
    assert section.region == "Brazil"
    assert section.material == "Steel"
    assert section.manufacturing_type == "Welded"
    assert section.source_url.endswith("/ce-100x11-nbr-15279")
    assert section.value("A") == 13.8
    assert section.property("A").group == "Sectional Area"
    assert section.property("A").unit == "cm^2"
    # solver-style aliases keep working on Dlubal's own symbols
    assert section.value("Iy") == 245.0
    assert section.property("Iy").unit == "cm^4"
    assert section.property("max_S_y").unit == "cm^3"
    assert section.property("i_y").metadata["dlubal_id"] == "j_y"
    assert section.property("A_m").unit == "m^2/m"
    assert section.property("alpha_pl_y").unit is None  # dimensionless "--"


def test_missing_and_non_numeric_values_are_not_stored_but_reported():
    parsed = _parse_62()
    assert "n" not in parsed.sections[0].properties
    assert parsed.unparsed_values == [("CE 100x11", "odd", "see table")]
    # ...but the raw text is kept on the section, not lost.
    assert parsed.sections[0].metadata["non_numeric_values"] == {"q": "see table"}


def test_error_sections_are_skipped_with_reason():
    manifest, payloads = load_raw(RAW)
    parsed = parse_series_json(payloads[63])
    assert parsed.sections == []
    assert parsed.skipped == [("BROKEN 1", "errorMsg: calculation failed")]


def test_import_raw_dir_roundtrip(tmp_path):
    catalog = SectionCatalog(tmp_path / "s.sqlite")
    stats = import_raw_dir(RAW, catalog)
    assert stats == {"series_imported": 2, "sections_written": 2}
    assert catalog.count_sections() == 2
    assert {s.name for s in iter_sections(RAW)} == {"CE 100x11", "CE 100x12"}


def test_coverage_report_flags_gaps():
    report = coverage_report(RAW)
    assert report["series"]["expected"] == 3
    assert report["series"]["captured"] == 2
    assert report["series"]["missing_urls"] == ["series-never-captured"]
    assert report["series"]["flagged_invalid_by_dlubal"] == 1
    assert report["series"]["empty_after_parse"] == ["series-empty"]
    assert report["sections"]["expected_by_dlubal"] == 8
    assert report["sections"]["received_raw"] == 3
    assert report["sections"]["parsed"] == 2
    assert report["sections"]["skipped"] == 1
    assert report["properties"]["unparsed_values"] == 1
    assert report["properties"]["distinct_keys"] >= 8
    json.dumps(report)  # report must be serialisable


def _param(pid, symbol, value, unit="mm"):
    return {"id": pid, "symbol": symbol, "unit": unit, "description": pid, "value": value, "valueJson": value}


def test_reused_symbols_fall_back_to_dlubal_ids_without_losing_data():
    # Real pattern from trapezoidal sheeting: one symbol, several parameters.
    payload = {"seriesTable": {"id": 1, "name": "T", "url": "series-t", "sections": [
        {"id": 1, "name": "T 1", "url": "t-1", "errorMsg": None, "branches": [
            {"name": "Decisive Properties", "parameters": [
                _param("Tr_I_ef_plus", "I<sub>ef</sub><sup>+</sup>", "7.5"),
                _param("Tr_I_ef_minus", "I<sub>ef</sub><sup>-</sup>", "10.2"),
                _param("Tr_L_gr_single", "l<sub>gr</sub>", "0.0"),
                _param("Tr_L_gr_multi", "l<sub>gr</sub>", "1500.0"),
                _param("Tr_A_ef", "A<sub>ef</sub>", "2.84"),
            ]}]},
        # Same series, one duplicate has no value: keys must not change.
        {"id": 2, "name": "T 2", "url": "t-2", "errorMsg": None, "branches": [
            {"name": "Decisive Properties", "parameters": [
                _param("Tr_L_gr_single", "l<sub>gr</sub>", "--"),
                _param("Tr_L_gr_multi", "l<sub>gr</sub>", "900.0"),
                _param("Tr_A_ef", "A<sub>ef</sub>", "3.0"),
            ]}]},
    ]}}
    parsed = parse_series_json(payload)
    first, second = parsed.sections
    assert first.value("Tr_I_ef_plus") == 7.5
    assert first.value("Tr_I_ef_minus") == 10.2
    assert first.value("Tr_L_gr_single") == 0.0
    assert first.value("Tr_L_gr_multi") == 1500.0
    assert first.value("A_ef") == 2.84  # unique symbols keep the symbol key
    assert "l_gr" not in first.properties and "I_ef" not in first.properties
    assert second.value("Tr_L_gr_multi") == 900.0
    assert "Tr_L_gr_single" not in second.properties
    assert parsed.key_collisions == []


def test_descriptions_are_unescaped_including_double_escaped_markup():
    payload = {"seriesTable": {"id": 1, "name": "T", "url": "series-t", "sections": [
        {"id": 1, "name": "T 1", "url": "t-1", "errorMsg": None, "branches": [
            {"name": "Plasticity", "parameters": [
                {"id": "N_pl_S235", "symbol": "N<sub>pl</sub>", "unit": "kN", "value": "1.0", "valueJson": "1.0",
                 "description": "Limit for f&lt;sub&gt;y&lt;/sub&gt;=235 N/mm&lt;sup&gt;2&lt;/sup&gt;"},
                {"id": "x", "symbol": "x", "unit": "mm", "value": "2.0", "valueJson": "2.0",
                 "description": "length of introduction a &gt; 130 mm"}]}]}]}}
    props = parse_series_json(payload).sections[0].properties
    assert props["N_pl"].name == "Limit for f_{y}=235 N/mm^{2}"
    assert props["x"].name == "length of introduction a > 130 mm"

"""Offline importer for Dlubal cross-section data captured as raw JSON.

Dlubal's cross-section API only answers requests made from its own web page,
so the crawl runs in a browser (tools/dlubal_browser_extract.js) and the raw
responses are saved under a directory laid out as::

    <raw_dir>/manifest.json        series listing with Dlubal's expected counts
    <raw_dir>/series/<id>.json     one GetSeriesTableJson response per series

This module turns that directory into Section objects and reports how complete
the capture is against the manifest.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
import html as html_module
import json
from pathlib import Path
import re
from typing import Any, Iterator

from ..catalog import SectionCatalog
from ..model import Section, SectionProperty, normalize_property_key
from .dlubal import _normalize_unit, _parse_number

SITE = "https://www.dlubal.com/en/cross-section-properties/"

_NO_VALUE_MARKERS = {"", "--", "-", "n/a"}


def html_to_text(fragment: str | None) -> str:
    """Render Dlubal's symbol/unit markup (<sub>, <sup>) as plain text.

    Matches the notation used by the HTML importer: ``I<sub>y</sub>`` -> ``I_{y}``.
    """
    text = fragment or ""
    text = re.sub(r"<sub>(.*?)</sub>", r"_{\1}", text, flags=re.S)
    text = re.sub(r"<sup>(.*?)</sup>", r"^{\1}", text, flags=re.S)
    text = re.sub(r"<[^>]+>", "", text)
    text = html_module.unescape(text).replace("\xa0", " ")
    return re.sub(r"\s+", " ", text).strip()


def _unit(fragment: str | None) -> str | None:
    text = html_to_text(fragment)
    if text in _NO_VALUE_MARKERS:
        return None
    return _normalize_unit(text)


@dataclass(slots=True)
class SeriesParse:
    """Result of parsing one series payload."""

    sections: list[Section] = field(default_factory=list)
    skipped: list[tuple[str, str]] = field(default_factory=list)  # (section name, reason)
    unparsed_values: list[tuple[str, str, str]] = field(default_factory=list)  # (section, id, raw)
    # Symbol key shared by several parameters; the Dlubal id was used instead.
    id_fallbacks: list[tuple[str, str]] = field(default_factory=list)  # (section, symbol key)
    # Unresolved: two parameters still ended up on one key (data would be lost).
    key_collisions: list[tuple[str, str]] = field(default_factory=list)  # (section, key)


def parse_series_json(
    payload: dict[str, Any],
    manifest_entry: dict[str, Any] | None = None,
) -> SeriesParse:
    """Parse one ``GetSeriesTableJson`` response into Section objects."""
    table = payload.get("seriesTable") or {}
    entry = manifest_entry or {}
    result = SeriesParse()

    series_name = (table.get("name") or entry.get("name") or "").strip() or None
    standard = _clean(table.get("standard") or entry.get("standard"))
    manufacturer = _clean(table.get("manufacturer") or entry.get("manufacturer"))
    series_url = SITE + (table.get("url") or entry.get("url") or "")
    group_name = entry.get("sectionName") or ""
    material = group_name.rsplit("-", 1)[-1].strip() or None

    for raw in table.get("sections") or []:
        name = (raw.get("name") or "").strip()
        label = name or f"<id {raw.get('id')}>"
        if raw.get("errorMsg"):
            result.skipped.append((label, f"errorMsg: {raw['errorMsg']}"))
            continue
        if not name:
            result.skipped.append((label, "no name"))
            continue

        detail_url = SITE + raw["url"] if raw.get("url") else series_url
        section = Section(
            name=name,
            series=series_name,
            standard=standard,
            manufacturer=manufacturer,
            region=_clean(entry.get("region")),
            shape=_clean(entry.get("shape")),
            manufacturing_type=_clean(
                table.get("manufacturingName") or entry.get("manufacturingName")
            ),
            material=material,
            source="Dlubal",
            source_url=detail_url,
            metadata={
                "source_series_url": series_url,
                "dlubal_series_id": table.get("id"),
                "dlubal_section_id": raw.get("id"),
                "dlubal_category_id": table.get("categoryId"),
                "series_description": table.get("description"),
                # Dlubal's own flag; flagged series still carry full data
                # (they appear to be withdrawn standards).
                "dlubal_series_is_valid": entry.get("isValid"),
            },
        )

        # Dlubal reuses a symbol for different parameters (e.g. trapezoidal
        # sheeting has "l_gr" for both single- and multi-span, and the sign in
        # I_ef+/I_ef- is lost in normalisation). Counting over every parameter,
        # whether or not it has a value, keeps keys identical across a series.
        symbol_keys = Counter(
            normalize_property_key(html_to_text(p.get("symbol")) or str(p.get("id")))
            for b in raw.get("branches") or []
            for p in b.get("parameters") or []
        )

        for branch in raw.get("branches") or []:
            group = (branch.get("name") or "").strip() or None
            for param in branch.get("parameters") or []:
                value_text = (param.get("valueJson") or param.get("value") or "").strip()
                if value_text.lower() in _NO_VALUE_MARKERS:
                    continue
                value = _parse_number(value_text)
                symbol = html_to_text(param.get("symbol")) or str(param.get("id"))
                key = normalize_property_key(symbol)
                if symbol_keys[key] > 1:
                    result.id_fallbacks.append((name, key))
                    key = normalize_property_key(str(param.get("id")))
                if value is None:
                    # e.g. "+∞" plastic shape factors, buckling-curve letters.
                    # Not numeric, so not a SectionProperty, but kept verbatim.
                    result.unparsed_values.append((name, str(param.get("id")), value_text))
                    section.metadata.setdefault("non_numeric_values", {})[key] = value_text
                    continue
                if key in section.properties:
                    result.key_collisions.append((name, key))
                section.add_property(
                    SectionProperty(
                        key=key,
                        symbol=symbol,
                        name=_description(param.get("description")) or symbol,
                        group=group,
                        value=value,
                        unit=_unit(param.get("unit")),
                        source="Dlubal",
                        source_url=detail_url,
                        raw_value=value_text,
                        metadata={"dlubal_id": param.get("id")},
                    )
                )

        if section.properties:
            result.sections.append(section)
        else:
            result.skipped.append((name, "no numeric properties"))

    return result


def load_raw(raw_dir: str | Path) -> tuple[dict[str, Any], dict[int, dict[str, Any]]]:
    """Load the manifest and the series payloads present in ``raw_dir``."""
    raw_dir = Path(raw_dir)
    manifest = json.loads((raw_dir / "manifest.json").read_text(encoding="utf-8"))
    payloads: dict[int, dict[str, Any]] = {}
    for path in sorted((raw_dir / "series").glob("*.json")):
        payloads[int(path.stem)] = json.loads(path.read_text(encoding="utf-8"))
    return manifest, payloads


def iter_sections(raw_dir: str | Path) -> Iterator[Section]:
    manifest, payloads = load_raw(raw_dir)
    entries = {entry["id"]: entry for entry in manifest["series"]}
    for series_id, payload in payloads.items():
        yield from parse_series_json(payload, entries.get(series_id)).sections


def import_raw_dir(raw_dir: str | Path, catalog: SectionCatalog) -> dict[str, int]:
    """Parse every captured series and write it to the catalogue."""
    manifest, payloads = load_raw(raw_dir)
    entries = {entry["id"]: entry for entry in manifest["series"]}
    written = 0
    for series_id, payload in payloads.items():
        parsed = parse_series_json(payload, entries.get(series_id))
        count = catalog.upsert_many(parsed.sections)
        catalog.record_scrape(
            SITE + (payload.get("seriesTable") or {}).get("url", f"id-{series_id}"),
            status="ok" if count else "error",
            section_count=count,
            message=None if count else "No section property rows found",
        )
        written += count
    return {"series_imported": len(payloads), "sections_written": written}


def coverage_report(raw_dir: str | Path) -> dict[str, Any]:
    """Compare the captured data against Dlubal's own manifest.

    Reports series and section coverage per category, the distinct property
    symbols seen, and anything the parser could not handle, so unusual series
    families that need special treatment stand out.
    """
    manifest, payloads = load_raw(raw_dir)
    entries = {entry["id"]: entry for entry in manifest["series"]}
    categories = {c["id"]: c for c in manifest["categories"]}

    per_category: dict[int, dict[str, int]] = defaultdict(
        lambda: Counter(series_expected=0, series_captured=0, sections_expected=0,
                        sections_parsed=0, sections_skipped=0)
    )
    symbols: dict[str, Counter] = defaultdict(Counter)  # key -> Counter of (symbol, unit, group)
    series_signatures: dict[int, frozenset[str]] = {}
    skipped: list[dict[str, Any]] = []
    count_mismatch: list[dict[str, Any]] = []
    unparsed: list[dict[str, Any]] = []
    collisions: Counter[str] = Counter()
    fallbacks: Counter[str] = Counter()
    fallback_series: set[str] = set()
    empty_series: list[int] = []

    for entry in manifest["series"]:
        stats = per_category[entry["categoryId"]]
        stats["series_expected"] += 1
        stats["sections_expected"] += entry.get("expectedSections") or 0

    for series_id, payload in payloads.items():
        entry = entries.get(series_id, {})
        stats = per_category[entry.get("categoryId", -1)]
        stats["series_captured"] += 1
        parsed = parse_series_json(payload, entry)
        stats["sections_parsed"] += len(parsed.sections)
        stats["sections_skipped"] += len(parsed.skipped)

        if not parsed.sections:
            empty_series.append(series_id)
        expected = entry.get("expectedSections")
        raw_count = len((payload.get("seriesTable") or {}).get("sections") or [])
        if expected is not None and raw_count != expected:
            count_mismatch.append(
                {"series_id": series_id, "url": entry.get("url"),
                 "expected": expected, "received": raw_count}
            )
        for name, reason in parsed.skipped:
            skipped.append({"series_id": series_id, "section": name, "reason": reason})
        for name, dlubal_id, raw in parsed.unparsed_values:
            unparsed.append({"series_id": series_id, "section": name, "id": dlubal_id, "raw": raw})
        for _, key in parsed.key_collisions:
            collisions[key] += 1
        if parsed.id_fallbacks:
            fallback_series.add(entry.get("url") or str(series_id))
            for _, key in set(parsed.id_fallbacks):
                fallbacks[key] += 1

        keys: set[str] = set()
        for section in parsed.sections:
            for prop in section.properties.values():
                keys.add(prop.key)
                symbols[prop.key][(prop.symbol, prop.unit, prop.group)] += 1
        series_signatures[series_id] = frozenset(keys)

    # Families: series grouped by identical property sets
    families: Counter[frozenset[str]] = Counter(series_signatures.values())
    family_rows = []
    for signature, n_series in families.most_common():
        members = [sid for sid, sig in series_signatures.items() if sig == signature]
        family_rows.append(
            {"series": n_series, "properties": len(signature),
             "example_series": [entries.get(sid, {}).get("url") for sid in members[:3]]}
        )

    missing = [e["url"] for e in manifest["series"] if e["id"] not in payloads]
    return {
        "series": {
            "expected": len(manifest["series"]),
            "captured": len(payloads),
            "missing": len(missing),
            "missing_urls": missing[:50],
            "flagged_invalid_by_dlubal": sum(
                1 for e in manifest["series"] if e.get("isValid") is False
            ),
            "empty_after_parse": [entries.get(s, {}).get("url", s) for s in empty_series],
        },
        "sections": {
            "expected_by_dlubal": sum(e.get("expectedSections") or 0 for e in manifest["series"]),
            "received_raw": sum(
                len((p.get("seriesTable") or {}).get("sections") or []) for p in payloads.values()
            ),
            "parsed": sum(s["sections_parsed"] for s in per_category.values()),
            "skipped": len(skipped),
            "count_mismatch_series": count_mismatch[:50],
        },
        "properties": {
            "distinct_keys": len(symbols),
            "keys_with_multiple_symbol_unit_group": sorted(
                key for key, forms in symbols.items() if len(forms) > 1
            ),
            "key_collisions_within_a_section": dict(collisions.most_common(20)),
            "symbol_keys_resolved_by_dlubal_id": dict(fallbacks.most_common(30)),
            "series_using_id_keys": sorted(fallback_series)[:50],
            "unparsed_values": len(unparsed),
            "unparsed_examples": unparsed[:20],
        },
        "families": {
            "distinct_property_sets": len(family_rows),
            "largest": family_rows[:15],
            "rarest": family_rows[-15:] if len(family_rows) > 15 else [],
        },
        "by_category": {
            categories.get(cid, {}).get("description", str(cid)): dict(stats)
            for cid, stats in sorted(per_category.items())
        },
        "skipped_examples": skipped[:20],
    }


def _description(value: Any) -> str | None:
    # A few EC3 descriptions carry double-escaped markup (&lt;sub&gt;y&lt;/sub&gt;).
    text = re.sub(r"&lt;(/?)(sub|sup)&gt;", r"<\1\2>", str(value or ""))
    return _clean(html_to_text(text))


def _clean(value: Any) -> str | None:
    text = (str(value) if value is not None else "").strip()
    return None if text in _NO_VALUE_MARKERS else text

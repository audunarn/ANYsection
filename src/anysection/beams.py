"""Compact beam-section catalogue for ANYfem / ANYstructure.

ANYfem defines a beam section by a profile type and four dimensions, and
recomputes area, inertias and torsion constant from them (ANYmesh
``StiffenerCrossSection.from_geometry``) so those cannot diverge from the beam
element conventions.  A catalogue therefore only has to supply that definition:

=========  =========================================================
profile    dimensions stored
=========  =========================================================
T-bar      web_height hw, web_thickness tw, flange_width b, flange_thickness tf
Angle      hw, tw, b, tf  (web ``tw x hw`` plus a flange ``b x tf`` on top)
L-bulb     hw, tw, b, tf  -- the *equivalent angle* of a bulb flat (see below)
Flatbar    a web only: web_height hw = bar width, web_thickness tw = thickness
=========  =========================================================

For T-bar and Angle the profile's overall height is ``hw + tf`` (the flange sits
on top of the web), so a rolled section of overall depth ``h`` gives
``hw = h - tf``.  Dimensions are stored in millimetres.

ANYfem's ``Flatbar`` is a single rectangle ``flange_width`` (local y) by
``flange_thickness`` (local z, the web direction).  A flat-bar stiffener stands
on edge, so the catalogue's bar width becomes ``flange_thickness`` and its
thickness becomes ``flange_width`` (see :meth:`BeamSection.anyfem_kwargs`).

Bulb flats have no rectangular geometry, so ANYfem's ``L-bulb`` takes an
equivalent angle.  Here it is the angle that keeps the bulb flat's overall height
and web thickness and reproduces its published area and strong-axis moment of
inertia exactly (two unknowns, flange width and thickness, two conditions); see
:func:`equivalent_bulb_angle`.  Entries produced this way have ``derived=True``.
Their centroid is not fitted, so its agreement with the published centroid is an
independent check of the idealisation (reported by the build).

``area_deviation`` is the area of that rectangle idealisation relative to the
published section area (``idealised / published - 1``); it makes the cost of
ignoring fillets and flange taper visible to a consumer.  It is a build-time
quality figure, not an input to any calculation.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
from typing import Any, Iterator
from urllib.parse import quote

_SCHEMA_VERSION = 2
SITE = "https://www.dlubal.com/en/cross-section-properties/"

PROFILES = ("T-bar", "Angle", "L-bulb", "Flatbar")
_ANYSTRUCTURE_TYPE = {"T-bar": "T", "Angle": "L", "L-bulb": "L-bulb", "Flatbar": "FB"}
_UNIT_SCALE = {"mm": 1.0, "m": 1.0e-3}


@dataclass(frozen=True, slots=True)
class BeamSection:
    """One catalogue entry, dimensions in millimetres."""

    name: str
    profile: str
    web_height: float
    web_thickness: float
    flange_width: float
    flange_thickness: float
    series: str | None = None
    standard: str | None = None
    manufacturer: str | None = None
    region: str | None = None
    material: str | None = None
    area_deviation: float | None = None
    source_url: str | None = None
    # True when the dimensions are a fitted equivalent (bulb flats), not catalogue geometry.
    derived: bool = False

    @property
    def qualified_name(self) -> str:
        """``name [series | standard]``: catalogue names repeat across standards.

        ANYfem keys beam sections by name and ``AddBeamSection`` updates in place,
        so use this (or your own unique name) when adding to a project.
        """
        origin = " | ".join(part for part in (self.series, self.standard) if part)
        return f"{self.name} [{origin}]" if origin else self.name

    def dimensions(self, units: str = "m") -> dict[str, float]:
        """The four dimensions in ``units`` (``"m"`` or ``"mm"``)."""
        k = _UNIT_SCALE[units]
        return {
            "web_height": self.web_height * k,
            "web_thickness": self.web_thickness * k,
            "flange_width": self.flange_width * k,
            "flange_thickness": self.flange_thickness * k,
        }

    def anyfem_kwargs(
        self,
        units: str = "m",
        *,
        orientation: str = "standing",
        web_direction: tuple[float, float, float] | None = None,
        name: str | None = None,
    ) -> dict[str, Any]:
        """Keyword arguments for ``anyfem.model.sections.BeamSection`` (minus material).

        ``name`` defaults to the catalogue name, which is not unique across
        standards; see :attr:`qualified_name`.

        ``orientation`` only matters for flat bars.  ANYfem's ``Flatbar`` is one
        rectangle ``flange_width`` (local y) x ``flange_thickness`` (local z, the
        direction the web stands in), so a bar standing on edge -- the stiffener
        case -- is ``flange_width = thickness, flange_thickness = bar width``.
        ``"flat"`` gives the bar lying on its wide face instead.

        T-bar, Angle and L-bulb map one to one.  Pass ``web_direction`` for angles: ANYfem
        otherwise falls back to a heuristic that leaves asymmetric sections
        unconstrained.
        """
        if orientation not in ("standing", "flat"):
            raise ValueError("orientation must be 'standing' or 'flat'")
        d = self.dimensions(units)
        kwargs: dict[str, Any] = {"name": name or self.name, "profile": self.profile}
        if self.profile == "Flatbar":
            width, thickness = d["web_height"], d["web_thickness"]
            standing = orientation == "standing"
            kwargs["flange_width"] = thickness if standing else width
            kwargs["flange_thickness"] = width if standing else thickness
        else:
            kwargs.update(d)
        if web_direction is not None:
            kwargs["web_direction"] = tuple(web_direction)
        return kwargs

    def anystructure_row(self, units: str = "m") -> dict[str, Any]:
        """Dict in the shape ANYstructure's section reader produces.

        A flat bar is a web there (height = bar width), which is exactly how it
        is stored here.
        """
        d = self.dimensions(units)
        return {
            "stf_web_height": [d["web_height"], units],
            "stf_web_thk": [d["web_thickness"], units],
            "stf_flange_width": [d["flange_width"], units],
            "stf_flange_thk": [d["flange_thickness"], units],
            "stf_type": [_ANYSTRUCTURE_TYPE[self.profile], ""],
        }


@dataclass(frozen=True, slots=True)
class SectionChoice:
    """A section picked from the catalogue, with the choices that shape its definition.

    This is what a consumer (ANYfem) receives from the library dialog.  Everything
    is SI: ``anyfem_kwargs`` are metres.
    """

    section: BeamSection
    orientation: str = "standing"  # flat bars only: "standing" on edge or "flat"

    def anyfem_kwargs(
        self,
        *,
        web_direction: tuple[float, float, float] | None = None,
        name: str | None = None,
    ) -> dict[str, Any]:
        """Keyword arguments for ``anyfem.model.sections.BeamSection`` (minus material).

        The name defaults to :attr:`BeamSection.qualified_name`, so two sections of
        the same designation from different standards do not overwrite each other
        in an ANYfem project.
        """
        return self.section.anyfem_kwargs(
            "m",
            orientation=self.orientation,
            web_direction=web_direction,
            name=name or self.section.qualified_name,
        )

    def properties(self) -> dict[str, float]:
        """Resolved properties in SI units; needs ANYfeSolver (see ``anysection.properties``)."""
        from .properties import resolve_properties

        return resolve_properties(self.section, self.orientation)


def default_catalog_path() -> Path | None:
    """First existing catalogue: ``$ANYSECTION_BEAM_DB``, the bundled one, then ``./``."""
    import os

    candidates = []
    if os.environ.get("ANYSECTION_BEAM_DB"):
        candidates.append(Path(os.environ["ANYSECTION_BEAM_DB"]))
    candidates.append(Path(__file__).parent / "data" / "beam_sections.sqlite")
    candidates.append(Path("beam_sections.sqlite"))
    return next((c for c in candidates if c.is_file()), None)


class BeamSectionCatalog:
    """Read access to a catalogue built by :func:`build_beam_catalog`."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        if not self.path.exists():
            raise FileNotFoundError(self.path)

    def _connect(self) -> sqlite3.Connection:
        # Percent-encoded: '#' or '?' in a file name would cut off mode=ro.
        connection = sqlite3.connect(f"file:{quote(self.path.as_posix(), safe='/:')}?mode=ro", uri=True)
        connection.row_factory = sqlite3.Row
        return connection

    def count(self) -> int:
        with self._connect() as c:
            return int(c.execute("SELECT COUNT(*) FROM beam_sections").fetchone()[0])

    def find(
        self,
        *,
        name: str | None = None,
        profile: str | None = None,
        series: str | None = None,
        standard: str | None = None,
        contains: str | None = None,
        limit: int | None = None,
    ) -> list[BeamSection]:
        where, args = [], []
        for column, value in (
            ("b.name", name),
            ("b.profile", profile),
            ("s.name", series),
            ("s.standard", standard),
        ):
            if value is not None:
                where.append(f"{column} = ? COLLATE NOCASE")
                args.append(value)
        if contains is not None:
            where.append("b.name LIKE ?")
            args.append(f"%{contains}%")
        sql = _SELECT + (" WHERE " + " AND ".join(where) if where else "")
        sql += " ORDER BY s.standard, s.name, b.id"
        if limit is not None:
            sql += " LIMIT ?"
            args.append(int(limit))
        with self._connect() as c:
            return [_hydrate(row) for row in c.execute(sql, args)]

    def get(self, name: str, *, series: str | None = None, standard: str | None = None) -> BeamSection:
        """One section by name; ambiguous names must be narrowed by series/standard."""
        matches = self.find(name=name, series=series, standard=standard)
        if not matches:
            raise KeyError(f"No beam section {name!r}")
        if len(matches) > 1:
            options = sorted({f"{m.series} | {m.standard}" for m in matches})
            raise KeyError(
                f"Beam section {name!r} is ambiguous ({len(matches)} matches); "
                f"narrow by series/standard: {options[:6]}"
            )
        return matches[0]

    def standards(self, profile: str | None = None) -> list[str]:
        sql = (
            "SELECT DISTINCT s.standard FROM series s JOIN beam_sections b ON b.series_id = s.id"
            + (" WHERE b.profile = ?" if profile else "")
            + " ORDER BY s.standard"
        )
        with self._connect() as c:
            return [r[0] for r in c.execute(sql, [profile] if profile else []) if r[0]]

    def meta(self) -> dict[str, str]:
        with self._connect() as c:
            return {r["key"]: r["value"] for r in c.execute("SELECT key, value FROM meta")}

    def series_list(self) -> list[dict[str, Any]]:
        with self._connect() as c:
            rows = c.execute(
                "SELECT s.name, s.standard, s.manufacturer, s.region, s.material, "
                "COUNT(b.id) AS sections, MIN(b.profile) AS profile "
                "FROM series s JOIN beam_sections b ON b.series_id = s.id "
                "GROUP BY s.id ORDER BY s.standard, s.name"
            )
            return [dict(r) for r in rows]


_SELECT = (
    "SELECT b.name, b.profile, b.hw, b.tw, b.b, b.tf, b.area_dev, b.slug, b.derived, "
    "s.name AS series, s.standard, s.manufacturer, s.region, s.material "
    "FROM beam_sections b JOIN series s ON s.id = b.series_id"
)


def _hydrate(row: sqlite3.Row) -> BeamSection:
    return BeamSection(
        name=row["name"],
        profile=row["profile"],
        web_height=row["hw"],
        web_thickness=row["tw"],
        flange_width=row["b"],
        flange_thickness=row["tf"],
        series=row["series"],
        standard=row["standard"],
        manufacturer=row["manufacturer"],
        region=row["region"],
        material=row["material"],
        area_deviation=row["area_dev"],
        source_url=SITE + row["slug"] if row["slug"] else None,
        derived=bool(row["derived"]),
    )


# --------------------------------------------------------------------------
# Build from the raw Dlubal JSON capture
# --------------------------------------------------------------------------


def idealised_area(profile: str, hw: float, tw: float, b: float, tf: float) -> float:
    """Area of the rectangle idealisation (same rectangles as ANYfem's)."""
    if profile == "Flatbar":
        return hw * tw  # a web-only profile
    return hw * tw + b * tf


def angle_properties(hw: float, tw: float, b: float, tf: float) -> tuple[float, float, float]:
    """Area, strong-axis inertia about the centroid, and centroid height of an angle.

    The angle is the web ``tw x hw`` standing from the attachment line plus a
    flange ``b x tf`` on top, the same rectangles ANYfem uses.  The centroid height
    is measured from the attachment line (the web foot).
    """
    a_web, a_flange = tw * hw, b * tf
    area = a_web + a_flange
    z_web, z_flange = hw / 2.0, hw + tf / 2.0
    z_c = (a_web * z_web + a_flange * z_flange) / area
    inertia = (
        tw * hw**3 / 12.0 + a_web * (z_web - z_c) ** 2
        + b * tf**3 / 12.0 + a_flange * (z_flange - z_c) ** 2
    )
    return area, inertia, z_c


def equivalent_bulb_angle(
    height: float, web_thickness: float, area: float, inertia: float
) -> tuple[float, float, float, float] | None:
    """Equivalent angle ``(hw, tw, b, tf)`` of a bulb flat, or ``None``.

    Keeps the overall ``height`` and ``web_thickness`` and chooses flange width
    and thickness so that area and the strong-axis moment of inertia about the
    centroid match the published values exactly.  Given the flange thickness the
    area fixes the flange width, which leaves one equation in one unknown; it is
    solved by bracketing and bisection.  ``None`` means no angle with a flange
    wider than the web reproduces the pair, which in practice flags inconsistent
    published data.  If several solutions exist the thinnest flange is taken.
    """
    if min(height, web_thickness, area, inertia) <= 0.0:
        return None

    def residual(tf: float) -> float | None:
        hw = height - tf
        flange_area = area - web_thickness * hw
        if hw <= 0.0 or flange_area <= 0.0:
            return None
        b = flange_area / tf
        if b <= web_thickness:
            return None
        return angle_properties(hw, web_thickness, b, tf)[1] - inertia

    steps = 4000
    previous: tuple[float, float] | None = None
    for i in range(1, steps):
        tf = 0.6 * height * i / steps
        value = residual(tf)
        if value is None:
            previous = None
            continue
        if previous is not None and previous[1] * value < 0.0:
            lo, hi = previous[0], tf
            lo_value = previous[1]
            for _ in range(100):
                mid = 0.5 * (lo + hi)
                mid_value = residual(mid)
                if mid_value is None:
                    break
                if lo_value * mid_value <= 0.0:
                    hi = mid
                else:
                    lo, lo_value = mid, mid_value
            tf = 0.5 * (lo + hi)
            hw = height - tf
            return hw, web_thickness, (area - web_thickness * hw) / tf, tf
        previous = (tf, value)
    return None


def _dimension(parameters: dict[str, str], key: str) -> float | None:
    raw = (parameters.get(key) or "").strip()
    try:
        value = float(raw)
    except ValueError:
        return None
    return value if value > 0.0 else None


def classify(
    category: str,
    shape: str,
    parameters: dict[str, str],
    published: dict[str, float] | None = None,
) -> tuple[str, tuple[float, float, float, float]] | str:
    """Map a Dlubal section to ``(profile, (hw, tw, b, tf))`` or a skip reason.

    ``published`` carries Dlubal's own area ``A`` (mm^2) and strong-axis inertia
    ``Iz`` (mm^4); only the bulb-flat equivalent angle needs them.
    """
    if category.startswith("T-Sections"):
        h, b, tw, tf = (_dimension(parameters, k) for k in ("h", "b", "t_w", "t_f"))
        if None in (h, b, tw, tf):
            return "missing T dimension"
        if h <= tf:
            return "flange not thinner than depth"
        return "T-bar", (h - tf, tw, b, tf)

    if category.startswith("L-Sections"):
        if "lipped" in shape.lower():
            return "lipped angle (no ANYfem profile)"
        h, t = _dimension(parameters, "h"), _dimension(parameters, "t")
        b = _dimension(parameters, "b") or h  # equal-leg angles list only "h"
        if None in (h, t, b):
            return "missing angle dimension"
        if h <= t:
            return "leg not thicker than thickness"
        return "Angle", (h - t, t, b, t)

    if category.startswith("Bar Sections") and shape == "Flat bars":
        b, t = _dimension(parameters, "b"), _dimension(parameters, "t")
        if None in (b, t):
            return "missing flat bar dimension"
        return "Flatbar", (b, t, 0.0, 0.0)  # bar width as web height

    if category.startswith("Bar Sections") and shape == "Bulb flats":
        # Dlubal draws the bulb flat lying down: "b" is the overall depth, "t" the
        # web thickness, and the strong axis is its "z" axis.
        height, web = _dimension(parameters, "b"), _dimension(parameters, "t")
        area, inertia = (published or {}).get("A"), (published or {}).get("Iz")
        if None in (height, web) or not area or not inertia:
            return "missing bulb flat dimension or property"
        fit = equivalent_bulb_angle(height, web, area, inertia)
        if fit is None:
            return "no equivalent angle for published A / Iz (inconsistent data)"
        return "L-bulb", fit

    return "profile not representable"


def _iter_series(raw_dir: Path) -> Iterator[tuple[dict[str, Any], dict[str, Any]]]:
    manifest = json.loads((raw_dir / "manifest.json").read_text(encoding="utf-8"))
    entries = {e["id"]: e for e in manifest["series"]}
    categories = {c["id"]: c["description"] for c in manifest["categories"]}
    for path in sorted((raw_dir / "series").glob("*.json")):
        entry = dict(entries[int(path.stem)])
        entry["category"] = categories.get(entry["categoryId"], "")
        yield entry, json.loads(path.read_text(encoding="utf-8"))


# Dlubal property id -> (key, factor to mm^2 / mm^4 / mm)
_PUBLISHED = {"A": ("A", 1.0e2), "I_z": ("Iz", 1.0e4), "I_y": ("Iy", 1.0e4), "e_y": ("e_y", 1.0)}


def _geometry(section: dict[str, Any]) -> tuple[dict[str, str], dict[str, float]]:
    """Geometry parameters (as text) and published properties in mm units."""
    geometry: dict[str, str] = {}
    published: dict[str, float] = {}
    for branch in section.get("branches") or []:
        for param in branch.get("parameters") or []:
            value = (param.get("valueJson") or param.get("value") or "").strip()
            if branch.get("name") == "Geometry":
                geometry[param["id"]] = value
            elif param.get("id") in _PUBLISHED:
                key, factor = _PUBLISHED[param["id"]]
                try:
                    published[key] = float(value) * factor
                except ValueError:
                    pass
    return geometry, published


def _clean(value: Any) -> str | None:
    text = (str(value) if value is not None else "").strip()
    return None if text in {"", "--", "-"} else text


def build_beam_catalog(raw_dir: str | Path, out_path: str | Path) -> dict[str, Any]:
    """Build the compact catalogue and return a quality report."""
    raw_dir, out_path = Path(raw_dir), Path(out_path)
    if out_path.exists():
        out_path.unlink()
    out_path.parent.mkdir(parents=True, exist_ok=True)

    connection = sqlite3.connect(out_path)
    connection.executescript(
        """
        CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE series (
            id INTEGER PRIMARY KEY, name TEXT, standard TEXT, manufacturer TEXT,
            region TEXT, material TEXT
        );
        CREATE TABLE beam_sections (
            id INTEGER PRIMARY KEY,
            series_id INTEGER NOT NULL REFERENCES series(id),
            name TEXT NOT NULL,
            profile TEXT NOT NULL,
            hw REAL NOT NULL, tw REAL NOT NULL, b REAL NOT NULL, tf REAL NOT NULL,
            area_dev REAL,
            slug TEXT,
            derived INTEGER NOT NULL DEFAULT 0
        );
        CREATE INDEX idx_beam_name ON beam_sections(name);
        CREATE INDEX idx_beam_profile ON beam_sections(profile);
        CREATE INDEX idx_beam_series ON beam_sections(series_id);
        """
    )

    stats: Counter[str] = Counter()
    skipped: Counter[tuple[str, str]] = Counter()  # (category, reason)
    deviations: dict[tuple[str, str], list[float]] = defaultdict(list)
    worst: list[tuple[float, str, str]] = []
    seen_series: dict[int, int] = {}
    bulb_centroid: list[float] = []

    for entry, payload in _iter_series(raw_dir):
        table = payload.get("seriesTable") or {}
        shape = entry.get("shape") or ""
        rows = []
        for section in table.get("sections") or []:
            stats["sections_seen"] += 1
            name = (section.get("name") or "").strip()
            if section.get("errorMsg") or not name:
                skipped[(entry["category"], "section error")] += 1
                continue
            geometry, published = _geometry(section)
            published_area = published.get("A")
            result = classify(entry["category"], shape, geometry, published)
            if isinstance(result, str):
                skipped[(entry["category"], result)] += 1
                continue
            profile, (hw, tw, b, tf) = result
            deviation = None
            if published_area:
                deviation = idealised_area(profile, hw, tw, b, tf) / published_area - 1.0
                deviations[(profile, shape)].append(deviation)
                worst.append((deviation, entry["url"], name))
            derived = int(profile == "L-bulb")
            if derived and published.get("e_y"):
                # Independent check: centroid distance from the bulb end vs published.
                z_c = angle_properties(hw, tw, b, tf)[2]
                height = hw + tf
                bulb_centroid.append(((height - z_c) - published["e_y"]) / height)
            rows.append((name, profile, hw, tw, b, tf, deviation, section.get("url"), derived))

        if not rows:
            continue
        cursor = connection.execute(
            "INSERT INTO series(name, standard, manufacturer, region, material) VALUES (?,?,?,?,?)",
            (
                _clean(table.get("name") or entry.get("name")),
                _clean(table.get("standard") or entry.get("standard")),
                _clean(table.get("manufacturer") or entry.get("manufacturer")),
                _clean(entry.get("region")),
                (entry.get("sectionName") or "").rsplit("-", 1)[-1].strip() or None,
            ),
        )
        series_id = cursor.lastrowid
        seen_series[entry["id"]] = series_id
        connection.executemany(
            "INSERT INTO beam_sections(series_id, name, profile, hw, tw, b, tf, area_dev, slug, derived) "
            "VALUES (?,?,?,?,?,?,?,?,?,?)",
            [(series_id, *row) for row in rows],
        )
        stats["sections_kept"] += len(rows)
        for row in rows:
            stats[f"kept:{row[1]}"] += 1

    connection.executemany(
        "INSERT INTO meta(key, value) VALUES (?, ?)",
        [
            ("schema_version", str(_SCHEMA_VERSION)),
            ("units", "mm"),
            ("source", "Dlubal cross-section properties (standardized steel sections)"),
            ("generated", datetime.now(timezone.utc).isoformat(timespec="seconds")),
            ("convention", "T-bar/Angle: overall height = hw + tf; Flatbar: web only, hw = bar width, tw = thickness"),
        ],
    )
    connection.commit()
    connection.execute("VACUUM")
    connection.close()

    def quantile(values: list[float], q: float) -> float:
        ordered = sorted(values)
        return ordered[int(q * (len(ordered) - 1))]

    worst.sort(key=lambda item: -abs(item[0]))
    return {
        "output": str(out_path),
        "bytes": out_path.stat().st_size,
        "sections_seen": stats["sections_seen"],
        "sections_kept": stats["sections_kept"],
        "series_kept": len(seen_series),
        "kept_by_profile": {p: stats[f"kept:{p}"] for p in PROFILES},
        "skipped": sorted(
            ({"category": c, "reason": r, "sections": n} for (c, r), n in skipped.items()
             if r != "profile not representable"),
            key=lambda row: -row["sections"],
        ),
        "not_representable_sections": sum(
            n for (_, r), n in skipped.items() if r == "profile not representable"
        ),
        "area_deviation_by_group": {
            f"{profile} / {shape}": {
                "n": len(values),
                "p5": round(quantile(values, 0.05), 4),
                "median": round(quantile(values, 0.5), 4),
                "p95": round(quantile(values, 0.95), 4),
                "min": round(min(values), 4),
                "max": round(max(values), 4),
            }
            for (profile, shape), values in sorted(deviations.items())
        },
        "worst_area_deviation": [
            {"deviation": round(d, 3), "series": url, "section": name} for d, url, name in worst[:15]
        ],
        "sections_over_10pct": sum(1 for d, _, _ in worst if abs(d) > 0.10),
        "bulb_equivalent_angle_centroid_error": (
            {
                "n": len(bulb_centroid),
                "unit": "fraction of overall height (fitted centroid vs Dlubal e_y)",
                "median": round(quantile(bulb_centroid, 0.5), 4),
                "p5": round(quantile(bulb_centroid, 0.05), 4),
                "p95": round(quantile(bulb_centroid, 0.95), 4),
                "max_abs": round(max(abs(v) for v in bulb_centroid), 4),
            }
            if bulb_centroid
            else None
        ),
    }

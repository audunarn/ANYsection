"""MCP provider for ANYsection (domain ``section``): transport-neutral data.

Exposes the compact beam-section catalogue (T-bar, Angle, L-bulb, Flatbar):
contents, search by type, name and property ranges, and one section with its
dimensions (mm) and, when ANYfeSolver is installed, resolved properties (SI).
Read only.  The full property catalogue (:class:`~anysection.SectionCatalog`)
is not exposed: opening it writes to the file.

The module describes operations as plain data for the ``anyxmcp.providers``
contract, version 1.  It imports no MCP or LLM package and no numerics until a
call needs them.
"""

from __future__ import annotations

class Refusal(ValueError):
    """A typed refusal: ``code`` is stable, ``path`` and ``details`` are optional."""

    def __init__(self, code, message, *, path=None, details=None):
        super().__init__(message)
        self.code, self.path, self.details = code, path, dict(details or {})


_TYPES = {"string": str, "boolean": bool, "object": dict, "array": (list, tuple),
          "number": (int, float), "integer": int}


def _check(value, schema, path):
    """Strict check of the schema keywords used here; a direct call gets the same refusals as the host."""

    def bad(text):
        raise Refusal("BAD_ARGUMENTS", f"{path}: {text}", path=path)

    kinds = schema.get("type")
    if kinds is not None:
        kinds = [kinds] if isinstance(kinds, str) else kinds
        if not any(isinstance(value, _TYPES[k]) and (k == "boolean" or not isinstance(value, bool)) for k in kinds):
            bad(f"must be {' or '.join(kinds)}")
    if "enum" in schema and value not in schema["enum"]:
        bad(f"must be one of {schema['enum']}")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if not -_HUGE <= value <= _HUGE:
            bad("must be a finite number")
        if value < schema.get("minimum", value) or value > schema.get("maximum", value):
            bad("is out of range")
        if "exclusiveMinimum" in schema and value <= schema["exclusiveMinimum"]:
            bad(f"must be greater than {schema['exclusiveMinimum']}")
    if isinstance(value, str) and len(value) > schema.get("maxLength", len(value)):
        bad("is too long")
    if isinstance(value, (list, tuple)):
        if len(value) < schema.get("minItems", 0) or len(value) > schema.get("maxItems", len(value)):
            bad("has the wrong number of items")
        for index, item in enumerate(value):
            _check(item, schema.get("items", {}), f"{path}[{index}]")
    if isinstance(value, dict):
        known = schema.get("properties", {})
        extra = schema.get("additionalProperties", True)
        missing = [name for name in schema.get("required", ()) if name not in value]
        if missing:
            bad(f"missing {missing}")
        for name, item in value.items():
            if name in known:
                _check(item, known[name], f"{path}.{name}")
            elif extra is False:
                bad(f"unknown field {name!r}")
            elif isinstance(extra, dict):
                _check(item, extra, f"{path}.{name}")


_HUGE = 1.7976931348623157e308


def _object(properties, required=()):
    return {"type": "object", "additionalProperties": False, "properties": properties, "required": list(required)}


def _text(description, **extra):
    return {"type": "string", "description": description, **extra}


def _number(description, **extra):
    return {"type": "number", "description": description, **extra}


def _integer(description, **extra):
    return {"type": "integer", "description": description, **extra}


def _flag(description):
    return {"type": "boolean", "description": description}


_PAGE = {
    "limit": _integer("Items returned, default 50", minimum=1, maximum=500),
    "offset": _integer("Items skipped, default 0", minimum=0),
}


def _paged(items, arguments, key):
    limit, offset = arguments.get("limit", 50), arguments.get("offset", 0)
    return {"total": len(items), "offset": offset, "limit": limit, key: items[offset:offset + limit]}


def _operation(name, effect, summary, properties, required=()):
    return {"name": name, "effect": effect, "summary": summary, "input_schema": _object(properties, required)}


class _Session:
    def __init__(self, context):
        self._context = context

    def call(self, name, arguments):
        schema = next((op["input_schema"] for op in OPERATIONS if op["name"] == name), None)
        if schema is None:
            raise Refusal("UNKNOWN_OPERATION", f"no operation {name!r}")
        _check(arguments, schema, "$")
        return getattr(self, "_do_" + name)(arguments)

    def close(self):
        pass

_DIMENSIONS = ("web_height", "web_thickness", "flange_width", "flange_thickness")
_GEOMETRY = (*(f"{name}_mm" for name in _DIMENSIONS), "height_mm")
_RESOLVED = ("area_m2", "Iy_m4", "Iz_m4", "J_m4", "torsion_modulus_m3", "c_y_m", "c_z_m")
_CATALOGUE = _text("Beam catalogue .sqlite under the allowed root; default the installed catalogue")
_ORIENTATION = _text("Flat bars only: standing on edge (default) or flat", enum=["standing", "flat"])
_PROFILE = _text("Profile type", enum=["T-bar", "Angle", "L-bulb", "Flatbar"])
_FILTER = _object({
    "property": _text("Dimension (mm) or resolved property (SI; needs ANYfeSolver)", enum=[*_GEOMETRY, *_RESOLVED]),
    "min": _number("Lowest accepted value"),
    "max": _number("Highest accepted value"),
}, ["property"])

OPERATIONS = (
    _operation("catalogue", "read", "Beam catalogue contents: profile counts, units, source and series (paged)",
               {"catalogue": _CATALOGUE, "profile": _PROFILE, **_PAGE}),
    _operation("search", "read", "Search beam sections by type, name text, standard and property ranges; optionally ordered", {
        "catalogue": _CATALOGUE, "profile": _PROFILE,
        "contains": _text("Part of the name, e.g. 'HEA 200' (case-insensitive)"),
        "series": _text("Exact series name"), "standard": _text("Exact standard"),
        "manufacturer": _text("Exact manufacturer"),
        "filters": {"type": "array", "maxItems": 12, "items": _FILTER,
                    "description": "All must hold; height_mm = web_height + flange_thickness"},
        "order_by": _text("Ascending by this value, e.g. area_m2 for the lightest first; default catalogue order",
                          enum=[*_GEOMETRY, *_RESOLVED]),
        "orientation": _ORIENTATION, **_PAGE}),
    _operation("get", "read", "One beam section: dimensions (mm), resolved properties (SI) and ANYfem arguments (m)", {
        "catalogue": _CATALOGUE,
        "id": _text("Section id from search (instead of name)"),
        "name": _text("Exact name; narrow with series, standard, manufacturer if ambiguous"),
        "series": _text("Exact series name"), "standard": _text("Exact standard"),
        "manufacturer": _text("Exact manufacturer"),
        "orientation": _ORIENTATION}),
)


def _same(value, wanted):
    return value is not None and value.casefold() == wanted.casefold()


class _SectionSession(_Session):
    def __init__(self, context):
        super().__init__(context)
        self._loaded = {}
        self._resolved = {}

    def _catalogue(self, arguments):
        """(path, BeamSectionCatalog, all sections), reloaded when the file changes."""

        import sqlite3

        from .beams import BeamSectionCatalog, default_catalog_path

        if "catalogue" in arguments:
            path = self._context["resolve_read"](arguments["catalogue"])
        else:
            path = default_catalog_path()
        if path is None or not path.is_file():
            raise Refusal("CATALOGUE_NOT_FOUND", "no beam catalogue; pass 'catalogue' or set ANYSECTION_BEAM_DB",
                          path="$.catalogue")
        state = ()
        # A commit in WAL mode changes only the -wal file until the checkpoint.
        for part in (path, path.with_name(path.name + "-wal")):
            if part.exists():
                status = part.stat()
                state += (status.st_mtime_ns, status.st_ctime_ns, status.st_ino, status.st_size)
        if self._loaded.get(str(path), (None, None))[0] != state:
            catalogue = BeamSectionCatalog(path)
            try:
                self._loaded[str(path)] = (state, (str(path), catalogue, catalogue.find()))
                self._resolved.clear()  # holds sections of the replaced version
            except sqlite3.DatabaseError as error:
                raise Refusal("CATALOGUE_UNREADABLE", f"not a beam catalogue: {error}", path="$.catalogue") from None
        return self._loaded[str(path)][1]

    def _properties(self, section, orientation):
        """Resolved SI properties keyed with units; the owner's resolver does the work."""

        from .properties import PROPERTY_ROWS, PropertyResolverUnavailable, resolve_properties

        key = (section, orientation)
        if key not in self._resolved:
            try:
                raw = resolve_properties(section, orientation)
            except PropertyResolverUnavailable as error:
                raise Refusal("PROPERTY_RESOLVER_UNAVAILABLE", str(error)) from None
            self._resolved[key] = {
                name if dim is None else f"{name}_m{'' if dim == 1 else dim}": raw[name]
                for name, _label, dim in PROPERTY_ROWS
            }
        return self._resolved[key]

    @staticmethod
    def _row(section):
        dimensions = {f"{name}_mm": value for name, value in section.dimensions("mm").items()}
        return {"id": section.source_url or section.qualified_name, "name": section.name,
                "profile": section.profile, "series": section.series, "standard": section.standard,
                "manufacturer": section.manufacturer, **dimensions,
                "height_mm": section.web_height + section.flange_thickness, "derived": section.derived}

    def _do_catalogue(self, arguments):
        path, catalogue, sections = self._catalogue(arguments)
        series = catalogue.series_list()
        counts = {}
        for section in sections:
            counts[section.profile] = counts.get(section.profile, 0) + 1
        if "profile" in arguments:
            present = {(s.standard, s.series, s.manufacturer) for s in sections if s.profile == arguments["profile"]}
            series = [row for row in series if (row["standard"], row["name"], row["manufacturer"]) in present]
        rows = [{key: row[key] for key in ("name", "standard", "manufacturer", "sections", "profile")}
                for row in series]
        return {"catalogue": path, "meta": catalogue.meta(), "sections_by_profile": counts,
                **_paged(rows, arguments, "series")}

    def _do_search(self, arguments):
        path, _catalogue, sections = self._catalogue(arguments)
        for key in ("profile", "series", "standard", "manufacturer"):
            if key in arguments:
                sections = [s for s in sections if _same(getattr(s, key), arguments[key])]
        if "contains" in arguments:
            needle = arguments["contains"].casefold()
            sections = [s for s in sections if needle in s.name.casefold()]
        filters = arguments.get("filters", [])
        for item in filters:
            if "min" not in item and "max" not in item:
                raise Refusal("BAD_ARGUMENTS", "a filter needs min or max", path="$.filters")
        order = arguments.get("order_by")
        orientation = arguments.get("orientation", "standing")
        wanted = {item["property"] for item in filters} | ({order} if order else set())
        rows = [(section, self._row(section)) for section in sections]
        # Cheap dimension filters first, so the resolver only sees what is left.
        for item in sorted(filters, key=lambda item: item["property"] in _RESOLVED):
            name, kept = item["property"], []
            for section, row in rows:
                if name in _RESOLVED:
                    row[name] = self._properties(section, orientation)[name]
                if item.get("min", row[name]) <= row[name] <= item.get("max", row[name]):
                    kept.append((section, row))
            rows = kept
        if order in _RESOLVED:
            for section, row in rows:
                row[order] = self._properties(section, orientation)[order]
        found = [row for _section, row in rows]
        if order:
            found.sort(key=lambda row: row[order])
        result = {"catalogue": path, **_paged(found, arguments, "sections")}
        if wanted & set(_RESOLVED):
            result["orientation"] = orientation
        return result

    def _do_get(self, arguments):
        path, _catalogue, sections = self._catalogue(arguments)
        narrow = [key for key in ("name", "series", "standard", "manufacturer") if key in arguments]
        if ("id" in arguments) == ("name" in arguments) or ("id" in arguments and narrow):
            raise Refusal("BAD_ARGUMENTS", "give either id, or name with optional series/standard/manufacturer")
        if "id" in arguments:
            matches = [s for s in sections if (s.source_url or s.qualified_name) == arguments["id"]]
        else:
            matches = [s for s in sections
                       if all(_same(getattr(s, key), arguments[key]) for key in narrow)]
        if not matches:
            raise Refusal("NOT_FOUND", "no such beam section; use search")
        if len(matches) > 1:
            raise Refusal("AMBIGUOUS", f"{len(matches)} sections match; use id",
                          details={"matches": [{"id": s.source_url, "series": s.series, "standard": s.standard,
                                                "manufacturer": s.manufacturer} for s in matches[:10]]})
        section = matches[0]
        orientation = arguments.get("orientation", "standing")
        result = {**self._row(section), "catalogue": path, "region": section.region, "material": section.material,
                  "source_url": section.source_url, "area_deviation": section.area_deviation,
                  "orientation": orientation,
                  "anyfem_m": section.anyfem_kwargs("m", orientation=orientation, name=section.qualified_name)}
        try:
            result["properties"] = dict(self._properties(section, orientation))
        except Refusal as refusal:
            if refusal.code != "PROPERTY_RESOLVER_UNAVAILABLE":
                raise
            result["properties"] = None
            result["properties_unavailable"] = str(refusal)
        return result


class _Provider:
    contract = 1
    domain = "section"
    summary = "Beam-section catalogue: search T-bar, angle, bulb and flat-bar profiles and read one"
    guide = (
        "Dimensions are mm (T-bar/Angle height = web_height + flange_thickness; flat bar: web_height = bar "
        "width). Resolved properties are SI (m2, m4), computed by ANYfeSolver from the four dimensions "
        "(fillets ignored; area_deviation compares with the published area). L-bulb entries are equivalent "
        "angles (derived=true); their weak-axis inertia is not fitted. search -> get. To choose a section, "
        "filter by required minima and order_by area_m2. No I, channel or hollow sections. Without 'catalogue' "
        "the installed one is used, which may be outside the roots; results name it."
    )
    operations = OPERATIONS

    def __init__(self):
        from . import __version__

        self.version = __version__

    def open(self, context):
        return _SectionSession(context)


def provider():
    return _Provider()

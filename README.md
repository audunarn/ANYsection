# ANYsection

`ANYsection` is the cross-section layer for the ANY engineering ecosystem.

It is intentionally independent of `ANYfeSolver`: a solver should consume a section object and its engineering properties without caring whether those properties came from a standard catalogue, an external database, a user-defined section, or an in-house property calculator.

## Scope

The first implementation provides:

- a generic `Section` / `SectionProperty` model that preserves symbols, units, property groups, provenance, and raw source values;
- SQLite-backed catalogue storage and search;
- normalized CSV and JSON import/export;
- a wide CSV export for convenient engineering use;
- a Dlubal catalogue adapter that imports complete property data captured from Dlubal's cross-section JSON API, with a coverage report against Dlubal's own series/section counts;
- a resumable command-line workflow suitable for building a local catalogue;
- tests and GitHub Actions CI.

No scraped third-party dataset is committed to this repository. The extraction code stores source URLs and provenance so catalogue data can be regenerated and audited.

## Installation

Core package:

```bash
python -m pip install -e .
```

For Dlubal extraction:

```bash
python -m pip install -e ".[scrape]"
```

For development:

```bash
python -m pip install -e ".[dev]"
pytest
```

## Python API

```python
from anysection import Section, SectionProperty

section = Section(
    name="Example",
    series="EX",
    standard="EN example",
)

section.add_property(
    SectionProperty(
        key="A",
        symbol="A",
        name="Sectional area",
        group="Sectional Area",
        value=53.8,
        unit="cm^2",
    )
)

print(section.value("A"))
```

Common solver-style aliases are supported when the source symbol can be identified:

```python
section.value("Iy")
section.value("Iz")
section.value("It")
section.value("Iw")
section.value("Ay")
section.value("Az")
```

The original Dlubal symbol is still retained.

## Dlubal extraction

Dlubal's cross-section pages are a JavaScript app. The old sitemap
(`sitemap-index-cross-section-properties-en.xml`) returns HTTP 400 and the series
pages contain no section tables, so the `dlubal discover` / `dlubal scrape`
commands (sitemap + HTML tables) no longer work against the live site. Their
code is kept for the saved-HTML fixture only.

The data comes from the JSON API behind the page
(`external-crm.dlubal.com/.../GetSeriesTableJson`). That API only answers
requests made from Dlubal's own web page, so capture runs in a browser:

1. Start the local receiver: `python tools/dlubal_receiver.py --out .dlubal-raw`
2. Open `https://www.dlubal.com/en/cross-section-properties/` in a browser that is
   allowed to post to `127.0.0.1`, and run `tools/dlubal_browser_extract.js` in the
   page. It enumerates every standardized category and series (this gives the
   expected counts), then fetches each series with a short delay. It is
   resumable: series already in `.dlubal-raw/series/` are skipped.
3. Check completeness against Dlubal's own counts:

```bash
anysection dlubal coverage --raw-dir .dlubal-raw --output coverage.json
```

4. Import into SQLite:

```bash
anysection dlubal import-raw --raw-dir .dlubal-raw --db anysection.sqlite
```

The capture is metric (`unitType=1`) and covers the "Standardized" steel and
timber categories. The "Parametric" section types use different endpoints and
are not captured.

### Compact beam-section catalogue (ANYfem / ANYstructure)

The full property catalogue is large (about 4 million property rows, 1.4 GB in
SQLite) and is a build artifact only. ANYfem defines a beam section by a profile
type and four dimensions and recomputes area, inertias and torsion from them, so
the module that ships needs only that definition:

```bash
anysection dlubal build-beams --raw-dir .dlubal-raw --out beam_sections.sqlite     --report beams_report.json
anysection beams find --contains "HEA 200" --profile T-bar
```

```python
from anysection import BeamSectionCatalog

catalog = BeamSectionCatalog("beam_sections.sqlite")
section = catalog.get("EA 110x110x12", standard="EN 10056-1")
BeamSection(material="S355", **section.anyfem_kwargs(web_direction=(0, 0, 1)))  # ANYfem, metres
section.anystructure_row()                                   # ANYstructure reader format
```

| ANYfem profile | Dlubal source | `(hw, tw, b, tf)` |
|---|---|---|
| `T-bar` | T-sections | `h - tf`, `t_w`, `b`, `t_f` |
| `Angle` | L-sections (not lipped) | `h - t`, `t`, `b` (or `h`), `t` |
| `L-bulb` | bulb flats (HP, BF) | equivalent angle, see below |
| `Flatbar` | flat bars | a web only: `hw` = bar width, `tw` = thickness |

Overall height is `hw + tf`, matching ANYfem's rectangles. ANYfem's `Flatbar` is a
single rectangle `flange_width` (local y) by `flange_thickness` (local z, the web
direction), so `anyfem_kwargs()` stands a flat bar on edge by default
(`flange_width = thickness`, `flange_thickness = bar width`); pass
`orientation="flat"` for the bar lying on its wide face. I/H, channel and hollow
sections have no ANYfem profile and are not included. Each entry
carries `area_deviation`, the idealised rectangle area against Dlubal's published
area (fillets and flange taper are ignored; typically within a few percent).
The catalogue is about 1.6 MB for 12,573 sections.

**Bulb flats.** A bulb flat has no rectangular geometry, so each entry is an
*equivalent angle* (`derived=True`): it keeps the bulb flat's overall height and web
thickness and chooses flange width and thickness so that the published area and the
strong-axis moment of inertia are reproduced exactly (`equivalent_bulb_angle`). The
centroid is not fitted, which makes it an independent check: against Dlubal's
published centroid the median error is 0.04% of the section height (worst 4.0%).
The weak-axis inertia is also not fitted and differs by a median of about +8%
(5th to 95th percentile −48% to +21%), so do not rely on it for out-of-plane
bending of bulb stiffeners. One bulb flat (HP 140x8 in Dlubal's DIN 1019 series) is
skipped because its published `I_z` (206 cm⁴) contradicts the same section in the
other standards (266 cm⁴); no angle can match an inconsistent area and inertia.

`tools/verify_anyfem.py` builds a real ANYfem `BeamSection` for every entry and
checks that ANYfem accepts it, that its area equals the idealised area and its
overall height equals the published depth, and reports Iy/Iz against Dlubal's
published values (medians within about 1.5% for T-bars, angles and flat bars). ANYsection itself does not depend
on ANYfem; run it with an interpreter that has ANYfem installed.

### Section library GUI (PySide6)

`anysection.gui` is a Qt panel in ANYfem's workbench style for browsing the beam
catalogue and picking a section. It needs PySide6 (`pip install anysection[gui]`);
the rest of ANYsection does not.

```bash
python run_gui.py                             # from a checkout, nothing installed (needs PySide6)
anysection gui --db beam_sections.sqlite      # standalone window, installed
python -m anysection.gui
```

`run_gui.py` follows the other ANY repositories: it puts this checkout's `src` first on
`sys.path`, so an IDE Run button works in a fresh clone.

It shows a searchable, sortable table (free text such as `HEA 200`, profile and
standard filters), a sketch of the profile on its plate, the four-dimension
definition, the resolved section properties and the source/quality notes, in mm or
m. Section properties are resolved by **ANYfeSolver**
(`StiffenerCrossSection.from_geometry`), exactly as ANYfem's `BeamSection.properties()`
does, so the numbers shown are the numbers ANYfem will use; ANYsection holds no copy
of those formulas. Without ANYfeSolver the panel says so and shows the definition only.

The catalogue is found at `$ANYSECTION_BEAM_DB`, then `anysection/data/beam_sections.sqlite`
(package data), then `./beam_sections.sqlite`; otherwise the panel offers *Open
catalogue...*.

**In ANYfem.** The Sections task has a *Browse section library...* button. It opens
this dialog over the workbench, and the pick is loaded into the *Add beam section*
form for review: nothing is applied until the engineer chooses the material and
presses Apply, as one undoable command (a material is suggested only when the
project has exactly one). The button is disabled with an install hint when
ANYsection is not installed (`pip install ANYfem[sections]`), and ANYfem's
`run_gui.py` uses a sibling `ANYsection` checkout when present.

**Using it from your own code.** Modal, from a section editor:

```python
from anysection.gui import choose_section

choice = choose_section(parent=self.app)            # SectionChoice, or None if cancelled
if choice is not None:
    # the project's material must already exist; the name defaults to "HEA 200 [series | standard]"
    section = BeamSection(material="S355", **choice.anyfem_kwargs(web_direction=(0.0, 0.0, 1.0)))
    self.app.run(commands.AddBeamSection(section))      # through ANYfem's command stack
```

Embedded as a task panel (the panel inherits ANYfem's stylesheet, it adds none when
it has a parent):

```python
from anysection.gui import SectionLibraryPanel

panel = SectionLibraryPanel(parent=app)             # catalogue from the default lookup
panel.sectionChosen.connect(lambda choice: ...)     # "Use section", double-click or Enter
panel.sectionChanged.connect(lambda section: ...)   # highlight changed (BeamSection or None)
workspace.addTab(panel, "Section library")
```

`SectionChoice` carries the section and, for flat bars, whether it stands on edge or
lies flat; `anyfem_kwargs()` is in metres, `properties()` in SI. Catalogue names repeat
across standards and ANYfem keys beam sections by name (`AddBeamSection` updates in
place), so `anyfem_kwargs()` names the section `name [series | standard]` unless you
pass `name=`. Model changes go
through ANYfem's own command stack; the library never edits a project.

Export the resulting catalogue:

```bash
anysection export \
    --db anysection.sqlite \
    --sections sections.csv \
    --properties properties.csv \
    --wide sections_wide.csv \
    --json sections.json
```

### Output model

`properties.csv` is the master normalized representation: one property per row.

Typical columns include:

- section identity and catalogue metadata;
- property group (`Geometry`, `Bending`, `Shear`, `Torsion`, `Warping`, `Stability`, `Plasticity`, `Other`, ...);
- normalized key;
- source symbol;
- descriptive name where known;
- numeric value;
- unit;
- source URL;
- raw source value.

`sections_wide.csv` is a convenience pivot with one section per row. Because different section families expose different properties, the normalized representation should be treated as authoritative.

## Architecture

```text
ANYsection
├── model          section/property objects and key normalization
├── catalog        SQLite storage, search, and scrape-state tracking
├── io             CSV/JSON import/export
├── importers
│   ├── dlubal       legacy sitemap discovery and HTML table parser
│   └── dlubal_json  raw JSON importer, coverage report
├── beams          compact ANYfem/ANYstructure beam-section catalogue
├── properties     section properties resolved through ANYfeSolver
├── gui            PySide6 section library (panel, dialog, window)
└── cli            reproducible extraction/export commands
```

The intended dependency direction is:

```text
ANYmaterial ─────┐
                 │
ANYsection ──────┼──> ANYfeSolver
                 │
ANYgeometry ─────┘
        │
     ANYmesh
```

`ANYsection` does not depend on `ANYfeSolver`.

## Data provenance

The Dlubal importer:

1. enumerates categories and series from Dlubal's own listing API, keeping its expected section counts;
2. captures each series table as raw JSON, so parsing can be re-run offline;
3. preserves the source series URL, the individual section URL and Dlubal's parameter ids;
4. records import success/failure in SQLite and reports coverage against the expected counts.

Before redistributing a generated third-party catalogue, verify the relevant source terms/licensing. The package itself is designed so the same schema can later be populated from standards/manufacturer geometry and properties calculated independently.

## License

Original source code is licensed under the [Mozilla Public License 2.0](LICENSE).
Original narrative documentation is licensed under [CC BY 4.0](docs/LICENSE.md);
embedded code and configuration remain MPL-2.0. Third-party catalogue data,
quotations and resources retain their owners’ terms and are not relicensed.

## Use from an LLM (MCP)

The package provides the `section` domain to the `anyxmcp` host (entry point group
`anyxmcp.providers`); it needs no extra dependency. Operations: `catalogue`, `search`,
`get`, over the compact beam-section catalogue.

```console
anyxmcp serve --domains section
```

Limits: read only. The catalogue is the `catalogue` argument (under `--root`) or the
installed default (`ANYSECTION_BEAM_DB`, package data, `./beam_sections.sqlite`).
The default is configured by the user, never chosen by the caller, may lie outside
the `--root` folders, and every result names the file it came from.
Dimensions are mm. Resolved properties (SI) and filtering on them need ANYfeSolver.
A result over the host's size limit is refused; page with `limit` (about 150 sections
fit). The full property catalogue (`SectionCatalog`) is not offered, because opening
it writes to the file.

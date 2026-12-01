"""Verify the beam catalogue against ANYfem's real section code.

Builds an ``anyfem.model.BeamSection`` for every catalogue entry, resolves its
properties through ANYfem (``StiffenerCrossSection.from_geometry``) and checks:

* ANYfem accepts every entry (its own dimension validation);
* ANYfem's area equals the catalogue's idealised rectangle area exactly;
* the overall height seen by ANYfem equals the published section depth;
* Iy / Iz against Dlubal's published values (reported, not asserted: the
  idealisation ignores fillets and taper).

ANYsection does not depend on ANYfem; run this with an interpreter that has
anyfem installed, e.g. the ANYfeSolver virtualenv::

    PYTHONPATH=src C:/Github/ANYfeSolver/.venv/Scripts/python tools/verify_anyfem.py \\
        --db beam_sections.sqlite --raw-dir .dlubal-raw
"""

from __future__ import annotations

import argparse
from collections import defaultdict
import json
from pathlib import Path
import sys

from anyfem.model import BeamSection as FemBeamSection

from anysection import BeamSectionCatalog


def published(raw_dir: Path) -> dict[str, dict[str, float]]:
    """slug -> {A (mm^2), Iy, Iz (mm^4), h (mm)} from the raw Dlubal capture."""
    out: dict[str, dict[str, float]] = {}
    for path in (raw_dir / "series").glob("*.json"):
        for section in json.loads(path.read_text(encoding="utf-8"))["seriesTable"].get("sections") or []:
            values: dict[str, float] = {}
            for branch in section.get("branches") or []:
                for p in branch.get("parameters") or []:
                    if p["id"] in ("A", "I_y", "I_z", "h", "b", "t"):
                        try:
                            values[p["id"]] = float((p.get("valueJson") or p.get("value")))
                        except (TypeError, ValueError):
                            pass
            out[section["url"]] = {
                "A": values.get("A", 0.0) * 1e2,
                "Iy": values.get("I_y", 0.0) * 1e4,
                "Iz": values.get("I_z", 0.0) * 1e4,
                "h": values.get("h"),
                "b": values.get("b"),
            }
    return out


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", type=Path, default=Path("beam_sections.sqlite"))
    parser.add_argument("--raw-dir", type=Path, default=Path(".dlubal-raw"))
    args = parser.parse_args()

    catalog = BeamSectionCatalog(args.db)
    pub = published(args.raw_dir)
    failures: list[str] = []
    dev: dict[tuple[str, str], list[float]] = defaultdict(list)
    n = 0

    for section in catalog.find():
        n += 1
        slug = (section.source_url or "").rsplit("/", 1)[-1]
        try:
            fem = FemBeamSection(material="S355", **section.anyfem_kwargs("m", web_direction=(0.0, 0.0, 1.0)))
            props = fem.properties()
        except Exception as exc:  # ANYfem rejected the entry
            failures.append(f"{section.name} [{section.series}]: {type(exc).__name__}: {exc}")
            continue

        d = section.dimensions("m")
        if section.profile == "Flatbar":
            # standing bar: ANYfem rectangle is flange_width x flange_thickness
            ideal_area = d["web_thickness"] * d["web_height"]
        else:
            ideal_area = d["web_height"] * d["web_thickness"] + d["flange_width"] * d["flange_thickness"]
        if abs(props["area"] - ideal_area) > 1e-9 * max(ideal_area, 1e-12):
            failures.append(f"{section.name} [{section.series}]: area {props['area']} != {ideal_area}")

        ref = pub.get(slug)
        if not ref or not ref["A"]:
            continue
        # Dlubal draws bulb flats lying down: their overall depth is "b", not "h"
        depth = ref["b"] if section.profile == "L-bulb" else ref["h"]
        if section.profile != "Flatbar" and depth is not None:
            overall = section.web_height + section.flange_thickness
            if abs(overall - depth) > 1e-6:
                failures.append(f"{section.name} [{section.series}]: overall height {overall} != {depth}")
        a_mm2 = props["area"] * 1e6
        dev[(section.profile, "area")].append(a_mm2 / ref["A"] - 1.0)
        iy, iz = props["Iy"] * 1e12, props["Iz"] * 1e12  # m^4 -> mm^4
        if section.profile in ("Flatbar", "L-bulb"):
            ref_iy, ref_iz = ref["Iz"], ref["Iy"]  # Dlubal draws these lying down: axes swap
        else:
            ref_iy, ref_iz = ref["Iy"], ref["Iz"]
        if ref_iy:
            dev[(section.profile, "Iy")].append(iy / ref_iy - 1.0)
        if ref_iz:
            dev[(section.profile, "Iz")].append(iz / ref_iz - 1.0)

    print(f"sections checked: {n}; failures: {len(failures)}")
    for line in failures[:20]:
        print("  FAIL", line)
    print("ANYfem vs Dlubal published (relative deviation, ANYfem / Dlubal - 1):")
    for (profile, quantity), values in sorted(dev.items()):
        values.sort()
        q = lambda f: values[int(f * (len(values) - 1))]
        print(f"  {profile:8s} {quantity:4s} n={len(values):5d}  p5 {q(.05):+8.3f}  median {q(.5):+8.3f}  p95 {q(.95):+8.3f}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())

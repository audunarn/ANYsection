from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
import sys

from .beams import PROFILES, BeamSectionCatalog, build_beam_catalog
from .catalog import SectionCatalog
from .importers.dlubal import DlubalClient, DlubalError, DlubalScraper
from .importers.dlubal_json import coverage_report, import_raw_dir
from .io import (
    write_json,
    write_properties_csv,
    write_sections_csv,
    write_wide_csv,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="anysection",
        description="ANYsection catalogue and cross-section tooling",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    dlubal = subparsers.add_parser("dlubal", help="Dlubal catalogue tools")
    dlubal_sub = dlubal.add_subparsers(dest="dlubal_command", required=True)

    discover = dlubal_sub.add_parser(
        "discover",
        help="Discover Dlubal cross-section series URLs from the published sitemap",
    )
    discover.add_argument(
        "--output",
        type=Path,
        help="Optional output text file; one series URL per line",
    )
    discover.add_argument("--delay", type=float, default=0.25)
    discover.add_argument("--timeout", type=float, default=30.0)
    discover.add_argument(
        "--cache-dir",
        type=Path,
        default=Path(".dlubal-cache"),
    )

    scrape = dlubal_sub.add_parser(
        "scrape",
        help="Scrape Dlubal series property tables into a local SQLite catalogue",
    )
    scrape.add_argument("--db", type=Path, default=Path("anysection.sqlite"))
    scrape.add_argument(
        "--limit",
        type=int,
        help="Only scrape the first N discovered series (useful for validation)",
    )
    scrape.add_argument("--delay", type=float, default=0.5)
    scrape.add_argument("--timeout", type=float, default=30.0)
    scrape.add_argument("--retries", type=int, default=3)
    scrape.add_argument(
        "--cache-dir",
        type=Path,
        default=Path(".dlubal-cache"),
    )
    scrape.add_argument(
        "--no-resume",
        action="store_true",
        help="Re-fetch series already marked successful",
    )
    scrape.add_argument(
        "--errors",
        type=Path,
        default=Path("scrape_errors.csv"),
        help="Write failed series to this CSV",
    )

    import_raw = dlubal_sub.add_parser(
        "import-raw",
        help="Import raw Dlubal JSON captured by tools/dlubal_browser_extract.js",
    )
    import_raw.add_argument("--raw-dir", type=Path, default=Path(".dlubal-raw"))
    import_raw.add_argument("--db", type=Path, default=Path("anysection.sqlite"))

    build_beams = dlubal_sub.add_parser(
        "build-beams",
        help="Build the compact ANYfem/ANYstructure beam-section catalogue from raw Dlubal JSON",
    )
    build_beams.add_argument("--raw-dir", type=Path, default=Path(".dlubal-raw"))
    build_beams.add_argument("--out", type=Path, default=Path("beam_sections.sqlite"))
    build_beams.add_argument("--report", type=Path, help="Also write the quality report as JSON")

    coverage = dlubal_sub.add_parser(
        "coverage",
        help="Compare captured raw Dlubal JSON against Dlubal's own series/section counts",
    )
    coverage.add_argument("--raw-dir", type=Path, default=Path(".dlubal-raw"))
    coverage.add_argument("--output", type=Path, help="Also write the report as JSON")

    gui = subparsers.add_parser("gui", help="Open the beam-section library window (needs PySide6)")
    gui.add_argument("--db", type=Path, help="beam-section catalogue")

    beams = subparsers.add_parser("beams", help="Query a compact beam-section catalogue")
    beams_sub = beams.add_subparsers(dest="beams_command", required=True)
    find = beams_sub.add_parser("find", help="Find beam sections")
    find.add_argument("--db", type=Path, default=Path("beam_sections.sqlite"))
    find.add_argument("--name")
    find.add_argument("--contains")
    find.add_argument("--profile", choices=PROFILES)
    find.add_argument("--series")
    find.add_argument("--standard")
    find.add_argument("--limit", type=int, default=20)
    find.add_argument("--units", choices=("m", "mm"), default="mm")

    export = subparsers.add_parser(
        "export",
        help="Export a SQLite catalogue to CSV/JSON",
    )
    export.add_argument("--db", type=Path, default=Path("anysection.sqlite"))
    export.add_argument("--sections", type=Path)
    export.add_argument("--properties", type=Path)
    export.add_argument("--wide", type=Path)
    export.add_argument("--json", type=Path)

    stats = subparsers.add_parser("stats", help="Show catalogue counts")
    stats.add_argument("--db", type=Path, default=Path("anysection.sqlite"))

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    if args.command == "dlubal":
        try:
            return _run_dlubal(args)
        except DlubalError as exc:
            print(
                f"error: {exc}\n"
                "Dlubal no longer serves the sitemap or server-rendered tables; "
                "capture with tools/dlubal_browser_extract.js and use "
                "'anysection dlubal import-raw' instead (see README).",
                file=sys.stderr,
            )
            return 1
    if args.command == "gui":
        try:
            from .gui import main as gui_main
        except ImportError as exc:
            print(f"error: the GUI needs PySide6 ({exc}). Install with: pip install anysection[gui]", file=sys.stderr)
            return 1
        return gui_main(["--db", str(args.db)] if args.db else [])
    if args.command == "beams":
        return _run_beams(args)
    if args.command == "export":
        return _run_export(args)
    if args.command == "stats":
        return _run_stats(args)
    raise AssertionError(args.command)


def _client_from_args(args: argparse.Namespace) -> DlubalClient:
    return DlubalClient(
        delay=args.delay,
        timeout=args.timeout,
        retries=getattr(args, "retries", 3),
        cache_dir=args.cache_dir,
    )


def _run_dlubal(args: argparse.Namespace) -> int:
    if args.dlubal_command == "import-raw":
        stats = import_raw_dir(args.raw_dir, SectionCatalog(args.db))
        print(json.dumps(stats, indent=2))
        return 0

    if args.dlubal_command == "build-beams":
        report = build_beam_catalog(args.raw_dir, args.out)
        if args.report:
            args.report.parent.mkdir(parents=True, exist_ok=True)
            args.report.write_text(
                json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8"
            )
        print(json.dumps(report, indent=2))
        return 0

    if args.dlubal_command == "coverage":
        report = coverage_report(args.raw_dir)
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(
                json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8"
            )
        # ASCII-escaped so legacy Windows consoles (cp1252) can print any symbol.
        print(json.dumps(report, indent=2))
        return 0

    scraper = DlubalScraper(_client_from_args(args))

    if args.dlubal_command == "discover":
        urls = scraper.discover()
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text("\n".join(urls) + "\n", encoding="utf-8")
        else:
            print("\n".join(urls))
        print(f"Discovered {len(urls)} Dlubal series.", file=sys.stderr)
        return 0

    if args.dlubal_command == "scrape":
        catalog = SectionCatalog(args.db)

        def progress(index: int, total: int, url: str, status: str) -> None:
            print(f"[{index}/{total}] {status} {url}", file=sys.stderr)

        stats = scraper.scrape_into(
            catalog,
            limit=args.limit,
            resume=not args.no_resume,
            on_progress=progress,
        )
        _write_errors(args.errors, catalog.scrape_errors())
        print(json.dumps(stats, indent=2))
        return 0 if stats["series_failed"] == 0 else 2

    raise AssertionError(args.dlubal_command)


def _run_beams(args: argparse.Namespace) -> int:
    catalog = BeamSectionCatalog(args.db)
    found = catalog.find(
        name=args.name,
        contains=args.contains,
        profile=args.profile,
        series=args.series,
        standard=args.standard,
        limit=args.limit,
    )
    for s in found:
        d = s.dimensions(args.units)
        dev = "" if s.area_deviation is None else f"  area_dev {s.area_deviation:+.1%}"
        print(
            f"{s.name:24s} {s.profile:8s} hw={d['web_height']:g} tw={d['web_thickness']:g} "
            f"b={d['flange_width']:g} tf={d['flange_thickness']:g} {args.units}"
            f"  [{s.series} | {s.standard}]{dev}"
        )
    print(f"{len(found)} shown of {catalog.count()} sections", file=sys.stderr)
    return 0


def _run_export(args: argparse.Namespace) -> int:
    outputs = [args.sections, args.properties, args.wide, args.json]
    if not any(outputs):
        print(
            "At least one export destination is required: "
            "--sections, --properties, --wide, or --json",
            file=sys.stderr,
        )
        return 2

    catalog = SectionCatalog(args.db)
    sections = list(catalog.iter_sections())

    for path in outputs:
        if path:
            path.parent.mkdir(parents=True, exist_ok=True)

    if args.sections:
        write_sections_csv(args.sections, sections)
    if args.properties:
        write_properties_csv(args.properties, sections)
    if args.wide:
        write_wide_csv(args.wide, sections)
    if args.json:
        write_json(args.json, sections)

    print(
        json.dumps(
            {
                "sections": len(sections),
                "properties": sum(len(section.properties) for section in sections),
            },
            indent=2,
        )
    )
    return 0


def _run_stats(args: argparse.Namespace) -> int:
    catalog = SectionCatalog(args.db)
    print(
        json.dumps(
            {
                "sections": catalog.count_sections(),
                "properties": catalog.count_properties(),
                "scrape_errors": len(catalog.scrape_errors()),
            },
            indent=2,
        )
    )
    return 0


def _write_errors(path: Path, rows: list[dict[str, object]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = ["source_url", "status", "section_count", "message", "updated_at"]
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


if __name__ == "__main__":
    raise SystemExit(main())

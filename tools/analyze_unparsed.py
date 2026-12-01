"""Break down values the Dlubal importer could not store, and symbol reuse.

    python tools/analyze_unparsed.py .dlubal-raw
"""

from __future__ import annotations

from collections import Counter, defaultdict
import json
import sys

from anysection.importers.dlubal import _parse_number
from anysection.importers.dlubal_json import html_to_text, load_raw


def main(raw_dir: str) -> None:
    manifest, payloads = load_raw(raw_dir)
    entries = {e["id"]: e for e in manifest["series"]}

    unparsed: Counter[tuple[str, str]] = Counter()
    unparsed_series: dict[tuple[str, str], set[str]] = defaultdict(set)
    unparsed_meta: dict[str, tuple[str, str, str]] = {}
    for series_id, payload in payloads.items():
        for sec in payload["seriesTable"].get("sections") or []:
            for branch in sec.get("branches") or []:
                for p in branch.get("parameters") or []:
                    raw = (p.get("valueJson") or p.get("value") or "").strip()
                    if raw.lower() in {"", "--", "-", "n/a"}:
                        continue
                    if _parse_number(raw) is None:
                        k = (p["id"], raw)
                        unparsed[k] += 1
                        unparsed_series[k].add(entries[series_id]["url"])
                        unparsed_meta[p["id"]] = (html_to_text(p.get("symbol")), p.get("unit"), p.get("description"))

    print("UNPARSED total", sum(unparsed.values()), "distinct (id,value)", len(unparsed))
    by_id: Counter[str] = Counter()
    for (pid, _), n in unparsed.items():
        by_id[pid] += n
    for pid, n in by_id.most_common():
        vals = {raw: c for (i, raw), c in unparsed.items() if i == pid}
        n_series = len(set().union(*(unparsed_series[(pid, raw)] for raw in vals)))
        print(f"  {pid}: {n} values in {n_series} series  meta={unparsed_meta[pid]}  values={dict(list(vals.items())[:8])}")

    # Symbol-reuse fallbacks: which ids share a symbol?
    print("\nSYMBOL REUSE (non-sheeting)")
    sheeting = ("18807", "1993-1-3", "gost-24045", "zeta", "arval", "swiss-panel")
    groups: dict[tuple[str, tuple[str, ...]], set[str]] = defaultdict(set)
    for series_id, payload in payloads.items():
        url = entries[series_id]["url"]
        if any(s in url for s in sheeting):
            continue
        secs = payload["seriesTable"].get("sections") or []
        if not secs:
            continue
        by_symbol: dict[str, list[str]] = defaultdict(list)
        for branch in secs[0].get("branches") or []:
            for p in branch.get("parameters") or []:
                by_symbol[html_to_text(p.get("symbol"))].append(f'{p["id"]} ({p.get("description")})')
        for sym, ids in by_symbol.items():
            if len(ids) > 1:
                groups[(sym, tuple(ids))].add(url)
    for (sym, ids), urls in sorted(groups.items(), key=lambda kv: -len(kv[1])):
        print(f"  symbol {sym!r} shared by {list(ids)} in {len(urls)} series e.g. {sorted(urls)[:2]}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else ".dlubal-raw")

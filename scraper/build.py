"""Build site/data/schedules.json from the City's schedule PDFs.

Usage:
    python -m scraper.build                 # crawl winnipeg.ca, download, parse
    python -m scraper.build --pdf-dir DIR   # parse local PDFs (one facility per file)
    python -m scraper.build --force         # write even if the sanity check fails

The previous schedules.json is kept unless the new build looks sane, so a
change to the City's website can't blank the live site.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from . import fetch
from .parse import categorize, find_date_range, parse_pdf

ROOT = Path(__file__).resolve().parent.parent
CONFIG = ROOT / "scraper" / "config.json"
OUT = ROOT / "site" / "data" / "schedules.json"
REPORT = ROOT / "site" / "data" / "report.json"
STATUS = ROOT / "site" / "data" / "scrape.json"     # when the last scrape ran and how it went
RAW = ROOT / "data" / "raw"
PDFS = ROOT / "data" / "pdfs"
OVERRIDES = ROOT / "overrides"


def log(*a):
    print(*a, file=sys.stderr, flush=True)


def season_of(text: str) -> str | None:
    m = re.search(r"\b(fall|autumn|winter|spring|summer|holiday)\b", text, re.I)
    return m.group(1).title() if m else None


def build_schedule(fac_id: str, pdf_path: Path, link_text: str, url: str | None, area_hint=None):
    parsed = parse_pdf(str(pdf_path), area_hint=area_hint)
    raw_dir = RAW / fac_id
    raw_dir.mkdir(parents=True, exist_ok=True)
    (raw_dir / (pdf_path.stem + ".txt")).write_text(parsed["text"])
    dr = find_date_range(link_text) or parsed["date_range"]
    label = re.sub(r"\(\s*pdf[^)]*\)", "", link_text, flags=re.I).strip() or parsed["title"] or pdf_path.stem
    n = len(parsed["sessions"])
    return {
        "title": label,
        "season": season_of(label) or season_of(parsed["text"][:400]),
        "pdf_url": url,
        "valid_from": dr[0] if dr else None,
        "valid_to": dr[1] if dr else None,
        "closures": parsed["closures"],
        "sessions": parsed["sessions"],
        "parse": {
            "strategy": parsed["strategy"],
            "counts": parsed["counts"],
            "status": "ok" if n >= 5 else ("partial" if n else "failed"),
        },
    }


def write_status(run_at: str, ok: bool, message: str, facilities: int = 0, sessions: int = 0):
    """Record this run for the "Last scraped" label on the page."""
    prev = {}
    if STATUS.exists():
        try:
            prev = json.loads(STATUS.read_text())
        except Exception:
            pass
    status = {
        "last_run_at": run_at,
        "last_run_ok": ok,
        "message": message,
        "last_success_at": run_at if ok else prev.get("last_success_at"),
        "facilities": facilities if ok else prev.get("facilities", 0),
        "sessions": sessions if ok else prev.get("sessions", 0),
    }
    STATUS.parent.mkdir(parents=True, exist_ok=True)
    STATUS.write_text(json.dumps(status, indent=1) + "\n")


def apply_overrides(facilities: dict[str, dict]):
    """overrides/*.json: hand-entered sessions for PDFs the parser can't read.

    {"facility": "Pan Am Pool", "replace": true, "address": "...",
     "valid_from": "2026-09-08", "valid_to": "2026-12-22",
     "sessions": [{"day": "Monday", "start": "06:00", "end": "08:00", "activity": "Lane swim"}]}
    """
    from .parse import day_index

    for path in sorted(OVERRIDES.glob("*.json")):
        ov = json.loads(path.read_text())
        fid = fetch.slugify(ov["facility"])
        fac = facilities.setdefault(fid, {"id": fid, "name": ov["facility"], "url": ov.get("url"),
                                          "address": None, "schedules": []})
        if ov.get("address"):
            fac["address"] = ov["address"]
        sessions = []
        for s in ov.get("sessions", []):
            d = s["day"] if isinstance(s["day"], int) else day_index(s["day"])
            sessions.append({"day": d, "start": s["start"], "end": s["end"], "activity": s["activity"],
                             "area": s.get("area"), "category": s.get("category") or categorize(s["activity"], s.get("area"))})
        sched = {"title": ov.get("title", "Manual entry"), "season": ov.get("season"), "pdf_url": ov.get("pdf_url"),
                 "valid_from": ov.get("valid_from"), "valid_to": ov.get("valid_to"), "closures": ov.get("closures", []),
                 "sessions": sessions, "parse": {"strategy": "override", "counts": {}, "status": "ok"}}
        if ov.get("replace"):
            fac["schedules"] = [sched]
        else:
            fac["schedules"].append(sched)
        log(f"override applied: {path.name} -> {fac['name']}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pdf-dir", type=Path, help="parse local PDFs instead of crawling")
    ap.add_argument("--force", action="store_true", help="write output even if the sanity check fails")
    ap.add_argument("--out", type=Path, default=OUT)
    args = ap.parse_args(argv)

    run_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    try:
        return run(args, run_at)
    except Exception as exc:
        log(f"build failed: {exc!r}")
        write_status(run_at, False, f"Scrape failed: {type(exc).__name__}")
        return 1


def run(args, run_at: str) -> int:
    cfg = json.loads(CONFIG.read_text())
    aliases = cfg.get("facility_aliases", {})
    facilities: dict[str, dict] = {}

    def fac_for(name: str, url: str | None, address: str | None = None) -> dict:
        name = aliases.get(name, name)
        fid = fetch.slugify(name)
        return facilities.setdefault(fid, {"id": fid, "name": name, "url": url, "address": address, "schedules": []})

    if args.pdf_dir:
        for pdf in sorted(args.pdf_dir.glob("*.pdf")):
            name = pdf.stem.replace("_", " ").replace("-", " ").title()
            fac = fac_for(name, None)
            log(f"parse {pdf.name}")
            fac["schedules"].append(build_schedule(fac["id"], pdf, pdf.stem, None))
    else:
        fetcher = fetch.Fetcher(delay=cfg.get("request_delay_seconds", 1.0))
        pages = fetch.crawl(cfg, fetcher, log=log)
        log(f"found {len(pages)} facilities with schedule links")
        for page in pages:
            fac = fac_for(page.name, page.url, page.address)
            for link in page.schedules:
                log(f"  {page.name}: {link.text}  <{link.url}>")
                try:
                    pdf = fetch.download(link.url, PDFS / fac["id"], fetcher)
                except Exception as exc:
                    log(f"    ! download failed: {exc}")
                    continue
                if not pdf:
                    log("    ! not a PDF, skipped")
                    continue
                try:
                    sched = build_schedule(fac["id"], pdf, link.text, link.url)
                except Exception as exc:
                    log(f"    ! parse failed: {exc}")
                    continue
                log(f"    -> {len(sched['sessions'])} sessions via {sched['parse']['strategy']} {sched['parse']['counts']}")
                fac["schedules"].append(sched)

    apply_overrides(facilities)

    # Drop schedules that ended more than two weeks ago, and facilities left empty.
    cutoff = (date.today() - timedelta(days=14)).isoformat()
    for fac in facilities.values():
        fac["schedules"] = [s for s in fac["schedules"] if not s["valid_to"] or s["valid_to"] >= cutoff]
    report = [{"facility": f["name"], "title": s["title"], "pdf_url": s["pdf_url"], **s["parse"],
               "sessions": len(s["sessions"])} for f in facilities.values() for s in f["schedules"]]
    kept = sorted((f for f in facilities.values() if any(s["sessions"] for s in f["schedules"])),
                  key=lambda f: f["name"].lower())
    for f in kept:
        f["schedules"] = [s for s in f["schedules"] if s["sessions"]]

    total = sum(len(s["sessions"]) for f in kept for s in f["schedules"])
    data = {
        "generated_at": run_at,
        "source": cfg["start_pages"][0],
        "sample": False,
        "facilities": kept,
    }
    report_data = {"schedules": report}

    # Sanity check against the last good build.
    prev, prev_total = None, 0
    if args.out.exists():
        try:
            prev = json.loads(args.out.read_text())
            if not prev.get("sample"):
                prev_total = sum(len(s["sessions"]) for f in prev["facilities"] for s in f["schedules"])
        except Exception:
            prev = None
    log(f"total: {len(kept)} facilities, {total} sessions (previous build: {prev_total})")
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text(json.dumps(report_data, indent=1) + "\n")
    min_ratio = cfg.get("min_session_ratio", 0.5)
    if not args.force and (total == 0 or (prev_total and total < prev_total * min_ratio)):
        log("sanity check failed: keeping the previous schedules.json (use --force to override)")
        write_status(run_at, False, f"Found {total} times (last good run: {prev_total}); kept previous data")
        return 1
    write_status(run_at, True, "OK", len(kept), total)
    # Keep the old timestamp when nothing changed, so a run with no changes
    # only touches scrape.json.
    if prev and not prev.get("sample") and prev.get("facilities") == data["facilities"]:
        data["generated_at"] = prev["generated_at"]
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(data, indent=1) + "\n")
    log(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

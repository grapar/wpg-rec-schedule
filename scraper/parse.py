"""Turn a City of Winnipeg schedule PDF into a list of weekly sessions.

The City's PDFs are not machine-readable data, and their layout varies by
facility and season. So this module tries several strategies and keeps the
best result:

1. ``tables`` - ruled tables found by pdfplumber, with day names as column
   headers (or as row labels).
2. ``words``  - un-ruled grids: day-name headers are located by position and
   every word below is assigned to the nearest day column.
3. ``lines``  - plain text lists such as "Monday" headings followed by
   "6:00 - 8:00 am Lane swim" lines, or "Aquafit: Mon, Wed, Fri 9-10 am".

Each session is a dict::

    {"day": 0-6 (Monday=0), "start": "HH:MM", "end": "HH:MM",
     "activity": str, "area": str|None, "category": str}
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date

import pdfplumber

# --------------------------------------------------------------------------
# Days
# --------------------------------------------------------------------------

DAY_NAMES = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
_DAY_WORD = (
    r"mon(?:day)?|tue(?:s(?:day)?)?|wed(?:nesday)?|thu(?:r(?:s(?:day)?)?)?"
    r"|fri(?:day)?|sat(?:urday)?|sun(?:day)?"
)
DAY_RE = re.compile(rf"\b({_DAY_WORD})\b\.?", re.I)
# "Monday to Friday", "Mon - Fri", "Mon.–Thurs."
DAY_RANGE_RE = re.compile(rf"\b({_DAY_WORD})\.?\s*(?:-|–|—|to|through|thru)\s*({_DAY_WORD})\b\.?", re.I)
WEEKDAYS_RE = re.compile(r"\bweekdays\b", re.I)
WEEKENDS_RE = re.compile(r"\bweekends?\b", re.I)
DAILY_RE = re.compile(r"\b(daily|every day|7 days a week)\b", re.I)


def day_index(word: str) -> int | None:
    w = word.lower().strip(". ")[:3]
    for i, name in enumerate(DAY_NAMES):
        if name.startswith(w) and len(w) == 3:
            return i
    return None


def is_day_word(word: str) -> bool:
    return bool(re.fullmatch(rf"({_DAY_WORD})\.?:?", word.strip(), re.I))


def days_in_text(text: str) -> list[int]:
    """All days mentioned in ``text``, expanding ranges like "Mon-Fri"."""
    found: set[int] = set()
    consumed = text
    for m in DAY_RANGE_RE.finditer(text):
        a, b = day_index(m.group(1)), day_index(m.group(2))
        if a is not None and b is not None:
            i = a
            while True:
                found.add(i)
                if i == b:
                    break
                i = (i + 1) % 7
        consumed = consumed.replace(m.group(0), " ")
    for m in DAY_RE.finditer(consumed):
        i = day_index(m.group(1))
        if i is not None:
            found.add(i)
    if WEEKDAYS_RE.search(text):
        found.update(range(5))
    if WEEKENDS_RE.search(text):
        found.update((5, 6))
    if DAILY_RE.search(text):
        found.update(range(7))
    return sorted(found)


def strip_days(text: str) -> str:
    text = DAY_RANGE_RE.sub(" ", text)
    text = DAY_RE.sub(" ", text)
    text = WEEKDAYS_RE.sub(" ", text)
    text = WEEKENDS_RE.sub(" ", text)
    text = DAILY_RE.sub(" ", text)
    return text


# --------------------------------------------------------------------------
# Times
# --------------------------------------------------------------------------

_T = r"(?:(?P<{p}h>\d{{1,2}})(?:[:.](?P<{p}m>\d{{2}}))?\s*(?P<{p}ap>[ap]\.?\s?m\.?|[ap]\b)?|(?P<{p}word>noon|midnight))"
TIME_RANGE_RE = re.compile(
    _T.format(p="s") + r"\s*(?:-|–|—|to|until)\s*" + _T.format(p="e"),
    re.I,
)


def _to_minutes(h: str | None, m: str | None, ap: str | None, word: str | None):
    """Returns (minutes, had_suffix) or None."""
    if word:
        return (12 * 60 if word.lower() == "noon" else 24 * 60), True
    hour = int(h)
    minute = int(m) if m else 0
    if minute > 59 or hour > 24:
        return None
    if ap:
        ap = ap.lower()[0]
        if hour > 12:
            return None
        if ap == "p" and hour != 12:
            hour += 12
        if ap == "a" and hour == 12:
            hour = 0
        return hour * 60 + minute, True
    if hour > 12:  # 24h clock, only with minutes ("18:00"), never bare "19"
        return (hour * 60 + minute, True) if m else None
    return hour * 60 + minute, False


def _guess_meridiem(mins: int) -> int:
    """No am/pm anywhere: 7:00-11:59 are mornings, 12-6:59 are afternoons/evenings."""
    hour = mins // 60
    if 1 <= hour <= 6:
        return mins + 12 * 60
    return mins


def parse_time_range(match: re.Match) -> tuple[int, int] | None:
    g = match.groupdict()
    s = _to_minutes(g["sh"], g["sm"], g["sap"], g["sword"])
    e = _to_minutes(g["eh"], g["em"], g["eap"], g["eword"])
    if not s or not e:
        return None
    (smin, s_suf), (emin, e_suf) = s, e
    # Reject things like "8 - 19" (dates) that carry no time signal at all.
    if not (g["sm"] or g["em"] or s_suf or e_suf):
        return None
    if not s_suf and e_suf:
        # "11:30 - 1 pm" / "6:30 - 7:30 pm": borrow the end's meridiem.
        ap = (g["eap"] or "").lower()[:1]
        if ap == "p" and smin < 12 * 60 and smin + 12 * 60 < emin:
            smin += 12 * 60
    elif not s_suf and not e_suf:
        smin, emin = _guess_meridiem(smin), _guess_meridiem(emin)
    elif s_suf and not e_suf:
        if emin <= smin and emin + 12 * 60 > smin:
            emin += 12 * 60
    if emin <= smin:
        return None
    if emin - smin > 18 * 60:
        return None
    return smin, emin


def fmt(mins: int) -> str:
    return f"{mins // 60:02d}:{mins % 60:02d}"


# --------------------------------------------------------------------------
# Categories
# --------------------------------------------------------------------------

CATEGORY_RULES = [
    ("hours", r"\b(facility|building|centre|center|pool|complex)\s+hours\b|\bhours of operation\b|\bopen hours\b"),
    ("swim", r"swim|aqua|lane|pool|lesson|slide|diving|deep water|hot tub|whirlpool|wading"),
    ("skate", r"skat|hockey|shinny|ice\b|arena"),
    ("gym", r"basketball|volleyball|pickleball|badminton|soccer|futsal|gym\b|gymnasium|sports?\b|table tennis|floor hockey"),
    ("track", r"track|walking|running"),
    ("fitness", r"fit|yoga|spin|cycl|zumba|pilates|strength|cardio|boot ?camp|hiit|barre|stretch|tai chi|"
                r"weight|core|circuit|conditioning|dance|step|kettlebell|tabata|bootcamp|mobility|class"),
]


def categorize(activity: str, area: str | None = None) -> str:
    text = f"{activity} {area or ''}".lower()
    for cat, pattern in CATEGORY_RULES:
        if re.search(pattern, text):
            return cat
    return "other"


# --------------------------------------------------------------------------
# Text helpers
# --------------------------------------------------------------------------

NOISE_RE = re.compile(
    r"^(last updated|schedule(s)? (is|are) subject|subject to change|call 311|visit winnipeg|"
    r"winnipeg\.ca|page \d+|\*+$|for more information|please note|note:)",
    re.I,
)


def clean_label(text: str) -> str:
    text = re.sub(r"[•●▪■◦*†‡]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip(" -–—:;,|/&")
    return text


def is_noise(text: str) -> bool:
    t = text.strip()
    return not t or bool(NOISE_RE.search(t)) or not re.search(r"[A-Za-z]", t)


def parse_cell(text: str, fallback_label: str | None = None) -> list[tuple[int, int, str]]:
    """Find every time range in a block of text and pair it with its activity.

    The activity may sit before ("Aquafit 9-10 am") or after ("9-10 am Aquafit")
    the time. We look at which side has text to decide. If none, use
    ``fallback_label`` (for example the row label of a table).
    """
    if not text:
        return []
    text = text.replace("–", "-").replace("—", "-")
    matches = [m for m in TIME_RANGE_RE.finditer(text) if parse_time_range(m)]
    if not matches:
        return []
    segs = [text[: matches[0].start()]]
    for a, b in zip(matches, matches[1:]):
        segs.append(text[a.end(): b.start()])
    segs.append(text[matches[-1].end():])
    segs = [clean_label(s) for s in segs]
    segs = ["" if is_noise(s) else s for s in segs]

    inner = segs[1:-1]
    heading_only = bool(segs[0]) and not any(inner) and not segs[-1]
    activity_before = bool(segs[0]) and not segs[-1]
    if len(matches) > 1 and segs[0] and segs[-1] and all(inner):
        # Text on both sides and between every pair: the first line decides.
        activity_before = text.strip().split("\n")[0].strip() == segs[0]

    out = []
    for i, m in enumerate(matches):
        smin, emin = parse_time_range(m)
        if heading_only:
            # "Lane Swim\n6-8 am\n12-1 pm": the heading applies to every time.
            label = segs[0]
        elif activity_before:
            label = segs[i] or segs[0]
        else:
            label = segs[i + 1] or segs[0]
        label = label or (fallback_label or "")
        label = clean_label(strip_days(label)) or clean_label(fallback_label or "") or "Drop-in"
        out.append((smin, emin, label))
    return out


# --------------------------------------------------------------------------
# Strategy results
# --------------------------------------------------------------------------


@dataclass
class Result:
    strategy: str
    sessions: list[dict] = field(default_factory=list)

    def add(self, day: int, smin: int, emin: int, activity: str, area: str | None):
        area = clean_label(area) if area else None
        self.sessions.append({
            "day": day,
            "start": fmt(smin),
            "end": fmt(emin),
            "activity": activity[:120],
            "area": area or None,
            "category": categorize(activity, area),
        })

    def dedupe(self) -> "Result":
        seen, out = set(), []
        for s in self.sessions:
            key = (s["day"], s["start"], s["end"], s["activity"].lower())
            if key not in seen:
                seen.add(key)
                out.append(s)
        out.sort(key=lambda s: (s["day"], s["start"], s["end"], s["activity"]))
        self.sessions = out
        return self


# --------------------------------------------------------------------------
# Strategy 1: ruled tables
# --------------------------------------------------------------------------


def _header_days(row: list) -> dict[int, int]:
    """Map column index -> day index for a header row, if it looks like one."""
    cols = {}
    for ci, cell in enumerate(row):
        if cell and is_day_word(clean_label(str(cell)).split(" ")[0] if cell else ""):
            d = day_index(clean_label(str(cell)).split(" ")[0])
            if d is not None:
                cols[ci] = d
    return cols if len(set(cols.values())) >= 3 else {}


def _fill_merged(row: list) -> list:
    """pdfplumber gives None for cells hidden by a horizontal merge."""
    out, last = [], None
    for cell in row:
        if cell is None:
            out.append(last)
        else:
            out.append(cell)
            last = cell
    return out


def from_tables(pdf, area_hint=None) -> Result:
    res = Result("tables")
    for page in pdf.pages:
        lines = _page_lines(page)
        for table in page.find_tables():
            rows = table.extract()
            area = _area_above(lines, table.bbox[1]) or area_hint
            header = {}
            for row in rows:
                if not row:
                    continue
                hdr = _header_days(row)
                if hdr:
                    header = hdr
                    continue
                row = _fill_merged(row)
                if header:
                    # Days across the top.
                    label_cells = [str(row[ci] or "") for ci in range(len(row)) if ci not in header]
                    label = clean_label(" ".join(label_cells))
                    label_times = parse_cell(label)
                    for ci, d in header.items():
                        if ci >= len(row) or not row[ci]:
                            continue
                        cell = str(row[ci])
                        found = parse_cell(cell, fallback_label=label)
                        if not found and label_times:
                            # Rows are time slots, cells are activity names.
                            act = clean_label(cell)
                            if act and not is_noise(act):
                                for smin, emin, _ in label_times:
                                    res.add(d, smin, emin, act, area)
                            continue
                        for smin, emin, act in found:
                            res.add(d, smin, emin, act, area)
                else:
                    # Days down the side: "Monday | 6-8 am Lane swim | ...".
                    first = clean_label(str(row[0] or ""))
                    days = days_in_text(first) if first else []
                    if not days or len(first) > 40:
                        continue
                    for cell in row[1:]:
                        for smin, emin, act in parse_cell(str(cell or "")):
                            for d in days:
                                res.add(d, smin, emin, act, area)
    return res.dedupe()


# --------------------------------------------------------------------------
# Strategy 2: un-ruled grids (word positions)
# --------------------------------------------------------------------------


def _page_lines(page, tol=3):
    """Group words into visual lines: list of (top, [words])."""
    words = page.extract_words(keep_blank_chars=False, use_text_flow=False, x_tolerance=1.5)
    words.sort(key=lambda w: (round(w["top"]), w["x0"]))
    lines: list[tuple[float, list]] = []
    for w in words:
        if lines and abs(lines[-1][0] - w["top"]) <= tol:
            lines[-1][1].append(w)
        else:
            lines.append((w["top"], [w]))
    for _, ws in lines:
        ws.sort(key=lambda w: w["x0"])
    return lines


def _line_text(ws) -> str:
    return " ".join(w["text"] for w in ws)


def _area_above(lines, y, max_gap=60) -> str | None:
    """The nearest plain heading line just above ``y`` (a section title)."""
    best = None
    for top, ws in lines:
        if top >= y - 1:
            break
        if y - top > max_gap:
            continue
        text = clean_label(_line_text(ws))
        if is_noise(text) or TIME_RANGE_RE.search(text) or days_in_text(text):
            continue
        if len(text) <= 60:
            best = text
    return best


def from_words(pdf, area_hint=None) -> Result:
    res = Result("words")
    for page in pdf.pages:
        lines = _page_lines(page)
        # Find header lines: >= 3 distinct day words on one line.
        headers = []
        for idx, (top, ws) in enumerate(lines):
            day_ws = [(w, day_index(w["text"])) for w in ws if is_day_word(w["text"])]
            if len({d for _, d in day_ws}) >= 3:
                headers.append((idx, top, day_ws))
        if headers:
            for hi, (idx, top, day_ws) in enumerate(headers):
                end_idx = headers[hi + 1][0] if hi + 1 < len(headers) else len(lines)
                area = _area_above(lines, top) or area_hint
                centers = [((w["x0"] + w["x1"]) / 2, d) for w, d in day_ws]
                centers.sort()
                gap = (centers[-1][0] - centers[0][0]) / max(len(centers) - 1, 1)
                label_right = centers[0][0] - gap / 2
                cols: dict[int, list[str]] = {d: [] for _, d in centers}
                col_tops: dict[int, list[float]] = {d: [] for _, d in centers}
                labels: list[tuple[float, str]] = []
                for ltop, ws in lines[idx + 1: end_idx]:
                    label_ws = [w for w in ws if (w["x0"] + w["x1"]) / 2 < label_right]
                    if label_ws:
                        t = clean_label(_line_text(label_ws))
                        if t and not is_noise(t):
                            if labels and ltop - labels[-1][0] < 14 and not TIME_RANGE_RE.search(t):
                                labels[-1] = (labels[-1][0], labels[-1][1] + " " + t)
                            else:
                                labels.append((ltop, t))
                    by_col: dict[int, list] = {}
                    for w in ws:
                        cx = (w["x0"] + w["x1"]) / 2
                        if cx < label_right:
                            continue
                        d = min(centers, key=lambda c: abs(c[0] - cx))[1]
                        by_col.setdefault(d, []).append(w)
                    for d, cws in by_col.items():
                        cols[d].append(_line_text(cws))
                        col_tops[d].append(ltop)

                def label_at(y):
                    best = None
                    for lt, t in labels:
                        if lt <= y + 2:
                            best = t
                    return best

                for d in cols:
                    # Split a column into blocks at each line that starts a time.
                    block, block_top = [], None
                    blocks = []
                    for text, t in zip(cols[d], col_tops[d]):
                        if TIME_RANGE_RE.search(text) and block and TIME_RANGE_RE.search(" ".join(block)):
                            # New time range starts; keep activity text that
                            # trailed the previous time in the previous block.
                            blocks.append((block_top, "\n".join(block)))
                            block, block_top = [], None
                        if block_top is None:
                            block_top = t
                        block.append(text)
                    if block:
                        blocks.append((block_top, "\n".join(block)))
                    for bt, text in blocks:
                        for smin, emin, act in parse_cell(text, fallback_label=label_at(bt)):
                            res.add(d, smin, emin, act, area)
    return res.dedupe()


# --------------------------------------------------------------------------
# Strategy 3: text lines
# --------------------------------------------------------------------------


def from_lines(pdf, area_hint=None) -> Result:
    res = Result("lines")
    for page in pdf.pages:
        text = page.extract_text() or ""
        days_ctx: list[int] = []
        heading: str | None = None
        area = area_hint
        for raw in text.split("\n"):
            line = raw.strip()
            if not line or is_noise(line):
                continue
            days = days_in_text(line)
            has_time = bool(TIME_RANGE_RE.search(line))
            if days and not has_time:
                days_ctx = days
                rest = clean_label(strip_days(line))
                if rest and not is_noise(rest):
                    heading = rest
                continue
            if not has_time:
                t = clean_label(line)
                if len(t) <= 60:
                    heading = t
                continue
            use_days = days or days_ctx
            if not use_days:
                continue
            for smin, emin, act in parse_cell(strip_days(line), fallback_label=heading):
                for d in use_days:
                    res.add(d, smin, emin, act, area)
    return res.dedupe()


# --------------------------------------------------------------------------
# Metadata: date range, closures
# --------------------------------------------------------------------------

MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august",
          "september", "october", "november", "december"]
_MON = r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?"
DATE_RANGE_RE = re.compile(
    rf"{_MON}\s+(\d{{1,2}})(?:,?\s*(\d{{4}}))?\s*(?:-|–|—|to|until|through)\s*(?:{_MON}\s+)?(\d{{1,2}}),?\s*(\d{{4}})",
    re.I,
)
SINGLE_DATE_RE = re.compile(rf"{_MON}\s+(\d{{1,2}})(?:,?\s*(\d{{4}}))?", re.I)


def _month(name: str) -> int:
    n = name.lower()[:3]
    return next(i + 1 for i, m in enumerate(MONTHS) if m.startswith(n))


def find_date_range(text: str) -> tuple[str, str] | None:
    m = DATE_RANGE_RE.search(text.replace("–", "-"))
    if not m:
        return None
    m1, d1, y1, m2, d2, y2 = m.groups()
    try:
        mo1, mo2 = _month(m1), _month(m2 or m1)
        year2 = int(y2)
        year1 = int(y1) if y1 else (year2 if mo1 <= mo2 else year2 - 1)
        return date(year1, mo1, int(d1)).isoformat(), date(year2, mo2, int(d2)).isoformat()
    except (ValueError, StopIteration):
        return None


def _closure_date(mon: str, day: str, yr: str | None, date_range) -> str | None:
    try:
        mo = _month(mon)
        if yr:
            year = int(yr)
        elif date_range:
            # Winter schedules span the new year.
            start = date.fromisoformat(date_range[0])
            year = start.year + 1 if mo < start.month else start.year
        else:
            return None
        return date(year, mo, int(day)).isoformat()
    except (ValueError, StopIteration):
        return None


def find_closures(text: str, date_range: tuple[str, str] | None) -> list[dict]:
    """Lines mentioning "closed" plus a date: shown as a warning in the UI."""
    out = []
    for line in text.split("\n"):
        if not re.search(r"\bclos(ed|ure)\b", line, re.I):
            continue
        note = clean_label(line)[:160]
        for m in SINGLE_DATE_RE.finditer(line):
            mon, day, yr = m.groups()
            days = [day]
            # "December 24, 25 and 26": extra day numbers after the first.
            more = re.match(r"((?:\s*(?:,|and|&)\s*\d{1,2}\b(?![:\d]))+)", line[m.end():])
            if more and not yr:
                days += re.findall(r"\d{1,2}", more.group(1))
            for d in days:
                iso = _closure_date(mon, d, yr, date_range)
                if iso:
                    out.append({"date": iso, "note": note})
    seen, uniq = set(), []
    for c in out:
        if c["date"] not in seen:
            seen.add(c["date"])
            uniq.append(c)
    return uniq


# --------------------------------------------------------------------------
# Entry point
# --------------------------------------------------------------------------

STRATEGIES = [from_tables, from_words, from_lines]


def parse_pdf(path: str, area_hint: str | None = None) -> dict:
    with pdfplumber.open(path) as pdf:
        text = "\n".join((p.extract_text() or "") for p in pdf.pages)
        results = []
        for strat in STRATEGIES:
            try:
                results.append(strat(pdf, area_hint))
            except Exception as exc:  # one bad strategy must not sink the rest
                results.append(Result(strat.__name__.replace("from_", "") + f" (error: {exc})"))
    # Strategies are in priority order; take the first that finds a real
    # schedule, otherwise whichever found the most.
    chosen = next((r for r in results if len(r.sessions) >= 5), None)
    if chosen is None:
        chosen = max(results, key=lambda r: len(r.sessions))
    title_line = next((clean_label(l) for l in text.split("\n") if clean_label(l) and not is_noise(l)), None)
    dr = find_date_range(text)
    return {
        "strategy": chosen.strategy,
        "counts": {r.strategy: len(r.sessions) for r in results},
        "sessions": chosen.sessions,
        "title": title_line,
        "date_range": dr,
        "closures": find_closures(text, dr),
        "text": text,
    }


if __name__ == "__main__":
    import json
    import sys

    for p in sys.argv[1:]:
        r = parse_pdf(p)
        r.pop("text")
        print(json.dumps(r, indent=2))

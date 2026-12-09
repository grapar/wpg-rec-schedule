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
    ("swim", r"swim|aqua|lane|pool|lesson|slide|diving|deep water|hot tub|whirlpool|wading|lap jog|water walk"),
    ("skate", r"skat|hockey|shinny|ice\b|arena"),
    ("gym", r"basketball|volleyball|pickleball|badminton|soccer|futsal|gym\b|gymnasium|sports?\b|table tennis|floor hockey"),
    ("track", r"track|walking|running"),
    ("fitness", r"fit|yoga|spin|cycl|zumba|pilates|strength|cardio|boot ?camp|hiit|barre|stretch|tai chi|"
                r"weight|core|circuit|abs\b|butt|thigh|glute|conditioning|dance|step|kettlebell|tabata|bootcamp|mobility|class"),
]


# Long-running amenity rows ("Fitness centre 6 a.m. - 8:30 p.m.") are opening
# hours, not activities: the page shows them as the "open" band.
AMENITY_RE = re.compile(r"fitness cent(re|er)|weight room|sauna|steam room|hot tub|whirlpool|building|facility", re.I)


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
    text = re.sub(r"[•●▪■◦*†‡_]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip(" -–—:;,|/&")
    return text


def is_noise(text: str) -> bool:
    t = text.strip()
    return not t or bool(NOISE_RE.search(t)) or not re.search(r"[A-Za-z]", t)


def normalize(text: str) -> str:
    """Repair spacing quirks in the City's PDFs: "5: 45 p.m.", "5 :45", "8:3 0", "6– 8"."""
    text = text.replace("\u2013", "-").replace("\u2014", "-").replace("\u2019", "'")
    text = re.sub(r"(\d)\s*:\s*(\d)\s(\d)\b", r"\1:\2\3", text)
    text = re.sub(r"(\d)\s+:\s*(\d)", r"\1:\2", text)
    text = re.sub(r"(\d):\s+(\d)", r"\1:\2", text)
    return text


# Text that qualifies a time rather than naming an activity.
MODIFIER_RE = re.compile(r"^(limited space|reduced space|limited lanes?|partial (pool|lanes?)|lanes? available)$", re.I)
# Parenthetical notes such as "(Starts September 21)" or "(9-19 years)".
NOTE_RE = re.compile(r"\(([^)]{2,60})\)")
# Rows that are not activities people drop in to.
SKIP_ROW_RE = re.compile(r"registration|entry height|closures?", re.I)
# The fine print under a grid: everything below it is ignored.
FOOTER_RE = re.compile(
    r"^(reserve an available|for registration|hours are subject|last updated|\*\s*use of|persons under|track\.|"
    r"schedules? (is|are) subject|for more information)", re.I)


def split_label(text: str) -> tuple[str, str | None]:
    """'Limited space** (Starts Sept 21)' -> ('', 'Limited space · Starts Sept 21')."""
    notes = [m.strip() for m in NOTE_RE.findall(text)]
    text = NOTE_RE.sub(" ", text)
    text = clean_label(text.replace("*", " "))
    if text and MODIFIER_RE.match(text):
        notes.insert(0, text[0].upper() + text[1:].lower())
        text = ""
    return text, (" · ".join(notes) or None)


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

    def add(self, day: int, smin: int, emin: int, activity: str, area: str | None, note: str | None = None):
        area = clean_label(area) if area else None
        activity, extra = split_label(activity)
        note = " · ".join(n for n in (note, extra) if n) or None
        activity = activity or area or "Drop-in"
        if area and area.lower() == activity.lower():
            area = None
        self.sessions.append({
            "day": day,
            "start": fmt(smin),
            "end": fmt(emin),
            "activity": activity[:120],
            "area": area or None,
            "category": "hours" if (emin - smin >= 240 and AMENITY_RE.search(activity)) else categorize(activity, area),
            "note": note,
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


def _phrases(ws, max_gap=5.0):
    """Split a line's words into runs separated by more than a normal space."""
    out = []
    for w in ws:
        if out and w["x0"] - out[-1][-1]["x1"] <= max_gap:
            out[-1].append(w)
        else:
            out.append([w])
    return out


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
    """Grids laid out by position, with day names across the top.

    The City's PDFs come in two shapes, and one rule reads both:

    * pools: a row label on the left ("Lap swim") and times in each day's
      cell, sometimes headed by a qualifier ("Limited space") or a specific
      class ("Aqualite-Combo");
    * fitness: no row labels; each cell is a class name with its time below,
      and "_" marks an empty cell.

    So the text just above a time names it. A qualifier becomes a note, and
    with no name above, the row label is used.
    """
    res = Result("words")
    for page in pdf.pages:
        lines = _page_lines(page)
        headers = []
        for idx, (top, ws) in enumerate(lines):
            day_ws = [(w, day_index(w["text"])) for w in ws if is_day_word(w["text"])]
            if len({d for _, d in day_ws}) >= 3:
                headers.append((idx, top, day_ws))
        for hi, (idx, top, day_ws) in enumerate(headers):
            end_idx = headers[hi + 1][0] if hi + 1 < len(headers) else len(lines)
            centers = sorted(((w["x0"] + w["x1"]) / 2, d) for w, d in day_ws)
            gap = (centers[-1][0] - centers[0][0]) / max(len(centers) - 1, 1)
            label_right = centers[0][0] - gap / 2
            cols: dict[int, list[tuple[float, str]]] = {d: [] for _, d in centers}
            labels: list[tuple[float, str]] = []
            for ltop, ws in lines[idx + 1: end_idx]:
                if FOOTER_RE.search(clean_label(_line_text(ws))):
                    break
                label_ws = [w for w in ws if (w["x0"] + w["x1"]) / 2 < label_right]
                if label_ws:
                    t = clean_label(_line_text(label_ws))
                    if t and not is_noise(t) and not TIME_RANGE_RE.search(normalize(t)):
                        if labels and ltop - labels[-1][0] < 14:
                            labels[-1] = (labels[-1][0], labels[-1][1] + " " + t)
                        else:
                            labels.append((ltop, t))
                by_col: dict[int, list] = {}
                for phrase in _phrases(ws):
                    # Place a phrase by where it starts, so a long cell that
                    # runs toward the next column stays in its own.
                    x = phrase[0]["x0"] + 2
                    if (phrase[0]["x0"] + phrase[0]["x1"]) / 2 < label_right:
                        continue
                    d = min(centers, key=lambda c: abs(c[0] - gap / 2 - x) if x >= c[0] - gap / 2 else 1e9)[1]
                    by_col.setdefault(d, []).extend(phrase)
                for d, cws in by_col.items():
                    cols[d].append((ltop, _line_text(cws)))

            def band(y):
                """Index and text of the row label whose band contains y."""
                best = (-1, None)
                for i, (lt, t) in enumerate(labels):
                    if lt <= y + 2:
                        best = (i, t)
                return best

            # Usually the name sits above its time. If there are no row labels
            # and most columns open with a time, names are below: read upward.
            def starts_with_time(items):
                for _, t in items:
                    if clean_label(t):
                        return bool(TIME_RANGE_RE.search(normalize(t)))
                return False
            below = not labels and sum(starts_with_time(v) for v in cols.values()) > len(cols) / 2

            for d, items in cols.items():
                if below:
                    items = list(reversed(items))
                pending: list[str] = []
                cur_band = None
                last = None  # most recent session in this column, for trailing notes
                for ltop, raw in items:
                    bi, row = band(ltop)
                    if bi != cur_band:
                        pending, cur_band = [], bi
                    if row and SKIP_ROW_RE.search(row):
                        continue
                    text = normalize(raw)
                    matches = [m for m in TIME_RANGE_RE.finditer(text) if parse_time_range(m)]
                    if not matches:
                        t = clean_label(text)
                        if not t:            # "_" or blank: an empty cell
                            pending = []
                        elif NOTE_RE.fullmatch(t.strip()) and last is not None and not pending:
                            n = NOTE_RE.fullmatch(t.strip()).group(1).strip()
                            last["note"] = " · ".join(x for x in (last.get("note"), n) if x)
                        elif not is_noise(t):
                            pending.append(t)
                        continue
                    pos = 0
                    for m in matches:
                        before = clean_label(text[pos:m.start()])
                        if before:
                            pending.append(before)
                        smin, emin = parse_time_range(m)
                        res.add(d, smin, emin, " ".join(pending), row)
                        last = res.sessions[-1]
                        pending = []
                        pos = m.end()
                    after = text[pos:].strip()
                    if after:
                        if NOTE_RE.fullmatch(after) and last is not None:
                            n = NOTE_RE.fullmatch(after).group(1).strip()
                            last["note"] = " · ".join(x for x in (last.get("note"), n) if x)
                        elif clean_label(after):
                            pending.append(clean_label(after))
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


CLOSURE_HEAD_RE = re.compile(r"\b(facility closures?|closures?|no classes|holiday hours|closed)\s*:", re.I)


def find_closures(text: str, date_range: tuple[str, str] | None) -> list[dict]:
    """Dates the PDF lists as closures: shown as a warning in the UI.

    Either a line says "closed" next to a date, or dates follow a heading such
    as "Facility closures:" / "No Classes:" within the next few lines.
    """
    out = []
    lines = [l.strip() for l in text.split("\n")]
    in_block = 0
    prev = ""
    dangling = ""   # "Thanksgiving Day -" waiting for its date on a later line
    for line in lines:
        if CLOSURE_HEAD_RE.search(line) and not SINGLE_DATE_RE.search(line):
            in_block = 10           # a heading with its dates on the lines below
        elif in_block:
            in_block -= 1
            if re.match(r"\s*open\b", line, re.I):
                prev = line
                continue
        mentions = re.search(r"\bclos(ed|ure)\b", line, re.I)
        if not (mentions or in_block):
            prev = line
            continue
        # "Schedule effective September 27 - December 12" is not a closure.
        scan = DATE_RANGE_RE.sub(" ", normalize(line))
        scan = re.sub(r"schedule effective.*", " ", scan, flags=re.I)
        found = list(SINGLE_DATE_RE.finditer(scan))
        if not found:
            if normalize(line).rstrip().endswith("-"):
                dangling = line
            prev = line
            continue
        label = clean_label(CLOSURE_HEAD_RE.sub(" ", line))
        if dangling:
            label = clean_label(dangling + " " + label)
            dangling = ""
        elif prev and len(clean_label(SINGLE_DATE_RE.sub(" ", label))) < 12:
            label = clean_label(prev + " " + label)
        note = label[:160]
        for m in found:
            mon, day, yr = m.groups()
            days = [day]
            # "December 24, 25 and 26": extra day numbers after the first.
            more = re.match(r"((?:\s*(?:,|and|&)\s*\d{1,2}\b(?![:\d]))+)", scan[m.end():])
            if more and not yr:
                days += re.findall(r"\d{1,2}", more.group(1))
            for d in days:
                iso = _closure_date(mon, d, yr, date_range)
                if iso:
                    out.append({"date": iso, "note": note})
        prev = line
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


class _Pages:
    """A pdf-like holder of cleaned pages."""

    def __init__(self, pages):
        self.pages = pages


def parse_pdf(path: str, area_hint: str | None = None) -> dict:
    with pdfplumber.open(path) as raw:
        # Bold text in these PDFs is drawn twice, which reads as "BBoolldd".
        pdf = _Pages([p.dedupe_chars(tolerance=1) for p in raw.pages])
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

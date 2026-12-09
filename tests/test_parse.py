"""Parser tests against synthetic PDFs in the layouts the City tends to use.

These prove the code paths work; they are no substitute for running the
build against the real PDFs (see README, "Checking the parser").
"""

import re

import pytest
from reportlab.lib import colors
from reportlab.lib.pagesizes import landscape, letter
from reportlab.pdfgen import canvas
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph
from reportlab.lib.styles import getSampleStyleSheet

from scraper.parse import (TIME_RANGE_RE, categorize, days_in_text, find_closures,
                           find_date_range, parse_cell, parse_pdf, parse_time_range)


def tr(text):
    m = TIME_RANGE_RE.search(text)
    return parse_time_range(m) if m else None


@pytest.mark.parametrize("text,expected", [
    ("6:00 - 8:00 am", (360, 480)),
    ("6:30-7:30 pm", (1110, 1170)),
    ("11:30 am - 1 pm", (690, 780)),
    ("11:30 - 1 pm", (690, 780)),
    ("noon - 1:00 pm", (720, 780)),
    ("9 am – noon", (540, 720)),
    ("7pm - 9pm", (1140, 1260)),
    ("18:00 - 19:30", (1080, 1170)),
    ("1:00 - 3:00", (780, 900)),        # no meridiem: afternoon
    ("9:15 - 10:15", (555, 615)),       # no meridiem: morning
    ("10 am to 12 pm", (600, 720)),
    ("8:30 p.m. - 9:30 p.m.", (1230, 1290)),
])
def test_time_ranges(text, expected):
    assert tr(text) == expected


@pytest.mark.parametrize("text", ["September 8 - 19", "Room 101 - 103", "2026 - 2027"])
def test_not_times(text):
    assert tr(text) is None


def test_days():
    assert days_in_text("Monday to Friday") == [0, 1, 2, 3, 4]
    assert days_in_text("Mon, Wed & Fri") == [0, 2, 4]
    assert days_in_text("Sat - Sun") == [5, 6]
    assert days_in_text("Fri - Mon") == [0, 4, 5, 6]
    assert days_in_text("Weekends") == [5, 6]


def test_parse_cell_orientations():
    assert parse_cell("6:00-8:00 am Lane Swim\n12-1 pm Aquafit") == [(360, 480, "Lane Swim"), (720, 780, "Aquafit")]
    assert parse_cell("Lane Swim 6:00-8:00 am") == [(360, 480, "Lane Swim")]
    assert parse_cell("Lane Swim\n6-8 am\n12-1 pm") == [(360, 480, "Lane Swim"), (720, 780, "Lane Swim")]
    assert parse_cell("6-8 am", fallback_label="Public Skate") == [(360, 480, "Public Skate")]


def test_categories():
    assert categorize("Lane Swim") == "swim"
    assert categorize("Aquafit Deep") == "swim"
    assert categorize("Spin & Core") == "fitness"
    assert categorize("Drop-in Pickleball") == "gym"
    assert categorize("Public Skate") == "skate"
    assert categorize("Facility Hours") == "hours"


def test_dates():
    assert find_date_range("Fall September 8 - December 19, 2026 (PDF, 41KB)") == ("2026-09-08", "2026-12-19")
    assert find_date_range("Winter December 29 - March 28, 2027") == ("2026-12-29", "2027-03-28")
    assert find_date_range("Effective Jan. 5 to Mar. 29, 2027") == ("2027-01-05", "2027-03-29")
    c = find_closures("Closed: December 25 and 26\nOpen Jan 1", ("2026-09-08", "2026-12-19"))
    assert [x["date"] for x in c] == ["2026-12-25", "2026-12-26"]
    c = find_closures("Closed January 1", ("2026-12-29", "2027-03-28"))
    assert c[0]["date"] == "2027-01-01"


# ---------------------------------------------------------------- PDF layouts

DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


@pytest.fixture
def ruled_grid(tmp_path):
    """Days across the top, ruled cells, several entries per cell, a merged row."""
    path = tmp_path / "ruled.pdf"
    doc = SimpleDocTemplate(str(path), pagesize=landscape(letter))
    styles = getSampleStyleSheet()
    data = [
        ["", *DAYS],
        ["Lane Swim", "6:00 - 8:00 am\n12 - 1 pm", "6:00 - 8:00 am", "6:00 - 8:00 am", "6:00 - 8:00 am", "6:00 - 8:00 am", "9 - 11 am", ""],
        ["Classes", "9:15-10:15 am Aquafit", "", "9:15-10:15 am Aquafit", "", "7 - 8 pm Yoga", "", "1 - 2 pm Zumba"],
        ["Family Swim", "", "", "", "", "", "1:00 - 4:00 pm", "1:00 - 4:00 pm"],
    ]
    t = Table(data)
    t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.5, colors.black), ("FONTSIZE", (0, 0), (-1, -1), 7)]))
    doc.build([Paragraph("Last updated: Tuesday, September 1, 2026", styles["Normal"]),
               Paragraph("Leisure Pool", styles["Heading2"]), t])
    return path


@pytest.fixture
def unruled_grid(tmp_path):
    """Same idea with no table lines: text placed in columns."""
    path = tmp_path / "unruled.pdf"
    c = canvas.Canvas(str(path), pagesize=landscape(letter))
    c.setFont("Helvetica-Bold", 12)
    c.drawString(40, 570, "Fitness Centre Drop-in Classes")
    c.setFont("Helvetica-Bold", 9)
    xs = [140 + i * 90 for i in range(7)]
    for x, d in zip(xs, DAYS):
        c.drawString(x, 540, d)
    c.setFont("Helvetica", 8)
    entries = {
        0: [(510, "6:30 - 7:30 am"), (500, "Spin"), (470, "5:30 - 6:30 pm"), (460, "Strength")],
        2: [(510, "6:30 - 7:30 am"), (500, "Spin")],
        3: [(470, "5:30 - 6:30 pm"), (460, "Yoga Flow")],
        5: [(510, "9 - 10 am"), (500, "Bootcamp")],
    }
    for d, items in entries.items():
        for y, text in items:
            c.drawString(xs[d], y, text)
    c.save()
    return path


@pytest.fixture
def line_list(tmp_path):
    path = tmp_path / "lines.pdf"
    c = canvas.Canvas(str(path), pagesize=letter)
    y = 740
    for line in ["Sergeant Example Place", "Fall September 8 - December 19, 2026",
                 "Monday to Friday", "6:00 - 8:00 am Walking track", "11:30 am - 1 pm Pickleball",
                 "Saturday", "10 am - noon Basketball",
                 "Aquafit: Tue & Thu 7 - 8 pm",
                 "Closed: October 12, November 11"]:
        c.drawString(40, y, line)
        y -= 18
    c.save()
    return path


def by_day(sessions):
    out = {}
    for s in sessions:
        out.setdefault(s["day"], []).append((s["start"], s["end"], s["activity"]))
    return out


def test_ruled_grid(ruled_grid):
    r = parse_pdf(str(ruled_grid))
    assert r["strategy"] == "tables"
    d = by_day(r["sessions"])
    assert ("06:00", "08:00", "Lane Swim") in d[0]
    assert ("12:00", "13:00", "Lane Swim") in d[0]
    assert ("09:15", "10:15", "Aquafit") in d[0]
    assert ("19:00", "20:00", "Yoga") in d[4]
    assert ("13:00", "16:00", "Family Swim") in d[6]
    assert ("13:00", "14:00", "Zumba") in d[6]
    assert all(s["area"] == "Leisure Pool" for s in r["sessions"])


def test_unruled_grid(unruled_grid):
    r = parse_pdf(str(unruled_grid))
    assert r["strategy"] == "words"
    d = by_day(r["sessions"])
    assert d[0] == [("06:30", "07:30", "Spin"), ("17:30", "18:30", "Strength")]
    assert d[3] == [("17:30", "18:30", "Yoga Flow")]
    assert d[5] == [("09:00", "10:00", "Bootcamp")]
    assert r["sessions"][0]["category"] == "fitness"


def test_line_list(line_list):
    r = parse_pdf(str(line_list))
    d = by_day(r["sessions"])
    for day in range(5):
        assert ("06:00", "08:00", "Walking track") in d[day]
        assert ("11:30", "13:00", "Pickleball") in d[day]
    assert ("10:00", "12:00", "Basketball") in d[5]
    assert ("19:00", "20:00", "Aquafit") in d[1]
    assert ("19:00", "20:00", "Aquafit") in d[3]
    assert r["date_range"] == ("2026-09-08", "2026-12-19")
    assert [c["date"] for c in r["closures"]] == ["2026-10-12", "2026-11-11"]


# ------------------------------------------------- layouts copied from the City
# Reproductions of real winnipeg.ca PDFs (fall 2026), from the text the first
# scrape extracted: Sunday-first headers, class names above times, "_" for
# empty cells, "Limited space" qualifiers, row labels on pool grids, bold text
# drawn twice, and a "Facility closures:" list.

SUN_FIRST = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"]


def _bold(c, x, y, text):
    """Draw text twice, offset slightly, the way these PDFs render bold."""
    c.drawString(x, y, text)
    c.drawString(x + 0.3, y, text)


def _grid(c, x0, rows, y_top, col_w=95, line_h=11, row_gap=8):
    """rows: list of (row_label, {day_index: [lines...]}). Returns next y."""
    y = y_top
    for label, cells in rows:
        height = max([len(v) for v in cells.values()] + [1])
        if label:
            c.drawString(40, y, label)
        for d, lines in cells.items():
            for k, t in enumerate(lines):
                c.drawString(x0 + d * col_w, y - k * line_h, t)
        y -= height * line_h + row_gap
    return y


@pytest.fixture
def city_fitness(tmp_path):
    path = tmp_path / "fitness.pdf"
    c = canvas.Canvas(str(path), pagesize=landscape(letter))
    c.setFont("Helvetica-Bold", 13)
    _bold(c, 40, 575, "St. Example Centennial")
    c.setFont("Helvetica", 8)
    c.drawString(40, 560, "Drop-in fitness schedule")
    c.drawString(40, 550, "Schedule effective September 8 - December 19, 2026")
    c.drawString(520, 575, "No Classes:")
    c.drawString(520, 565, "Thanksgiving Day - Monday, October 12")
    c.drawString(520, 555, "Remembrance Day - Wednesday, November 11")
    x0 = 60
    c.setFont("Helvetica-Bold", 8)
    for i, d in enumerate(SUN_FIRST):
        c.drawString(x0 + i * 95, 530, d)
    c.setFont("Helvetica", 8)
    # day index here is the column (0 = Sunday)
    rows = [
        (None, {0: ["_"], 1: ["Aqualite - Combo", "8:05 - 8:50 a.m."], 2: ["Aqualite - Combo", "8:05 - 8:50 a.m."], 6: ["_"]}),
        (None, {1: ["Weights", "8:30 - 9:30 a.m."], 2: ["_"], 3: ["Weights", "8:30 - 9:30 a.m."]}),
        (None, {1: ["Beginner Yoga", "5 - 6 p.m.", "(Starts September 21)"], 2: ["Blastin Bootcamp", "5:15 - 6 p.m."],
                6: ["Chair Yoga", "11:45 a.m. - 12:45 p.m."]}),
        (None, {1: ["Muscle Boot Camp", "7 - 8 p.m."], 3: ["Zumba", "6:05- 7:05 p.m."]}),
    ]
    _grid(c, x0, rows, 512)
    c.drawString(40, 380, "Reserve an available space using your Active Living membership. go to winnipeg.ca/dropinfitness")
    c.drawString(40, 368, "Hours are subject to change. Call 311 or visit winnipeg.ca/pools for up-to-date schedule information.")
    c.save()
    return path


@pytest.fixture
def city_pool(tmp_path):
    path = tmp_path / "pool.pdf"
    c = canvas.Canvas(str(path), pagesize=landscape(letter))
    c.setFont("Helvetica-Bold", 13)
    _bold(c, 40, 575, "Example Recreation Complex")
    c.setFont("Helvetica", 8)
    c.drawString(40, 560, "999 Example Ave.")
    c.drawString(40, 550, "Schedule effective September 27 - December 12, 2026")
    c.drawString(520, 575, "Facility closures:")
    c.drawString(520, 565, "Thanksgiving Day -")
    c.drawString(520, 555, "Monday, October 12 (open 2-6 p.m.)")
    x0 = 130
    c.setFont("Helvetica-Bold", 8)
    for i, d in enumerate(SUN_FIRST):
        c.drawString(x0 + i * 90, 530, d)
    c.setFont("Helvetica", 8)

    def g(rows, y):
        yy = y
        for label, cells in rows:
            height = max([len(v) for v in cells.values()] + [len(label.split("|"))])
            for k, part in enumerate(label.split("|")):
                c.drawString(40, yy - k * 11, part)
            for d, lines in cells.items():
                for k, t in enumerate(lines):
                    c.drawString(x0 + d * 90, yy - k * 11, t)
            yy -= height * 11 + 10
        return yy

    y = g([
        ("Public swim|Shallow area", {0: ["7 - 9 a.m.", "noon - 6:30 p.m."], 1: ["6 a.m. - 9 p.m.", "Limited space", "9:30 - 10:30 a.m."],
                                       6: ["7 a.m. - 2:30 p.m."]}),
        ("Lap swim", {1: ["Limited space**", "6 - 11 a.m.", "11 a.m. - 1:15 p.m."], 2: ["6- 8 a.m.", "8 - 8:3 0 p.m."]}),
        ("Aqualite classes", {0: ["_"], 1: ["Aqualite-Combo", "8:05 - 8:50 a.m."]}),
        ("Reduced admission|fees", {3: ["Free swim", "1:45 - 4:45 p.m."], 6: ["Free youth swim", "(9-19 years)", "6 - 8 p.m."]}),
        ("In-person registration", {1: ["6:30 a.m. - 8 p.m."]}),
    ], 512)
    c.setFont("Helvetica-Bold", 8)
    _bold(c, 40, y - 10, "Hours are subject to change. Call 311 or visit winnipeg.ca/pools")
    c.save()
    return path


def sess(r):
    # Re-key to (day, start, end, activity) with Monday = 0
    return {(s["day"], s["start"], s["end"], s["activity"]): s for s in r["sessions"]}


def test_city_fitness_layout(city_fitness):
    r = parse_pdf(str(city_fitness))
    assert r["strategy"] == "words"
    got = sess(r)
    assert (0, "08:05", "08:50", "Aqualite - Combo") in got          # Monday
    assert (0, "08:30", "09:30", "Weights") in got
    assert got[(0, "17:00", "18:00", "Beginner Yoga")]["note"] == "Starts September 21"
    assert (1, "17:15", "18:00", "Blastin Bootcamp") in got          # Tuesday
    assert (2, "18:05", "19:05", "Zumba") in got                      # Wednesday
    assert (5, "11:45", "12:45", "Chair Yoga") in got                 # Saturday
    assert not any("Reserve" in a or "Hours" in a or "_" in a for (_, _, _, a) in got)
    assert len(got) == 9
    assert [c["date"] for c in r["closures"]] == ["2026-10-12", "2026-11-11"]
    assert r["date_range"] == ("2026-09-08", "2026-12-19")


def test_city_pool_layout(city_pool):
    r = parse_pdf(str(city_pool))
    assert r["strategy"] == "words"
    got = sess(r)
    assert (6, "07:00", "09:00", "Public swim Shallow area") in got   # Sunday
    assert (6, "12:00", "18:30", "Public swim Shallow area") in got
    assert got[(0, "09:30", "10:30", "Public swim Shallow area")]["note"] == "Limited space"
    assert got[(0, "06:00", "11:00", "Lap swim")]["note"] == "Limited space"
    assert got[(0, "11:00", "13:15", "Lap swim")]["note"] is None
    assert (1, "06:00", "08:00", "Lap swim") in got
    assert (1, "20:00", "20:30", "Lap swim") in got                   # "8 - 8:3 0 p.m."
    s = got[(0, "08:05", "08:50", "Aqualite-Combo")]
    assert s["area"] == "Aqualite classes" and s["category"] == "swim"
    assert (2, "13:45", "16:45", "Free swim") in got
    assert got[(5, "18:00", "20:00", "Free youth swim")]["note"] == "9-19 years"
    assert not any("registration" in a.lower() for (_, _, _, a) in got)
    assert "BB" not in r["text"]                                      # bold de-doubled
    assert r["closures"] == [{"date": "2026-10-12", "note": "Thanksgiving Day - Monday, October 12 (open 2-6 p.m.)"}]


def test_amenity_rows_become_hours():
    from scraper.parse import Result
    r = Result("t")
    r.add(0, 6 * 60, 20 * 60 + 30, "Fitness centre*", None)
    r.add(0, 8 * 60 + 30, 10 * 60 + 30, "Fitness centre", None, "Limited space")
    r.add(0, 6 * 60, 21 * 60, "Public swim", None)
    assert [s["category"] for s in r.sessions] == ["hours", "fitness", "swim"]

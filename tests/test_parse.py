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

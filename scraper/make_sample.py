"""Write fictional sample data so the site can be previewed before the first scrape.

    python -m scraper.make_sample

The output is flagged ``"sample": true`` and the site shows a banner for it.
The real build overwrites it.
"""

import json
import random
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from .parse import categorize

OUT = Path(__file__).resolve().parent.parent / "site" / "data" / "schedules.json"

FACILITIES = {
    "Example North Leisure Centre": {
        "hours": ("06:00", "21:30", "05:30", "09:00", "17:00"),
        "acts": ["Lane Swim", "Aquafit", "Leisure Swim", "Spin", "Yoga", "Pickleball", "Weight Room Orientation"],
    },
    "Example Riverside Pool": {"hours": None, "acts": ["Lane Swim", "Family Swim", "Aquafit Deep", "Lane Swim", "Adult Swim"]},
    "Example Prairie Recreation Complex": {
        "hours": ("06:30", "22:00", "06:30", "08:00", "18:00"),
        "acts": ["Public Skate", "Shinny Hockey", "Lane Swim", "Zumba", "Strength & Conditioning", "Walking Track"],
    },
    "Example Elm Park Fitness Centre": {"hours": None, "acts": ["Bootcamp", "Pilates", "Spin & Core", "Drop-in Basketball", "Volleyball", "Tai Chi"]},
    "Example West End Pool": {"hours": None, "acts": ["Lane Swim", "Leisure Swim", "Aquafit", "Waterslide Swim"]},
}


def hm(m):
    return f"{m // 60:02d}:{m % 60:02d}"


def main():
    rng = random.Random(7)
    today = date.today()
    start = (today - timedelta(days=90)).isoformat()
    end = (today + timedelta(days=90)).isoformat()
    facilities = []
    for name, spec in FACILITIES.items():
        sessions = []
        if spec["hours"]:
            open_wd, close_wd, open_we, _, close_we = spec["hours"]
            for d in range(7):
                o, c = (open_wd, close_wd) if d < 5 else (open_we, close_we)
                sessions.append({"day": d, "start": o, "end": c, "activity": "Facility hours", "area": None, "category": "hours"})
        for d in range(7):
            t = 6 * 60 + rng.choice([0, 30, 60])
            last = (17 if d >= 5 else 21) * 60
            while t < last:
                act = rng.choice(spec["acts"])
                dur = rng.choice([45, 60, 60, 90, 120])
                if t + dur > last:
                    break
                sessions.append({"day": d, "start": hm(t), "end": hm(t + dur), "activity": act,
                                 "area": None, "category": categorize(act)})
                # Sometimes overlap (two areas at once), sometimes leave a gap.
                t += rng.choice([30, dur, dur, dur + 30, dur + 120])
        xmas = date(today.year, 12, 25).isoformat()
        facilities.append({
            "id": name.lower().replace(" ", "-"),
            "name": name,
            "url": None,
            "address": None,
            "schedules": [{
                "title": "Sample schedule (fictional)",
                "season": None,
                "pdf_url": None,
                "valid_from": start,
                "valid_to": end,
                "closures": [{"date": xmas, "note": "Closed December 25 (sample)"}],
                "sessions": sessions,
                "parse": {"strategy": "sample", "counts": {}, "status": "ok"},
            }],
        })
    data = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "source": "https://www.winnipeg.ca/recreation-leisure/fitness-leisure-centres",
        "sample": True,
        "facilities": facilities,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(data, indent=1) + "\n")
    print(f"wrote {OUT}")


if __name__ == "__main__":
    main()

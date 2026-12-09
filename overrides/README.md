# Manual overrides

If the parser can't read a facility's PDF (check "Data status" on the site, or
`site/data/report.json`), enter its times by hand here. Every `*.json` file in
this folder is merged into the build.

```json
{
  "facility": "Pan Am Pool",
  "replace": true,
  "title": "Fall 2026 (entered by hand)",
  "pdf_url": "https://www.winnipeg.ca/media/4494",
  "valid_from": "2026-09-08",
  "valid_to": "2026-12-22",
  "closures": [{"date": "2026-12-25", "note": "Closed Christmas Day"}],
  "sessions": [
    {"day": "Monday", "start": "06:00", "end": "08:00", "activity": "Lane swim"},
    {"day": "Monday", "start": "09:15", "end": "10:15", "activity": "Aquafit", "area": "Leisure pool"}
  ]
}
```

- `facility` must match the facility name the scraper uses (shown on the site)
  to replace or add to it; a new name creates a new facility.
- `replace: true` drops the parsed schedules for that facility; `false` adds to them.
- `category` is optional (`swim`, `fitness`, `gym`, `skate`, `track`, `other`,
  or `hours` for the building's opening hours). It is guessed from the activity name.

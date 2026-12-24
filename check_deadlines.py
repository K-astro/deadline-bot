#!/usr/bin/env python3
"""Read proposal deadlines from observatory pages and write an iCalendar feed."""
import argparse
import hashlib
import html
import json
import re
import sys
import time as clock
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from string import Template
from zoneinfo import ZoneInfo

import requests
import yaml
from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parent
UTC = timezone.utc
MONTHS = "jan feb mar apr may jun jul aug sep oct nov dec".split()
MON = (r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|June?|July?|"
       r"Aug(?:ust)?|Sept?(?:ember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)")
DATE = (rf"(?:{MON}\.?,?\s+\d{{1,2}}(?:st|nd|rd|th)?(?:\s*\(\w+\))?,?\s+20\d\d"
        rf"|\d{{1,2}}(?:st|nd|rd|th)?\s+{MON}\.?,?\s+20\d\d|20\d\d-\d\d-\d\d)")
TIME = re.compile(r"\b(\d{1,2})(?::(\d\d))?\s*([ap])\.?m\b|\b([01]?\d|2[0-3]):(\d\d)\b|\b(noon)\b", re.I)
ZONES = [
    (r"\b(?:UTC?|GMT)\b", "UTC"),
    (r"\b(?:EST|EDT|ET)\b|Eastern (?:Standard |Daylight )?Time", "America/New_York"),
    (r"\bCES?T\b|Central European", "Europe/Berlin"),
    (r"\bMST\b|Mountain Standard", "America/Phoenix"),
]
MAX_AHEAD = timedelta(days=550)   # anything further away is probably a misread
ESTIMATE_NOTE = "ESTIMATE from earlier cycles. Not an official date."
SAME_CYCLE = timedelta(days=75)   # an estimate this close to a real date is redundant


def page_text(source):
    soup = BeautifulSoup(source, "html.parser")
    for tag in soup(["script", "style"]):
        tag.decompose()
    return re.sub(r"\s+", " ", soup.get_text(" "))   # get_text skips HTML comments


def fetch(url):
    headers = {"User-Agent": "Mozilla/5.0 (compatible; deadline-bot/1.0)"}
    for attempt in range(3):
        try:
            r = requests.get(url, headers=headers, timeout=40)
            r.raise_for_status()
            if not r.encoding or r.encoding.lower() == "iso-8859-1":
                r.encoding = r.apparent_encoding
            return page_text(r.text)
        except requests.RequestException:
            if attempt == 2:
                raise
            clock.sleep(5 * (attempt + 1))


def parse_date(s):
    if re.fullmatch(r"\d{4}-\d\d-\d\d", s):
        return date.fromisoformat(s)
    month = MONTHS.index(re.search(MON, s, re.I).group()[:3].lower()) + 1
    year = int(re.search(r"20\d\d", s).group())
    day = int(re.search(r"\b(\d{1,2})(?:st|nd|rd|th)?\b", s).group(1))
    return date(year, month, day)


def parse_time(tail, default_zone):
    """Return (time, zone name) from the text after a date, or (None, zone)."""
    tail = re.split(DATE, tail, maxsplit=1, flags=re.I)[0]
    m = TIME.search(tail)
    if not m:
        return None, default_zone
    if m.group(6):
        t = time(12)
    elif m.group(3):
        t = time(int(m.group(1)) % 12 + (12 if m.group(3).lower() == "p" else 0), int(m.group(2) or 0))
    else:
        t = time(int(m.group(4)), int(m.group(5)))
    after = tail[m.start():m.end() + 40]
    zone = next((z for pat, z in ZONES if re.search(pat, after)), default_zone)
    return t, zone


def as_record(d, t, zone):
    """All-day dates are stored as YYYY-MM-DD, timed ones as an ISO time in UTC."""
    if t is None:
        return d.isoformat()
    return datetime.combine(d, t, ZoneInfo(zone)).astimezone(UTC).isoformat()


def day_of(rec):
    return date.fromisoformat(rec[:10])


def is_future(rec, now):
    if len(rec) == 10:
        return day_of(rec) >= now.date()
    return datetime.fromisoformat(rec) > now


def find_deadlines(text, fac, now):
    pattern = re.compile(fac["deadline"].replace("{DATE}", f"(?P<date>{DATE})"), re.I)
    found = {}
    for m in pattern.finditer(text):
        try:
            d = parse_date(m.group("date"))
        except ValueError:
            continue
        if d - now.date() > MAX_AHEAD:
            continue
        tail = text[m.end("date"):m.end("date") + 90]
        t, zone = parse_time(tail, fac.get("timezone", "UTC"))
        # The same day may be listed twice; prefer the mention that has a time.
        if d not in found or (len(found[d]) == 10 and t):
            found[d] = as_record(d, t, zone)
    return sorted(found.values())


def find_release(text, fac, now):
    if "release" not in fac:
        return None
    pat = fac["release"].replace("{MONTH}", rf"(?P<month>{MON}\s+20\d\d)")
    m = re.search(pat, text, re.I)
    if not m:
        return None
    mon, year = m.group("month").split()
    first = date(int(year), MONTHS.index(mon[:3].lower()) + 1, 1)
    # Still useful while that month is running.
    return first.isoformat() if first + timedelta(days=31) > now.date() else None


def update(fac, text, old, now):
    """Merge what the page says with what was known. Returns (state, problems)."""
    problems = []
    known = old.get("deadlines", [])
    found = find_deadlines(text, fac, now)
    closed = "closed" in fac and re.search(fac["closed"], text, re.I)
    if not found and not closed:
        problems.append("page loaded, but no deadline was recognised (wording changed?)")
        return dict(old), problems

    new_future = [r for r in found if is_future(r, now)]
    old_future = [r for r in known if is_future(r, now)]
    past = [r for r in known + found if not is_future(r, now)]
    if new_future:
        future = new_future          # the page is authoritative, so moved dates are replaced
    else:
        future = old_future
        if old_future:
            problems.append(f"known deadline {', '.join(old_future)} is no longer on the page; kept, please check")
    return {
        "deadlines": sorted(set(past))[-6:] + sorted(set(future)),
        "release": find_release(text, fac, now),
        "last_ok": now.date().isoformat(),
    }, problems


def estimates(fac, known, now):
    out = []
    days = [day_of(r) for r in known]
    for mmdd in fac.get("estimate", []):
        month, day = map(int, mmdd.split("-"))
        for year in (now.year, now.year + 1, now.year + 2):
            d = date(year, month, day)
            if d >= now.date() and all(abs(d - k) > SAME_CYCLE for k in days):
                out.append(d)
                break
    return [d for d in sorted(out) if d - now.date() <= timedelta(days=400)]


def build_events(cfg, state, now):
    tz = ZoneInfo(cfg["settings"].get("display_timezone", "UTC"))
    events = []

    def confirmed(ident, name, rec, url, note):
        timed = len(rec) > 10
        local = datetime.fromisoformat(rec).astimezone(tz) if timed else None
        d = local.date() if timed else day_of(rec)
        when = f"{local:%a %d %b %Y %H:%M %Z}" if timed else f"{d:%a %d %b %Y} (no time given)"
        events.append(dict(id=f"{ident}-{rec[:10]}", kind="confirmed", title=f"DEADLINE: {name}",
                           start=rec, day=d, when=when, url=url, note=note))
        for n in cfg["settings"].get("reminder_days") or []:
            r = d - timedelta(days=n)
            events.append(dict(id=f"{ident}-{rec[:10]}-r{n}", kind="reminder",
                               title=f"{n} days left: {name}", start=r.isoformat(), day=r,
                               when=when, url=url, note=note))

    def tentative(ident, name, d, url, note, title, why):
        events.append(dict(id=ident, kind="tentative", title=f"[TENTATIVE] {title.format(name)}",
                           start=d.isoformat(), day=d, when=f"~{d:%b %Y}", url=url,
                           note=" ".join(filter(None, [why, note]))))

    for fac in cfg["facilities"]:
        st = state.get(fac["id"], {})
        note = fac.get("note", "")
        for rec in st.get("deadlines", []):
            confirmed(fac["id"], fac["name"], rec, fac["url"], note)
        if st.get("release"):
            d = date.fromisoformat(st["release"])
            tentative(f"{fac['id']}-release-{d}", fac["name"], d, fac["url"], note,
                      "{} - call expected this month", "Month announced on the page; exact day unknown.")
        for d in estimates(fac, st.get("deadlines", []), now):
            tentative(f"{fac['id']}-estimate-{d}", fac["name"], d, fac["url"], note,
                      "{} deadline", ESTIMATE_NOTE)
    for item in cfg.get("manual") or []:
        t = time.fromisoformat(item["time"]) if item.get("time") else None
        d = item["date"] if isinstance(item["date"], date) else date.fromisoformat(item["date"])
        rec = as_record(d, t, item.get("timezone", "UTC"))
        slug = re.sub(r"\W+", "-", item["name"].lower())
        confirmed(f"manual-{slug}", item["name"], rec, item.get("url", ""), "Entered by hand.")
    return sorted(events, key=lambda e: (e["day"], e["title"]))


def ics_escape(s):
    return s.replace("\\", "\\\\").replace(";", r"\;").replace(",", r"\,").replace("\n", r"\n")


def fold(line):
    """RFC 5545: lines are at most 75 bytes; continuations start with a space."""
    out, cur = [], ""
    for ch in line:
        if len((cur + ch).encode()) > 74:
            out.append(cur)
            cur = " "
        cur += ch
    return "\r\n".join(out + [cur])


def make_ics(events, now):
    stamp = f"{now:%Y%m%dT%H%M%SZ}"
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//deadline-bot//EN", "CALSCALE:GREGORIAN",
             "X-WR-CALNAME:Telescope proposal deadlines", "REFRESH-INTERVAL;VALUE=DURATION:P1D"]
    for e in events:
        uid = hashlib.sha1(e["id"].encode()).hexdigest()[:20]
        desc = "\n".join(filter(None, [f"Deadline: {e['when']}" if e["kind"] != "tentative" else "",
                                       e["note"], f"Source: {e['url']}" if e["url"] else ""]))
        lines += ["BEGIN:VEVENT", f"UID:{uid}@deadline-bot", f"DTSTAMP:{stamp}"]
        if len(e["start"]) > 10:     # block of 30 minutes that ENDS at the deadline
            end = datetime.fromisoformat(e["start"])
            lines += [f"DTSTART:{end - timedelta(minutes=30):%Y%m%dT%H%M%SZ}", f"DTEND:{end:%Y%m%dT%H%M%SZ}"]
        else:
            d = date.fromisoformat(e["start"])
            lines += [f"DTSTART;VALUE=DATE:{d:%Y%m%d}", f"DTEND;VALUE=DATE:{d + timedelta(days=1):%Y%m%d}"]
        lines += [f"SUMMARY:{ics_escape(e['title'])}", f"DESCRIPTION:{ics_escape(desc)}",
                  f"STATUS:{'TENTATIVE' if e['kind'] == 'tentative' else 'CONFIRMED'}", "TRANSP:TRANSPARENT"]
        if e["url"]:
            lines.append(f"URL:{e['url']}")
        lines.append("END:VEVENT")
    lines.append("END:VCALENDAR")
    return "\r\n".join(map(fold, lines)) + "\r\n"


def upcoming(events, now):
    """Events for the lists: no reminders, nothing that has passed."""
    out = []
    for e in events:
        if e["kind"] == "reminder" or e["day"] < now.date().replace(day=1):
            continue
        if e["kind"] == "confirmed" and not is_future(e["start"], now):
            continue
        title = e["title"].removeprefix("DEADLINE: ").removeprefix("[TENTATIVE] ")
        out.append(dict(e, title=title))
    return out


def make_page(events, now, tz_name):
    """Fill page_template.html with the upcoming deadlines."""
    def rows(kind):
        items = []
        for e in upcoming(events, now):
            if e["kind"] != kind:
                continue
            name = html.escape(e["title"].replace(" - call expected this month", ": call expected"))
            text = e["note"].removeprefix(ESTIMATE_NOTE).strip()   # the section heading says this
            if e["url"].startswith(("https://", "http://")):
                name = f'<a href="{html.escape(e["url"])}">{name}</a>'
            due = ""
            if kind == "confirmed":
                end = e["start"] if len(e["start"]) > 10 else f"{e['day'] + timedelta(days=1)}T00:00:00+00:00"
                due = f' data-due="{end}"'
            note = f'<span class="note">{html.escape(text)}</span>' if text else ""
            items.append(f'<li{due}><time datetime="{e["start"]}">{html.escape(e["when"])}</time>'
                         f'<span class="what"><span class="name">{name}</span>{note}</span>'
                         f'<span class="left"></span></li>')
        return "<ul>\n" + "\n".join(items) + "\n</ul>" if items else "<p>None at the moment.</p>"

    template = Template((ROOT / "page_template.html").read_text())
    return template.substitute(updated=f"{now.day} {now:%B %Y}", timezone=html.escape(tz_name.split("/")[-1].replace("_", " ")),
                               confirmed=rows("confirmed"), tentative=rows("tentative"))


def make_table(events, now):
    rows = [f"# Upcoming deadlines\n\nLast run: {now:%Y-%m-%d %H:%M} UTC\n",
            "| When | What | Status |", "|---|---|---|"]
    for e in upcoming(events, now):
        what = f"[{e['title']}]({e['url']})" if e["url"] else e["title"]
        rows.append(f"| {e['when']} | {what} | {e['kind']} |")
    return "\n".join(rows) + "\n"


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dry-run", action="store_true", help="print the table, write nothing")
    args = ap.parse_args()
    now = datetime.now(UTC).replace(microsecond=0)
    cfg = yaml.safe_load((ROOT / "facilities.yaml").read_text())
    state_file = ROOT / "state.json"
    state = json.loads(state_file.read_text()) if state_file.exists() else {}
    problems = []

    for fac in cfg["facilities"]:
        old = state.get(fac["id"], {})
        try:
            state[fac["id"]], found = update(fac, fetch(fac["url"]), old, now)
        except Exception as err:     # one broken site must not stop the others
            found = [f"could not be read: {type(err).__name__}: {err}"]
            state[fac["id"]] = old
        problems += [f"- **{fac['name']}**: {p} - {fac['url']}" for p in found]
        print(f"{'PROBLEM' if found else 'ok':8}{fac['id']}")

    events = build_events(cfg, state, now)
    table = make_table(events, now)
    print("\n" + table)
    if problems:
        print("Problems:\n" + "\n".join(problems), file=sys.stderr)
    if args.dry_run:
        return
    state_file.write_text(json.dumps(state, indent=2, sort_keys=True) + "\n")
    (ROOT / "docs" / "deadlines.ics").write_bytes(make_ics(events, now).encode())
    (ROOT / "DEADLINES.md").write_text(table)
    tz_name = cfg["settings"].get("display_timezone", "UTC")
    (ROOT / "docs" / "index.html").write_text(make_page(events, now, tz_name))
    # The workflow turns this file into a GitHub issue.
    (ROOT / "problems.md").write_text("\n".join(problems) + "\n" if problems else "")


if __name__ == "__main__":
    main()

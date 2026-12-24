"""Update data.json from public IPO pages. Runs in GitHub Actions; no packages needed.

Investorgain: subscription, listing price, dates, lot and size.
Alphave: GMP, price band and listing price.

A value is only replaced by a newer one from a source. Nothing is estimated: if a page
cannot be read, the stored values stay and the run is marked as failed.
"""
import html
import json
import re
import sys
import time
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

IST = timezone(timedelta(hours=5, minutes=30))
DATA = Path(__file__).with_name("data.json")
PAGES = {
    "subs": "https://www.investorgain.com/report/ipo-subscription-live/333/all/",
    "live": "https://www.investorgain.com/report/live-ipo-gmp/331/all/",
    "alphave": "https://www.alphave.in/ipo",
}
UA = "FirstLotIPOTracker/1.0 (+https://github.com/Darshitgadhiya26/firstlot-ipo-tracker)"
ALIASES = {"oyo": "oravelstays"}  # source name -> name used in data.json
SUBS = {"Total": "total", "QIB": "qib", "SHNI": "snii", "BHNI": "bnii", "NII": "nii", "RII": "retail"}


# ---------- small helpers ----------

def fetch(url):
    for attempt in (1, 2):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "text/html"})
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.read().decode("utf-8", "replace")
        except OSError:
            if attempt == 2:
                raise
            time.sleep(10)


def key(slug):
    """Same key for 'eco-fuel-systems-india' and 'ecofuel-systems-india-ipo'."""
    k = re.sub(r"-(ipo|invit|reit)$", "", slug)
    k = re.sub(r"[^a-z0-9]", "", k)
    return ALIASES.get(k, k)


def text(fragment):
    fragment = re.sub(r"<!--.*?-->", "", fragment, flags=re.S)
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", fragment))).strip()


def number(s):
    """First number in the text, or None. 178.0 becomes 178."""
    m = re.search(r"\d[\d,]*(?:\.\d+)?", s or "")
    if not m:
        return None
    v = float(m[0].replace(",", ""))
    return int(v) if v == int(v) else v


def day(s, now):
    """'28-Dec', '24th Dec' or '04 Jan' -> date, in the year closest to today."""
    m = re.search(r"(\d{1,2})(?:st|nd|rd|th)?[ -]([A-Z][a-z]{2})", s or "")
    if not m:
        return None
    options = []
    for y in (now.year - 1, now.year, now.year + 1):
        try:
            options.append(datetime.strptime(f"{m[1]} {m[2]} {y}", "%d %b %Y").date())
        except ValueError:
            pass
    return min(options, key=lambda d: abs((d - now.date()).days)) if options else None


def moment(s, now, default_day=None):
    """'24th Dec 16:40', '22 Dec 07:06 PM' or '04:45 PM' -> time in India."""
    m = re.search(r"(\d{1,2}):(\d{2})\s*([AaPp][Mm])?", s or "")
    d = day(s, now) or default_day
    if not m or not d:
        return None
    h = int(m[1])
    if m[3]:
        h = h % 12 + (12 if m[3].lower() == "pm" else 0)
    return datetime(d.year, d.month, d.day, h, int(m[2]), tzinfo=IST)


def iso(d):
    return d.isoformat() if d else None


def parsed(s):
    return datetime.fromisoformat(s) if s else None


# ---------- page readers ----------

def table(page, link):
    """Rows of an Investorgain report: {key: {column: text, 'slug', 'title'}}."""
    out = {}
    for row in re.findall(r"<tr>(<td.*?)</tr>", page, re.S):
        a = re.search(rf'href="/{link}/([a-z0-9-]+)/\d+/" title="([^"]*)"', row)
        if a:
            cells = re.findall(r'data-label="([^"]+)"[^>]*>(.*?)</td>', row, re.S)
            out[key(a[1])] = {**{c: text(v) for c, v in cells},
                              "slug": a[1], "title": html.unescape(a[2])}
    return out


def read_subs(page, now):
    out = {}
    for k, r in table(page, "subscription").items():
        total, _, when = r.get("Total", "").partition(" ")
        values = {name: number(total if col == "Total" else r.get(col)) for col, name in SUBS.items()}
        values = {n: v for n, v in values.items() if v is not None}
        at = moment(when, now)
        if "total" in values and at and at <= now:
            out[k] = {"subs": values, "at": at}
    return out


def read_live(page, now):
    out = {}
    for k, r in table(page, "gmp").items():
        sme = re.search(r"\b(NSE|BSE) SME\b", r.get("Name", ""))
        out[k] = {
            "slug": r["slug"], "name": r["title"],
            "board": "SME" if sme else "Mainboard", "exchange": sme[0] if sme else None,
            "max": number(r.get("Price (₹)")), "lot": number(r.get("Lot")), "sizeCr": number(r.get("IPO Size")),
            "open": day(r.get("Open"), now), "close": day(r.get("Close"), now),
            "allotment": day(r.get("BoA Dt"), now), "listing": day(r.get("Listing"), now),
        }
    return {k: r for k, r in out.items() if r["open"] and r["close"]}


def read_listed(page):
    """Investorgain marks a listed IPO as 'L@114.00 (-5%)' in the page data."""
    found = re.findall(r"/(?:subscription|gmp)/([a-z0-9-]+)/\d+/(?:(?!/(?:subscription|gmp)/).){0,900}?L@([\d.]+) \(", page)
    return {key(s): number(p) for s, p in found}


def read_alphave(page, now):
    m = re.search(r"Last updated (\d{1,2} [A-Z][a-z]{2} \d{4}), (\d{1,2}:\d{2} [ap]m) IST", page)
    if not m:
        return {}, {}, None
    page_at = datetime.strptime(f"{m[1]} {m[2]}", "%d %b %Y %I:%M %p").replace(tzinfo=IST)
    rows = {}
    for row in re.findall(r'<tr>(<td><div class="ia-co">.*?)</tr>', page, re.S):
        a = re.search(r'title="IPO details for ([^"]+)" href="/ipo/([a-z0-9-]+)"', row)
        g = re.search(r'class="ia-gmp" title="[^"]*as of ([^"]+)"><span class="ia-gmp-v">([^<]*)<', row)
        t = text(row)
        dates = re.search(r"(\d{1,2} [A-Z][a-z]{2}) – (\d{1,2} [A-Z][a-z]{2})", t)
        lists = re.search(r"Lists (\d{1,2} [A-Z][a-z]{2})", t)
        band = re.search(r"₹([\d,.]+)–([\d,.]+)", t)
        if not a:
            continue
        r = {"name": re.sub(r"\s+(Limited|Ltd\.?)$", "", html.unescape(a[1])),
             "min": number(band[1]) if band else None, "max": number(band[2]) if band else None,
             "open": day(dates[1], now) if dates else None, "close": day(dates[2], now) if dates else None,
             "listing": day(lists[1], now) if lists else None, "gmp": None, "gmpAt": None}
        if g:
            value, at = number(g[2]), moment(g[1], now, page_at.date())
            if value is not None and at and at <= now:
                r["gmp"], r["gmpAt"] = -value if re.search(r"[-−–]", g[2]) else value, at
        rows.setdefault(key(a[2]), r)
    listed = {}
    for slug, price, when in re.findall(
            r'href="/ipo/([a-z0-9-]+)(?:/listing)?">[^<]*listing price<span[^>]*>(?: · )?(?:<!-- -->)?₹([\d,.]+) on ([^<]+)<', page):
        listed[key(slug)] = (number(price), day(when, now))
    return rows, listed, page_at


# ---------- update rules ----------

def update(ipo, k, now, subs, live, alphave, listed_a, listed_i, used):
    """Change one IPO in place. Times of the values used are added to `used`."""
    today = now.date()
    if ipo.get("listingPrice") is not None:
        return  # listed and complete
    a, i = alphave.get(k), live.get(k)

    # Dates: fill gaps, or change them when both sources agree on a new date.
    if i:
        moved = False
        for f in ("open", "close", "listing"):
            if i[f] and iso(i[f]) != ipo.get(f) and (not ipo.get(f) or (a and a[f] == i[f])):
                ipo[f], moved = iso(i[f]), True
        if i["allotment"] and iso(i["allotment"]) != ipo.get("allotment") and (moved or not ipo.get("allotment")):
            ipo["allotment"], moved = iso(i["allotment"]), True
        if moved:
            used.append(now)

    # Subscription: newer only, and never lower while bidding is on.
    s, old = subs.get(k), ipo.get("subs") or {}
    if s and (not ipo.get("subsAt") or s["at"] > parsed(ipo["subsAt"])):
        bidding = not ipo.get("close") or iso(today) <= ipo["close"]
        floor = old.get("total", 0) * (1 if bidding else 0.9)
        if s["subs"]["total"] >= floor:
            ipo["subs"], ipo["subsAt"] = {**old, **s["subs"]}, iso(s["at"])
            used.append(s["at"])

    # Listing price: only a real one, on or after the listing day.
    if ipo.get("listing") and ipo["listing"] <= iso(today) and ipo.get("max"):
        price = listed_a[k][0] if k in listed_a else listed_i.get(k)
        if price:
            ipo["listingPrice"] = price
            gain = round((price - ipo["max"]) / ipo["max"] * 100, 1)
            ipo["listingGain"] = int(gain) if gain == int(gain) else gain
            used.append(now)
            return

    # GMP: newer only, and never above the issue price.
    top = ipo.get("max")
    if a and a["gmpAt"] and top and abs(a["gmp"]) <= top:
        if not ipo.get("gmpAt") or a["gmpAt"] > parsed(ipo["gmpAt"]):
            new_day = not ipo.get("gmpAt") or a["gmpAt"].date() != parsed(ipo["gmpAt"]).date()
            if new_day or a["gmp"] != ipo.get("gmp"):
                ipo.pop("gmpLow", None)  # range between trackers on an earlier reading
                ipo.pop("gmpHigh", None)
            pct = round(a["gmp"] / top * 100, 1)
            ipo["gmp"], ipo["gmpPct"] = a["gmp"], int(pct) if pct == int(pct) else pct
            ipo["gmpAt"] = iso(a["gmpAt"])
            if a["gmp"] or ipo.get("history"):
                d = iso(a["gmpAt"].date())
                past = [h for h in ipo.get("history", []) if h["d"] != d]
                ipo["history"] = sorted(past + [{"d": d, "v": a["gmp"]}], key=lambda h: h["d"])[-30:]
            used.append(a["gmpAt"])


def new_ipo(r, a):
    slug = r["slug"] if r["slug"].endswith("-ipo") else r["slug"] + "-ipo"
    ipo = {"slug": slug, "name": a["name"] if a else r["name"], "board": r["board"], "sector": None,
           "open": iso(r["open"]), "close": iso(r["close"]), "allotment": iso(r["allotment"]),
           "listing": iso(r["listing"]), "min": a["min"] if a else None, "max": r["max"],
           "lot": r["lot"], "sizeCr": r["sizeCr"], "gmp": None, "gmpPct": None, "gmpAt": None, "subs": {}}
    if r["exchange"]:
        ipo["exchange"] = r["exchange"]
    return ipo


def run(get=fetch, now=None):
    now = now or datetime.now(IST).replace(microsecond=0)
    problems, page = [], {}
    for name, url in PAGES.items():
        try:
            page[name] = get(url)
        except OSError as e:
            problems.append(f"{url} could not be read: {e}")
            page[name] = ""
    subs, live = read_subs(page["subs"], now), read_live(page["live"], now)
    alphave, listed_a, _ = read_alphave(page["alphave"], now)
    listed_i = {**read_listed(page["live"]), **read_listed(page["subs"])}
    for name, ok in (("subs", subs), ("live", live), ("alphave", any(r["gmpAt"] for r in alphave.values()))):
        if page[name] and not ok:
            problems.append(f"{PAGES[name]} was read, but its layout has changed: no usable rows")

    data = json.loads(DATA.read_text(encoding="utf-8"))
    before = json.dumps(data["ipos"], sort_keys=True)
    used, known = [], {key(i["slug"]) for i in data["ipos"]}
    for k, r in live.items():
        upcoming_or_open = r["listing"] and r["listing"] >= now.date() and k not in listed_i
        if k not in known and upcoming_or_open and r["max"]:
            data["ipos"].append(new_ipo(r, alphave.get(k)))
            used.append(now)
            print("New IPO:", r["name"])
    for ipo in data["ipos"]:
        old = json.dumps(ipo, sort_keys=True)
        update(ipo, key(ipo["slug"]), now, subs, live, alphave, listed_a, listed_i, used)
        if json.dumps(ipo, sort_keys=True) != old:
            print("Updated:", ipo["name"], "|", ipo["subs"].get("total"), "x | GMP", ipo["gmp"],
                  "| listed at", ipo.get("listingPrice"))

    if json.dumps(data["ipos"], sort_keys=True) != before:
        data["at"] = iso(max([parsed(data["at"]), *used]))
        DATA.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        print("data.json updated to", data["at"])
    else:
        print("Nothing newer than", data["at"])
    for p in problems:
        print(f"::error::{p}")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(run())

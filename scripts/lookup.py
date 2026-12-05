#!/usr/bin/env python3
"""Look up Chicago filming permits (issued and still pending) by date, street, block or distance."""
import argparse
import collections
import difflib
import http.client
import json
import math
import re
import sys
import time
from datetime import date, datetime, timedelta
from urllib.error import HTTPError
from urllib.parse import quote, urlencode
from urllib.request import urlopen
from zoneinfo import ZoneInfo

API = "https://data.cityofchicago.org/resource/c2az-nhru.json"
DATASET_PAGE = "https://data.cityofchicago.org/d/c2az-nhru"
EXPLORE = DATASET_PAGE + "/explore/query/"
# Contact names and addresses in this dataset are deliberately never requested.
FIELDS = ("applicationnumber,applicationname,applicationstartdate,applicationenddate,"
          "applicationissueddate,applicationstatus,currentmilestone,streetnumberfrom,"
          "streetnumberto,direction,streetname,suffix,streetclosure,detail,latitude,longitude")
PAGE = 1000
MAX_ROWS = 100000
MAX_WINDOW_DAYS = 731
RETRY_STATUS = {429, 500, 502, 503, 504}
CHICAGO = ZoneInfo("America/Chicago")
WRIGLEY = (41.9484, -87.6553)
CITY_BOUNDS = (41.60, 42.10, -88.00, -87.50)  # lat min, lat max, lon min, lon max (with margin)
EXCLUDED = re.compile(r"cancel|denied|revok|withdraw|reject|void|rescind")
DETAIL_CHARS = 300
MAX_LOCATIONS = 10
UNLOCATED_LISTED = 10
UNLISTED = "Street location unlisted"
CLOSURE_VALUES = {"full": "Full", "curblane": "Curblane", "sidewalk": "Sidewalk", "none": "None",
                  "intermitte": "Intermittent", "intermittent": "Intermittent"}
INTERSECTION = re.compile(r"&|/|@|\band\b|\bat\b", re.I)
WHEN_CHOICES = ("today", "tomorrow", "this-weekend", "this-week", "next-week", "next-7-days")

DIRECTIONS = {"n": "N", "north": "N", "s": "S", "south": "S",
              "e": "E", "east": "E", "w": "W", "west": "W"}
SUFFIXES = {"st": "ST", "street": "ST", "ave": "AVE", "av": "AVE", "avenue": "AVE",
            "blvd": "BLVD", "boulevard": "BLVD", "dr": "DR", "drive": "DR", "pl": "PL",
            "place": "PL", "rd": "RD", "road": "RD", "ct": "CT", "court": "CT",
            "pkwy": "PKWY", "parkway": "PKWY", "ter": "TER", "terrace": "TER",
            "plz": "PLZ", "plaza": "PLZ", "way": "WAY", "hwy": "HWY", "highway": "HWY",
            "ln": "LN", "lane": "LN", "cir": "CIR", "circle": "CIR", "sq": "SQ",
            "square": "SQ", "trl": "TRL", "trail": "TRL"}
LEVELS = {"lower": "LOWER", "lwr": "LOWER", "sub": "SUB", "upper": ""}
WORD_ALIASES = {"saint": "st", "doctor": "dr", "junior": "jr"}
MLK = "drmartinlutherkingjr"
LAKE_SHORE = frozenset({"lakeshore", "jeanbaptistepointedusablelakeshore"})
CONGRESS = frozenset({"congress", "idabwells"})
NAME_ALIASES = {
    "mlk": {MLK}, "mlkjr": {MLK}, "drmlk": {MLK}, "king": {"king", MLK},
    "martinlutherking": {MLK}, "martinlutherkingjr": {MLK}, "drmartinlutherking": {MLK},
    "lsd": LAKE_SHORE, "lakeshore": LAKE_SHORE, "dusablelakeshore": LAKE_SHORE,
    "jeanbaptistepointedusablelakeshore": LAKE_SHORE,
    "congress": CONGRESS, "idabwells": CONGRESS, "idawells": CONGRESS,
    "ohare": {"ohare", "ohareairport"},
}


# ---------------------------------------------------------------- network

def read_page(params, attempts=3):
    url = API + "?" + urlencode(params)
    for attempt in range(attempts):
        try:
            with urlopen(url, timeout=30) as response:
                rows = json.load(response)
            if not isinstance(rows, list):
                raise ValueError(f"unexpected response from the city API: {str(rows)[:200]}")
            return rows
        except HTTPError as error:
            if error.code not in RETRY_STATUS or attempt == attempts - 1:
                raise
        except (OSError, http.client.HTTPException, json.JSONDecodeError):
            # OSError covers URLError, timeouts and connection resets during the body read.
            if attempt == attempts - 1:
                raise
        time.sleep(2 ** attempt)


def fetch_rows(start, end):
    where = (f"applicationstartdate < '{end + timedelta(days=1)}T00:00:00' "
             f"AND applicationenddate >= '{start}T00:00:00'")
    for offset in range(0, MAX_ROWS, PAGE):
        rows = read_page({"$where": where, "$select": FIELDS, "$limit": PAGE, "$offset": offset,
                          "$order": "applicationstartdate,applicationnumber,:id"})
        yield from rows
        if len(rows) < PAGE:
            return
    raise ValueError("Window exceeds lookup capacity. Use a shorter date range.")


# ---------------------------------------------------------------- permit rows

def classify(row):
    """Return 'issued', 'pending' or None (cancelled, denied, or closed without being issued)."""
    state = f"{row.get('applicationstatus', '')} {row.get('currentmilestone', '')}".lower()
    if EXCLUDED.search(state):
        return None
    if row.get("applicationissueddate"):
        return "issued"
    if (row.get("applicationstatus") or "").lower() == "open":
        return "pending"
    return None


def project_name(row):
    name = (row.get("applicationname") or "").strip()
    if not name or name == row.get("applicationnumber") or re.fullmatch(r"[\W_]*(?:dot)?\d+[\W_]*", name, re.I):
        return None
    return name


def when(value, is_end=False):
    """Date, plus the time only when the filing gives a real time of day."""
    day, _, clock = (value or "").partition("T")
    clock = clock[:5]
    if not clock or clock == ("23:59" if is_end else "00:00"):
        return day
    return f"{day} {clock}"


def street_label(row):
    return " ".join(row[k] for k in ("direction", "streetname", "suffix") if row.get(k))


def house_numbers(row):
    numbers = []
    for key in ("streetnumberfrom", "streetnumberto"):
        try:
            numbers.append(int(float(row[key])))
        except (KeyError, TypeError, ValueError, OverflowError):
            pass
    return numbers


def location_text(row):
    numbers = list(dict.fromkeys(str(n) for n in house_numbers(row)))
    return " ".join(filter(None, ("–".join(numbers), street_label(row)))) or UNLISTED


def location_entry(row):
    entry = {"block": location_text(row)}
    closure = CLOSURE_VALUES.get((row.get("streetclosure") or "").strip().lower())
    if closure:
        entry["street_closure"] = closure
    detail = " ".join((row.get("detail") or "").split())
    if detail:
        entry["detail"] = detail if len(detail) <= DETAIL_CHARS else detail[:DETAIL_CHARS - 1] + "…"
    return entry


# ---------------------------------------------------------------- street matching

def words_of(text):
    return re.findall(r"[a-z0-9]+", re.sub(r"['’.]", "", (text or "").lower()))


def core_key(words):
    out = []
    for word in words:
        ordinal = re.fullmatch(r"(\d+)(?:st|nd|rd|th)", word)
        out.append(ordinal.group(1) if ordinal else WORD_ALIASES.get(word, word))
    return "".join(out)


def row_street(row):
    words = words_of(row.get("streetname"))
    level = ""
    if len(words) > 1 and words[-1] in ("lower", "sub"):
        level, words = words[-1].upper(), words[:-1]
    return {"direction": (row.get("direction") or "").upper() or None, "core": core_key(words),
            "suffix": (row.get("suffix") or "").upper() or None, "level": level}


class StreetQuery:
    """A parsed --street value: optional house-number block, then every reading of the name."""

    def __init__(self, text):
        self.text = text.strip()
        self.block = None
        if INTERSECTION.search(self.text):
            raise ValueError("Search one street at a time, or use --near with the intersection's coordinates.")
        rest = re.sub(r"[\u2010-\u2015\u2212]", "-", self.text.split(",")[0]).strip()
        rest = re.sub(r"^(?:the\s+)?(\d+)\s+(?:block|blk)\s+of\s+", r"\1 ", rest, flags=re.I)
        numbered = re.match(r"(\d+)(?:\s*(?:-|to)\s*(\d+))?\s+(\S.*)$", rest, re.I)
        if numbered and self._names_street(words_of(numbered.group(3))):
            first, second = numbered.group(1), numbered.group(2) or numbered.group(1)
            if len(second) < len(first):  # 3700-50 means 3700 to 3750
                second = first[:len(first) - len(second)] + second
            low, high = sorted((int(first), int(second)))
            self.block = (low // 100 * 100, high // 100 * 100 + 99)
            rest = numbered.group(3)
        self.street_text = rest
        words = words_of(rest)
        self.level = None
        for word in [w for w in words if w in LEVELS]:
            self.level = LEVELS[word]
            words.remove(word)
        if not self._names_street(words):
            raise ValueError("Enter a street name, not only a direction or a suffix such as N or St.")
        self.candidates = []
        readings = [(None, words)]
        if len(words) > 1 and words[0] in DIRECTIONS:
            readings.insert(0, (DIRECTIONS[words[0]], words[1:]))
        elif len(words) > 1 and words[-1] in DIRECTIONS:
            readings.insert(0, (DIRECTIONS[words[-1]], words[:-1]))
        for direction, remainder in readings:
            options = [(None, remainder)]
            if len(remainder) > 1 and remainder[-1] in SUFFIXES:
                options.insert(0, (SUFFIXES[remainder[-1]], remainder[:-1]))
            for suffix, core_words in options:
                key = core_key(core_words)
                if key:
                    self.candidates.append((direction, frozenset(NAME_ALIASES.get(key, {key})), suffix, key))

    @staticmethod
    def _names_street(words):
        """False for nothing, or a lone N/S/E/W, suffix or level. "North" alone is North Ave, and
        two such words can still be a street (Avenue N, Court Pl, Boulevard Way)."""
        return bool(words) and not (len(words) == 1 and (words[0] in ("n", "s", "e", "w")
                                                         or words[0] in SUFFIXES or words[0] in LEVELS))

    def matches(self, street):
        if self.level is not None and street["level"] != self.level:
            return False
        for direction, cores, suffix, typed in self.candidates:
            if street["core"] not in cores:
                continue
            if direction and street["direction"] and direction != street["direction"]:
                continue
            # A renamed street (Ida B Wells Dr / Congress Pkwy) may carry another suffix.
            if suffix and street["suffix"] and suffix != street["suffix"] and street["core"] == typed:
                continue
            return True
        return False

    def block_overlaps(self, row):
        """True/False for the hundred-block, or None when the row has no address range."""
        numbers = house_numbers(row)
        if not numbers:
            return None
        return min(numbers) <= self.block[1] and max(numbers) >= self.block[0]

    def describe(self):
        if not self.block:
            return self.text
        low, high = self.block[0], self.block[1] - 99
        return f"{low} block of {self.street_text}" if low == high else f"{low}–{high} blocks of {self.street_text}"


def street_check(query):
    """When a street search finds nothing, say whether the city data knows that street at all."""
    rows = read_page({"$select": "direction,streetname,suffix", "$group": "direction,streetname,suffix",
                      "$limit": 50000})
    streets = {street_label(r): row_street(r) for r in rows if r.get("streetname")}
    known = sorted(name for name, street in streets.items() if query.matches(street))
    if known:
        return {"street_seen_in_permit_data": True, "street_names": known[:10]}
    by_core = collections.defaultdict(list)
    for name, street in streets.items():
        by_core[street["core"]].append(name)
    close = []
    for _, cores, _, _ in query.candidates:
        for core in cores:
            close += difflib.get_close_matches(core, by_core, n=4, cutoff=0.75)
    suggestions = list(dict.fromkeys(name for core in close for name in sorted(by_core[core])))
    return {"street_seen_in_permit_data": False, "did_you_mean": suggestions[:8]}


# ---------------------------------------------------------------- distance

def distance_miles(lat, lon, center):
    a, b = math.radians(float(lat)), math.radians(center[0])
    dlon = math.radians(float(lon) - center[1])
    h = math.sin((a - b) / 2) ** 2 + math.cos(a) * math.cos(b) * math.sin(dlon / 2) ** 2
    return 3958.8 * 2 * math.asin(math.sqrt(h))


# ---------------------------------------------------------------- report

def permit_url(number):
    # A readable table on the city's portal with every location row of this application, limited
    # to the same public fields as the lookup. SoQL escapes a quote in a string by doubling it.
    soql = "SELECT {} WHERE applicationnumber = '{}'".format(
        FIELDS.replace(",", ", "), number.replace("'", "''"))
    return EXPLORE + quote(soql, safe="")


def new_permit(row, status):
    permit = {"permit": row["applicationnumber"], "project_as_filed": project_name(row)}
    if status == "pending":
        permit["stage"] = row.get("currentmilestone") or "Unknown"
    permit.update({"scheduled_start": when(row.get("applicationstartdate")),
                   "scheduled_end": when(row.get("applicationenddate"), is_end=True),
                   "locations": [], "_rows": 0})
    return permit


def daily_counts(start, end, permits):
    fmt = "%Y-%m-%d" if (end - start).days < 31 else "%Y-%m"
    counts = collections.OrderedDict()
    day = start
    while day <= end:
        counts.setdefault(day.strftime(fmt), set())
        day += timedelta(days=1)
    for permit in permits:
        try:
            first = max(start, date.fromisoformat(permit["scheduled_start"][:10]))
            last = min(end, date.fromisoformat(permit["scheduled_end"][:10]))
        except ValueError:
            continue
        day = first
        while day <= last:
            counts[day.strftime(fmt)].add(permit["permit"])
            day += timedelta(days=1)
    return {key: len(value) for key, value in counts.items()}


def finish(permits, row_counts, filtered, limit, today):
    """Permits still running or upcoming come first (soonest first), then past ones (latest first)."""
    ordered = sorted(permits.values(), key=lambda p: (p["scheduled_start"], p["permit"]))
    current = [p for p in ordered if p["scheduled_end"][:10] >= str(today)]
    past = [p for p in ordered if p["scheduled_end"][:10] < str(today)]
    ordered = current + past[::-1]
    for permit in ordered:
        matched = permit.pop("_rows")
        if filtered:
            permit["other_locations_outside_filter"] = row_counts[permit["permit"]] - matched
        if len(permit["locations"]) > MAX_LOCATIONS:
            permit["more_locations_not_listed"] = len(permit["locations"]) - MAX_LOCATIONS
            del permit["locations"][MAX_LOCATIONS:]
    shown = ordered if not limit else ordered[:limit]
    for permit in shown:
        permit["permit_url"] = permit_url(permit["permit"])
    return ordered, shown, len(ordered) - len(shown)


def report(start, end, street=None, area=None, limit=25, window_label=None, today=None):
    now = datetime.now(CHICAGO)
    today = today or now.date()
    buckets = {"issued": {}, "pending": {}}
    row_counts = collections.Counter()
    street_permits = collections.defaultdict(set)
    lapsed = set()
    examples = {"issued": [], "pending": []}
    unlocated_count, no_location, no_range = 0, 0, 0
    for row in fetch_rows(start, end):
        status = classify(row)
        number = row.get("applicationnumber")
        if status is None or not number:
            continue
        # Never issued and already past its end date: counted if it matches the search, never listed.
        is_lapsed = status == "pending" and (row.get("applicationenddate") or "9999")[:10] < str(today)
        if not is_lapsed:
            row_counts[number] += 1
        if street:
            if not street.matches(row_street(row)):
                continue
            if street.block:
                overlap = street.block_overlaps(row)
                if overlap is None:
                    no_range += 1
                if not overlap:
                    continue
        if area:
            try:
                miles = distance_miles(row["latitude"], row["longitude"], area["center"])
            except (KeyError, TypeError, ValueError):
                if is_lapsed:
                    continue
                block = location_text(row)
                if block == UNLISTED:
                    no_location += 1
                    continue
                unlocated_count += 1
                listed = examples[status]
                if len(listed) < UNLOCATED_LISTED and all(e["block"] != block for e in listed):
                    listed.append({"permit": number, "permit_url": permit_url(number),
                                   "status": status, "block": block})
                continue
            if miles > area["radius"]:
                continue
        if is_lapsed:
            lapsed.add(number)
            continue
        permit = buckets[status].setdefault(number, new_permit(row, status))
        permit["_rows"] += 1
        entry = location_entry(row)
        if entry not in permit["locations"]:
            permit["locations"].append(entry)
        street_permits[street_label(row) or UNLISTED].add(number)

    filtered = bool(street or area)
    issued_all, issued, issued_hidden = finish(buckets["issued"], row_counts, filtered, limit, today)
    pending_all, pending, pending_hidden = finish(buckets["pending"], row_counts, filtered, limit, today)

    result = {
        "checked_at": now.isoformat(timespec="seconds"),
        "today_chicago": f"{today} ({today:%A})",
        "window": {"start": str(start), "end": str(end), "label": window_label},
        "scope": "Chicago citywide",
        "issued_permits": len(issued_all),
        "pending_applications": len(pending_all),
        "lapsed_unissued_applications": len(lapsed),
        "summary": {
            "permits_active_by_day" if (end - start).days < 31 else "permits_active_by_month": {
                "issued": daily_counts(start, end, issued_all),
                "pending": daily_counts(start, end, pending_all)},
            "top_streets": [[name, len(numbers)] for name, numbers in
                            sorted(street_permits.items(), key=lambda kv: (-len(kv[1]), kv[0]))
                            if name != UNLISTED][:10],
        },
        "permits": issued,
        "pending": pending,
        "not_listed_because_of_limit": {"permits": issued_hidden, "pending": pending_hidden},
        "source": DATASET_PAGE,
    }
    if street:
        result["scope"] = f"Street: {street.describe()}"
        match = {"query": street.text, "matched_street_names": sorted(street_permits)}
        if street.block:
            match["house_number_block"] = f"{street.block[0]}–{street.block[1]}"
            match["rows_on_street_without_address_range"] = no_range
        if not issued_all and not pending_all:
            try:
                match.update(street_check(street))
            except (OSError, ValueError, http.client.HTTPException) as error:
                match["street_check"] = f"unavailable: {error}"
        result["street_match"] = match
    if area:
        result["scope"] = (f"Within {area['radius']:g} miles of {area['label']} "
                           f"({area['center'][0]:.5f}, {area['center'][1]:.5f}), by each location's mapped start point")
        result["area"] = {"center": list(area["center"]), "radius_miles": area["radius"], "label": area["label"],
                          "rows_without_map_point": unlocated_count,
                          "rows_without_map_point_examples": (examples["issued"] + examples["pending"])[:UNLOCATED_LISTED],
                          "rows_without_any_location": no_location}
    return result


# ---------------------------------------------------------------- command line

def resolve_when(name, today):
    if name == "today":
        return today, today
    if name == "tomorrow":
        return today + timedelta(days=1), today + timedelta(days=1)
    if name == "this-weekend":
        if today.weekday() == 6:
            return today, today
        saturday = today + timedelta(days=(5 - today.weekday()) % 7)
        return saturday, saturday + timedelta(days=1)
    if name == "this-week":
        return today, today + timedelta(days=6 - today.weekday())
    if name == "next-week":
        monday = today + timedelta(days=7 - today.weekday())
        return monday, monday + timedelta(days=6)
    return today, today + timedelta(days=6)


def parse_point(text):
    try:
        lat, lon = (float(part) for part in text.split(","))
    except ValueError:
        raise argparse.ArgumentTypeError("use LAT,LON in decimal degrees, e.g. 41.8577,-87.6560") from None
    if not (CITY_BOUNDS[0] <= lat <= CITY_BOUNDS[1] and CITY_BOUNDS[2] <= lon <= CITY_BOUNDS[3]):
        raise argparse.ArgumentTypeError(f"{lat},{lon} is outside Chicago")
    return lat, lon


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--today", action="store_true", help="print today's Chicago date and exit (no network)")
    parser.add_argument("--when", choices=WHEN_CHOICES, help="relative window, resolved in America/Chicago")
    parser.add_argument("--start", type=date.fromisoformat, help="first Chicago date (YYYY-MM-DD)")
    parser.add_argument("--end", type=date.fromisoformat, help="last Chicago date, inclusive")
    where = parser.add_mutually_exclusive_group()
    where.add_argument("--street", help='street, optionally with a house number: "N Clark St", "3700 N Clark St"')
    where.add_argument("--near", type=parse_point, metavar="LAT,LON", help="center point inside Chicago")
    where.add_argument("--wrigley", action="store_true", help="center on Wrigley Field")
    parser.add_argument("--radius", type=float, help="miles from --near or --wrigley (default 0.5, max 5)")
    parser.add_argument("--label", help="name of the --near place, shown in the scope")
    parser.add_argument("--limit", type=int, default=25, help="most permits to list per group (0 = all)")
    args = parser.parse_args(argv)

    today = datetime.now(CHICAGO).date()
    if args.today:
        if any((args.when, args.start, args.end, args.street, args.near, args.wrigley, args.radius,
                args.label)) or args.limit != 25:
            parser.error("--today takes no other options.")
        print(json.dumps({"today_chicago": str(today), "weekday": f"{today:%A}"}))
        return
    if args.when and (args.start or args.end):
        parser.error("Use --when or --start/--end, not both.")
    label = args.when.replace("-", " ") if args.when else None
    if args.when:
        start, end = resolve_when(args.when, today)
    else:
        start = args.start or today
        end = args.end or start + timedelta(days=6)
    if end < start:
        parser.error("Choose an end date on or after the start date.")
    if (end - start).days >= MAX_WINDOW_DAYS:
        parser.error(f"Choose a window of at most {MAX_WINDOW_DAYS} days.")
    if args.limit < 0:
        parser.error("--limit must be 0 or more.")
    if args.radius is not None and not (args.near or args.wrigley):
        parser.error("--radius needs --near or --wrigley.")
    radius = 0.5 if args.radius is None else args.radius
    if not 0.05 <= radius <= 5:
        parser.error("--radius must be between 0.05 and 5 miles.")
    if args.label and not args.near:
        parser.error("--label goes with --near.")

    street = area = None
    if args.street is not None:
        try:
            street = StreetQuery(args.street)
        except ValueError as error:
            parser.error(str(error))
    elif args.near:
        area = {"center": args.near, "radius": radius, "label": args.label or "the given point"}
    elif args.wrigley:
        area = {"center": WRIGLEY, "radius": radius, "label": "Wrigley Field"}

    try:
        result = report(start, end, street, area, args.limit, label)
    except (OSError, ValueError, KeyError, http.client.HTTPException) as error:
        sys.exit(f"Chicago permit lookup failed: {error}")
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()

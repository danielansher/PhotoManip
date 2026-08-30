"""Airport reference data, name resolution and great-circle geometry.

Destinations in the calendar feed arrive as human city names ("New York City",
"Seattle", "LaGuardia"), so resolving them to a single IATA code is the main
correctness problem in the pipeline. `resolve_destination` scores candidates
rather than guessing, and records how confident it was.
"""
from __future__ import annotations

import csv
import math
import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import airportsdata

REF = Path(__file__).resolve().parents[2] / "data" / "ref"

# Names that are airports (or airport-ish) rather than cities. Anything that
# resolves through here skips candidate scoring entirely.
ALIASES = {
    "laguardia": "LGA",
    "kennedy intl": "JFK",
    "kennedy international": "JFK",
    "john f kennedy": "JFK",
    "los angeles intl": "LAX",
    "washington-reagan": "DCA",
    "washington reagan": "DCA",
    "washington, d.c.": "DCA",
    "washington dc": "DCA",
    "newark": "EWR",
    "seatac": "SEA",
    "seattle tacoma intl apt": "SEA",
    "sea-tac": "SEA",
    "orly": "ORY",
    "heathrow": "LHR",
    "gatwick": "LGW",
    "stansted": "STN",
    "changi": "SIN",
    "narita": "NRT",
    "haneda": "HND",
    "incheon": "ICN",
    "schiphol": "AMS",
    "charles de gaulle": "CDG",
    "fiumicino": "FCO",
    "ciampino": "CIA",
    # Destinations whose common name matches neither the dataset's city nor
    # its official airport name.
    "busuanga": "USU",
    "coron": "USU",
    "caticlan": "MPH",
    "boracay": "MPH",
    "provence": "MRS",
    "cebu": "CEB",
    "florence": "FLR",
    "firenze": "FLR",
}

# Cities with several commercial airports, ordered by how often a traveller
# based in New York would plausibly use them. Used only as a last-resort tie
# break -- route and duration evidence outrank it.
CITY_PREFERENCE = {
    "new york": ["JFK", "LGA", "EWR"],
    "new york city": ["JFK", "LGA", "EWR"],
    "washington": ["DCA", "IAD", "BWI"],
    "london": ["LHR", "LGW", "STN", "LCY", "LTN"],
    "paris": ["CDG", "ORY", "BVA"],
    "tokyo": ["NRT", "HND"],
    "milan": ["MXP", "LIN", "BGY"],
    "rome": ["FCO", "CIA"],
    "chicago": ["ORD", "MDW"],
    "houston": ["IAH", "HOU"],
    "miami": ["MIA", "FLL"],
    "seoul": ["ICN", "GMP"],
    "moscow": ["SVO", "DME"],
    "berlin": ["BER", "TXL", "SXF"],
    "stockholm": ["ARN", "BMA", "NYO"],
    "barcelona": ["BCN"],
    "osaka": ["KIX", "ITM"],
    "sao paulo": ["GRU", "CGH"],
    "buenos aires": ["EZE", "AEP"],
}


def _norm(s: str) -> str:
    """Casefold and strip accents so 'Málaga' and 'Malaga' compare equal."""
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", s).strip().lower()


@dataclass(frozen=True)
class Airport:
    iata: str
    name: str
    city: str
    country: str
    lat: float
    lon: float
    tz: str


@lru_cache(maxsize=1)
def _by_iata() -> dict[str, Airport]:
    out: dict[str, Airport] = {}
    for code, r in airportsdata.load("IATA").items():
        if not code or len(code) != 3:
            continue
        try:
            out[code] = Airport(
                iata=code,
                name=r["name"],
                city=r.get("city") or "",
                country=r.get("country") or "",
                lat=float(r["lat"]),
                lon=float(r["lon"]),
                tz=r.get("tz") or "",
            )
        except (KeyError, TypeError, ValueError):
            continue
    return out


@lru_cache(maxsize=1)
def _city_index() -> dict[str, list[str]]:
    """Map normalised city (and airport-name) tokens to candidate IATA codes."""
    idx: dict[str, set[str]] = {}
    for code, ap in _by_iata().items():
        for key in (ap.city, ap.name):
            k = _norm(key)
            if k:
                idx.setdefault(k, set()).add(code)
        # "John F Kennedy International Airport" -> also index without the
        # generic Airport/International suffixes so 'Bergstrom' style names hit.
        stripped = _norm(re.sub(r"\b(international|intl|airport|regional|municipal)\b", "", ap.name))
        if stripped:
            idx.setdefault(stripped, set()).add(code)
    return {k: sorted(v) for k, v in idx.items()}


def get(iata: str) -> Airport | None:
    return _by_iata().get((iata or "").upper())


def haversine_km(a: Airport, b: Airport) -> float:
    r = 6371.0088
    p1, p2 = math.radians(a.lat), math.radians(b.lat)
    dp = p2 - p1
    dl = math.radians(b.lon - a.lon)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(h))


@lru_cache(maxsize=1)
def openflights_routes() -> set[tuple[str, str, str]]:
    """(airline_iata, src_iata, dst_iata) triples from the OpenFlights dump.

    The dump is a 2014 snapshot, so absence is weak evidence but presence is
    strong: it confirms the airline has actually flown that city pair.
    """
    path = REF / "openflights_routes.dat"
    out: set[tuple[str, str, str]] = set()
    if not path.exists():
        return out
    with path.open(encoding="utf-8", errors="replace") as fh:
        for row in csv.reader(fh):
            if len(row) < 5:
                continue
            al, src, dst = row[0].strip(), row[2].strip(), row[4].strip()
            if len(al) == 2 and len(src) == 3 and len(dst) == 3:
                out.add((al.upper(), src.upper(), dst.upper()))
    return out


def parse_location(loc: str) -> str | None:
    """Pull the IATA code out of a calendar location like 'Greensboro GSO'."""
    if not loc:
        return None
    m = re.search(r"\(([A-Z]{3})\)\s*$", loc.strip())
    if m and m.group(1) in _by_iata():
        return m.group(1)
    m = re.search(r"\b([A-Z]{3})\b\s*(?:Terminal\s*\w+)?\s*$", loc.strip())
    if m and m.group(1) in _by_iata():
        return m.group(1)
    return None


def candidates(name: str) -> list[str]:
    """Candidate IATA codes for a free-text place name."""
    n = _norm(name)
    if not n:
        return []
    raw = name.strip().upper()
    if len(raw) == 3 and raw in _by_iata():
        return [raw]
    if n in ALIASES:
        return [ALIASES[n]]
    hits = _city_index().get(n, [])
    if not hits:
        # 'Fort Lauderdale' vs 'Fort Lauderdale Hollywood' style mismatches.
        for key, codes in _city_index().items():
            if key.startswith(n + " ") or n.startswith(key + " "):
                hits = codes
                break
    if not hits:
        # Last resort: the place name appears as a whole word inside an airport
        # name ('Cebu' in 'Mactan Cebu International Airport').
        hits = [
            code
            for code, ap in _by_iata().items()
            if re.search(rf"\b{re.escape(n)}\b", _norm(ap.name))
        ]
    # Only keep airports with real scheduled service signal to cut noise from
    # the many tiny fields sharing a city name.
    routes = openflights_routes()
    served = {c for c in hits if any(r[1] == c or r[2] == c for r in routes)}
    return sorted(served) if served else sorted(hits)


def expected_block_hours(km: float) -> float:
    """Rough scheduled block time: cruise at ~800 km/h plus taxi/climb overhead."""
    return km / 800.0 + 0.55


def resolve_destination(
    name: str,
    origin: str | None,
    airline: str | None,
    duration_h: float | None,
    prior: dict[str, int] | None = None,
) -> tuple[str | None, str]:
    """Resolve a destination name to one IATA code.

    Returns (iata, confidence) where confidence is 'exact', 'route',
    'duration', 'prior' or 'ambiguous'.
    """
    cands = candidates(name)
    if not cands:
        return None, "unresolved"
    if len(cands) == 1:
        return cands[0], "exact"

    origin_ap = get(origin) if origin else None
    routes = openflights_routes()
    prior = prior or {}

    scored: list[tuple[float, str, str]] = []
    for c in cands:
        ap = get(c)
        if ap is None:
            continue
        score = 0.0
        why = "prior"
        if origin and airline and (airline.upper(), origin.upper(), c) in routes:
            score += 100.0
            why = "route"
        elif origin and (
            any(r[1] == origin.upper() and r[2] == c for r in routes)
        ):
            score += 40.0
            why = "route"
        if origin_ap is not None and duration_h:
            km = haversine_km(origin_ap, ap)
            err = abs(expected_block_hours(km) - duration_h)
            score += max(0.0, 30.0 - err * 12.0)
            if err < 0.75 and score < 100:
                why = "duration"
        pref = CITY_PREFERENCE.get(_norm(name))
        if pref and c in pref:
            score += (len(pref) - pref.index(c)) * 2.0
        score += min(prior.get(c, 0), 20) * 0.5
        scored.append((score, c, why))

    if not scored:
        return None, "unresolved"
    scored.sort(key=lambda t: (-t[0], t[1]))
    best = scored[0]
    if len(scored) > 1 and abs(scored[0][0] - scored[1][0]) < 3.0:
        return best[1], "ambiguous"
    return best[1], best[2]

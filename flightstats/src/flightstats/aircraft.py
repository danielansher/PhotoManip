"""Aircraft type normalisation, inference and (optional) tail-number lookup.

Booking email names an aircraft *type* at best, and usually not even that.
The specific airframe -- and therefore its build year and whether it has since
been retired -- is only knowable from a tail number, which requires a flight
tracking API. This module therefore does three separate things and keeps them
clearly labelled:

* `normalise`  - map free text ("Boeing 737-8 MAX") onto a reference type.
* `infer`      - guess the type from what the airline flies on that route,
                 using the OpenFlights equipment column. Marked `inferred`.
* `lookup_tail`- resolve a registration to build year / status. Requires an
                 API key; returns None when unconfigured, never a guess.
"""
from __future__ import annotations

import csv
import json
import os
import re
from collections import Counter
from datetime import date
from functools import lru_cache
from pathlib import Path

REF = Path(__file__).resolve().parents[2] / "data" / "ref"


@lru_cache(maxsize=1)
def reference() -> dict[str, dict]:
    return json.loads((REF / "aircraft_types.json").read_text())["types"]


# Ordered longest-pattern-first so "737-800" wins over a bare "737".
_PATTERNS: list[tuple[str, str]] = [
    (r"7378?\s*max\s*8|737-?8\s*max|737\s*max\s*8|\b73[78]M\b|B38M", "B737-8"),
    (r"737\s*max\s*9|737-?9\s*max|B39M", "B737-9"),
    (r"737-?900|739\b", "B737-900"),
    (r"737-?800|738\b", "B737-800"),
    (r"737-?700|73[G7]\b", "B737-700"),
    (r"757-?200|75[23]\b", "B757-200"),
    (r"767-?400|764\b", "B767-400"),
    (r"767-?300|76[3W]\b", "B767-300"),
    (r"777-?300|77W\b|773\b", "B777-300"),
    (r"777-?200|772\b|77L\b", "B777-200"),
    (r"787-?10|78[JX]\b", "B787-10"),
    (r"787-?9|789\b", "B787-9"),
    (r"787-?8|788\b", "B787-8"),
    (r"747-?400|744\b", "B747-400"),
    (r"717\b", "B717-200"),
    (r"md-?88|M88", "MD-88"),
    (r"md-?90|M90", "MD-90"),
    (r"a321neo|a21n|321neo", "A321neo"),
    (r"a320neo|a20n|320neo", "A320neo"),
    (r"a319neo|a19n", "A319neo"),
    (r"a321|321\b", "A321"),
    (r"a320|320\b", "A320"),
    (r"a319|319\b", "A319"),
    (r"a220-?300|bcs3|223\b", "A220-300"),
    (r"a220-?100|bcs1|221\b", "A220-100"),
    (r"a330-?900|a339|33[9X]\b", "A330-900"),
    (r"a330-?300|a333", "A330-300"),
    (r"a330-?200|a332", "A330-200"),
    (r"a350-?1000|a35k", "A350-1000"),
    (r"a350-?900|a359|350\b", "A350-900"),
    (r"a380|388\b", "A380-800"),
    (r"e-?175|e75|emb-?175", "E175"),
    (r"e-?190|e90|emb-?190", "E190"),
    (r"e-?195|e95", "E195"),
    (r"crj-?900|cr9", "CRJ-900"),
    (r"crj-?700|cr7", "CRJ-700"),
    (r"crj-?200|cr2", "CRJ-200"),
    (r"q400|dh4|dash\s*8", "DH8D"),
    (r"atr-?72|at7", "AT76"),
]


def normalise(text: str | None) -> str | None:
    """Map free-form aircraft text onto a reference type key."""
    if not text:
        return None
    t = re.sub(r"\s+", " ", str(text)).strip().lower()
    for pat, key in _PATTERNS:
        if re.search(pat, t, re.I):
            return key
    return None


@lru_cache(maxsize=1)
def _equipment_by_route() -> dict[tuple[str, str, str], list[str]]:
    """(airline, src, dst) -> equipment codes the airline scheduled there."""
    path = REF / "openflights_routes.dat"
    out: dict[tuple[str, str, str], list[str]] = {}
    if not path.exists():
        return out
    with path.open(encoding="utf-8", errors="replace") as fh:
        for row in csv.reader(fh):
            if len(row) < 9:
                continue
            al, src, dst, equip = row[0].strip().upper(), row[2].strip().upper(), row[4].strip().upper(), row[8].strip()
            if len(al) == 2 and len(src) == 3 and len(dst) == 3 and equip:
                out[(al, src, dst)] = equip.split()
    return out


def _plausible(type_key: str, year: int | None) -> bool:
    """Could this type have operated a passenger flight in `year`?

    The route dump is a 2014 snapshot, so it happily suggests an MD-88 for a
    2026 flight or, in reverse, a type that had not yet been delivered. Filter
    both directions rather than publishing an impossible answer.
    """
    if year is None:
        return True
    ref = reference().get(type_key)
    if not ref:
        return True
    first = ref.get("first_delivery")
    if first and year < first:
        return False
    status = (ref.get("service_status") or "").lower()
    if "retired" in status and year >= 2021:
        return False
    return True


@lru_cache(maxsize=1)
def _fleets() -> dict[str, list[dict]]:
    path = REF / "carrier_fleets.json"
    if not path.exists():
        return {}
    return json.loads(path.read_text()).get("fleets", {})


@lru_cache(maxsize=1)
def _known() -> list[dict]:
    path = REF / "known_aircraft.json"
    if not path.exists():
        return []
    return json.loads(path.read_text()).get("known", [])


def known_for(airline: str | None, flight_number: str | None, flight_date: str | None):
    """A type confirmed for this flight, if one is on record."""
    if not (airline and flight_number):
        return None
    best = None
    for rule in _known():
        if rule.get("airline") != airline or str(rule.get("flight_number")) != str(flight_number):
            continue
        if rule.get("date") and rule["date"] != flight_date:
            continue
        # A dated rule is more specific than an undated one.
        if best is None or (rule.get("date") and not best.get("date")):
            best = rule
    return best


@lru_cache(maxsize=1)
def _bands() -> dict[str, list[dict]]:
    path = REF / "flight_number_bands.json"
    if not path.exists():
        return {}
    return json.loads(path.read_text()).get("bands", {})


@lru_cache(maxsize=1)
def _codeshares() -> list[dict]:
    path = REF / "codeshare_operators.json"
    if not path.exists():
        return []
    return json.loads(path.read_text()).get("operators", [])


def resolve_operator(
    airline: str | None,
    flight_number: str | None,
    origin: str | None = None,
    destination: str | None = None,
) -> dict:
    """Work out who actually flies a flight sold under `airline`'s code.

    A marketing flight number says who sold the seat. US carriers publish their
    numbers in blocks -- mainline, regional affiliate, codeshare -- so the block
    plus a table of named partners is what separates a mainline narrowbody from
    a Delta Connection E175 or an Iberia widebody on an American ticket.

    Returns {operator, kind, label, source}; `operator` is None when a codeshare
    is detected but the partner is not on record.
    """
    out = {"operator": airline, "kind": "mainline", "label": None, "source": "marketing"}
    if not airline:
        return out
    route = f"{origin}-{destination}" if origin and destination else None

    for rule in _codeshares():
        if rule.get("airline") != airline:
            continue
        if str(rule.get("flight_number")) != str(flight_number):
            continue
        if rule.get("route") and route and rule["route"] != route:
            continue
        return {"operator": rule.get("operator"), "kind": "codeshare",
                "label": rule.get("note"), "source": "codeshare-table"}

    try:
        n = int(str(flight_number))
    except (TypeError, ValueError):
        return out
    for band in _bands().get(airline.upper(), []):
        if band["from"] <= n <= band["to"]:
            if band["kind"] == "regional":
                # Still that carrier's fleet, but the regional half of it.
                return {"operator": airline, "kind": "regional",
                        "label": band.get("label"), "source": "band"}
            # Codeshare with no named partner: do not credit it to the marketer.
            return {"operator": None, "kind": "codeshare",
                    "label": "operator not identified", "source": "band"}
    return out


def role_for(distance_km: float | None) -> str | None:
    """Which fleet role a leg of this length is normally flown by."""
    if distance_km is None:
        return None
    if distance_km > 5000:
        return "long"
    if distance_km >= 2000:
        return "medium"
    return "short"


def infer_from_fleet(
    airline: str | None,
    flight_date: str | None,
    distance_km: float | None,
    role_override: str | None = None,
) -> tuple[str | None, str]:
    """Pick the most representative type the carrier flew in that role and year.

    This is the primary method: the route dump is a 2014 snapshot and is badly
    wrong for long-haul, where it still proposes 747s for carriers that have
    since replaced them with 787s and A350s.
    """
    role = role_override or role_for(distance_km)
    if not (airline and role):
        return None, "unknown"
    entries = _fleets().get(airline.upper())
    if not entries:
        return None, "unknown"
    year = None
    if flight_date:
        try:
            year = date.fromisoformat(flight_date).year
        except ValueError:
            year = None
    year = year or date.today().year

    best, best_w = None, -1
    for e in entries:
        if role not in e.get("roles", []):
            continue
        if year < e.get("from", 0):
            continue
        if e.get("to") is not None and year > e["to"]:
            continue
        if not _plausible(e["type"], year):
            continue
        if e.get("weight", 0) > best_w:
            best, best_w = e["type"], e.get("weight", 0)
    return (best, "inferred-fleet") if best else (None, "unknown")


def infer(
    airline: str | None,
    origin: str | None,
    destination: str | None,
    flight_date: str | None = None,
) -> tuple[str | None, str]:
    """Infer a likely type from historic scheduled equipment on the route.

    Returns (type_key, provenance). Provenance is 'inferred-route' when the
    airline's own equipment is known, 'inferred-market' when only other
    carriers on the pair are, and 'unknown' otherwise. Candidates that could
    not have flown on `flight_date` are discarded.
    """
    if not (origin and destination):
        return None, "unknown"
    year = None
    if flight_date:
        try:
            year = date.fromisoformat(flight_date).year
        except ValueError:
            year = None

    eq = _equipment_by_route()
    if airline:
        codes = eq.get((airline.upper(), origin.upper(), destination.upper()))
        if codes:
            for c in codes:
                k = normalise(c)
                if k and _plausible(k, year):
                    return k, "inferred-route"
    tally: Counter[str] = Counter()
    for (_al, s, d), codes in eq.items():
        if s == origin.upper() and d == destination.upper():
            for c in codes:
                k = normalise(c)
                if k and _plausible(k, year):
                    tally[k] += 1
    if tally:
        return tally.most_common(1)[0][0], "inferred-market"
    return None, "unknown"


def describe(type_key: str | None, flight_date: str | None = None) -> dict:
    """Reference facts for a type, plus type age at the time of the flight."""
    if not type_key:
        return {}
    ref = reference().get(type_key)
    if not ref:
        return {}
    out = dict(ref)
    out["type_key"] = type_key
    fd = ref.get("first_delivery")
    if fd:
        year = None
        if flight_date:
            try:
                year = date.fromisoformat(flight_date).year
            except ValueError:
                year = None
        year = year or date.today().year
        # Age of the *type* at the time of the flight, not of the airframe.
        out["type_age_years_at_flight"] = max(0, year - fd)
        out["type_age_years_now"] = max(0, date.today().year - fd)
    return out


def lookup_tail(registration: str) -> dict | None:
    """Resolve a registration to airframe build year / status.

    Requires a flight-data provider. Set `FLIGHTSTATS_AERO_API_KEY` (and
    optionally `FLIGHTSTATS_AERO_BASE`) to enable. Returns None when
    unconfigured -- the pipeline never fabricates airframe-level facts.
    """
    key = os.environ.get("FLIGHTSTATS_AERO_API_KEY")
    if not key or not registration:
        return None
    base = os.environ.get("FLIGHTSTATS_AERO_BASE", "https://aeroapi.flightaware.com/aeroapi")
    try:
        import urllib.request

        req = urllib.request.Request(
            f"{base}/aircraft/{registration}/owner",
            headers={"x-apikey": key, "Accept": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=20) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception:
        return None

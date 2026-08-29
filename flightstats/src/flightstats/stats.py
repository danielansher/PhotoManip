"""Aggregations over the enriched flight records.

Headline figures cover flights the archive owner actually took: bookings made
for other people and cancelled segments are excluded, and upcoming flights are
reported separately from flown ones so totals never mix the two.
"""
from __future__ import annotations

import json
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

from . import airports as A

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data"

EQUATOR_KM = 40075.017
MOON_KM = 384400.0


def _own(records: list[dict]) -> list[dict]:
    return [r for r in records if r.get("is_self") is not False and r.get("status") != "cancelled"]


def _label(code: str | None) -> str:
    ap = A.get(code)
    if not ap:
        return code or "?"
    return f"{ap.city or ap.name} ({code})"


def _top(counter: Counter, n: int, labeller=None) -> list[dict]:
    return [
        {"key": key, "label": labeller(key) if labeller else key, "count": count}
        for key, count in counter.most_common(n)
    ]


def compute(records: list[dict], today: date | None = None) -> dict:
    today = today or date.today()
    own = _own(records)
    flown = [r for r in own if not r.get("upcoming")]
    upcoming = [r for r in own if r.get("upcoming")]

    def km(rs):
        return sum(r.get("distance_km") or 0 for r in rs)

    def hours(rs):
        return sum(r.get("duration_h") or 0 for r in rs)

    airports = Counter()
    for r in flown:
        for c in (r.get("origin"), r.get("destination")):
            if c:
                airports[c] += 1

    dests = Counter(r["destination"] for r in flown if r.get("destination"))
    origins = Counter(r["origin"] for r in flown if r.get("origin"))
    airlines = Counter(r["airline"] for r in flown if r.get("airline"))
    aircraft = Counter(r["aircraft_key"] for r in flown if r.get("aircraft_key"))
    aircraft_conf = Counter(
        r["aircraft_key"] for r in flown
        if r.get("aircraft_key") and r.get("aircraft_provenance") == "confirmed"
    )
    countries = Counter()
    for r in flown:
        for c in (r.get("origin_country"), r.get("destination_country")):
            if c:
                countries[c] += 1
    cities = Counter(r["destination_city"] for r in flown if r.get("destination_city"))

    pairs, directional = Counter(), Counter()
    for r in flown:
        o, d = r.get("origin"), r.get("destination")
        if o and d:
            pairs["-".join(sorted((o, d)))] += 1
            directional[f"{o}-{d}"] += 1

    by_year = defaultdict(lambda: {"flights": 0, "km": 0.0, "hours": 0.0})
    for r in own:
        y = r.get("year")
        if y is None:
            continue
        by_year[y]["flights"] += 1
        by_year[y]["km"] += r.get("distance_km") or 0
        by_year[y]["hours"] += r.get("duration_h") or 0
    years = [
        {"year": y, "flights": v["flights"], "km": round(v["km"]), "hours": round(v["hours"], 1)}
        for y, v in sorted(by_year.items())
    ]

    ranked = sorted([r for r in flown if r.get("distance_km")], key=lambda r: r["distance_km"])
    intl = sum(1 for r in flown if r.get("international"))
    dom = sum(1 for r in flown if r.get("international") is False)

    total_km = km(flown)
    dates = sorted(r["date"] for r in flown)

    airline_names, aircraft_labels = {}, {}
    for r in flown:
        if r.get("airline"):
            airline_names[r["airline"]] = r.get("airline_name") or r["airline"]
        if r.get("aircraft_key"):
            aircraft_labels[r["aircraft_key"]] = r.get("aircraft_label") or r["aircraft_key"]

    return {
        "generated": today.isoformat(),
        "headline": {
            "flights_flown": len(flown),
            "flights_upcoming": len(upcoming),
            "total_km": round(total_km),
            "total_mi": round(total_km * 0.621371),
            "total_hours": round(hours(flown), 1),
            "unique_airports": len(airports),
            "unique_countries": len(countries),
            "unique_airlines": len(airlines),
            "unique_aircraft_types": len(aircraft),
            "first_flight": dates[0] if dates else None,
            "last_flight": dates[-1] if dates else None,
            "equator_laps": round(total_km / EQUATOR_KM, 2),
            "pct_to_moon": round(total_km / MOON_KM * 100, 1),
            "domestic": dom,
            "international": intl,
        },
        "top_destinations": _top(dests, 12, _label),
        "top_origins": _top(origins, 12, _label),
        "top_airports": _top(airports, 15, _label),
        "top_routes": _top(pairs, 12),
        "top_directional_routes": _top(directional, 12),
        "top_airlines": _top(airlines, 12, lambda k: airline_names.get(k, k)),
        "top_aircraft": _top(aircraft, 12, lambda k: aircraft_labels.get(k, k)),
        "top_aircraft_confirmed": _top(aircraft_conf, 12, lambda k: aircraft_labels.get(k, k)),
        "top_countries": _top(countries, 12),
        "top_cities": _top(cities, 12),
        "by_year": years,
        "longest_flight": ranked[-1] if ranked else None,
        "shortest_flight": ranked[0] if ranked else None,
        "upcoming": sorted(upcoming, key=lambda r: r["date"]),
        "data_quality": {
            "records_total": len(records),
            "excluded_booked_for_others": sum(1 for r in records if r.get("is_self") is False),
            "excluded_cancelled": sum(1 for r in records if r.get("status") == "cancelled"),
            "aircraft_provenance": dict(Counter(r.get("aircraft_provenance") for r in flown)),
            "destination_confidence": dict(
                Counter((r.get("dest_confidence") or "unknown").split("+")[0] for r in flown)
            ),
            "missing_flight_number": sum(1 for r in flown if not r.get("flight_number")),
            "missing_duration": sum(1 for r in flown if not r.get("duration_h")),
        },
    }


def build() -> dict:
    records = json.loads((DATA / "flights.json").read_text())
    s = compute(records)
    (DATA / "stats.json").write_text(json.dumps(s, indent=2))
    return s


if __name__ == "__main__":
    s = build()
    h = s["headline"]
    print(f"{h['flights_flown']} flights flown, {h['flights_upcoming']} upcoming")
    print(f"{h['total_km']:,} km ({h['equator_laps']}x the equator), {h['total_hours']:,}h airborne")
    print(f"{h['unique_airports']} airports, {h['unique_countries']} countries, {h['unique_airlines']} airlines")

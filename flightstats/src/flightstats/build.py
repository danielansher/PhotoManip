"""Pipeline entry point: raw sources -> deduplicated, enriched flights.json."""
from __future__ import annotations

import json
from dataclasses import asdict
from datetime import date, datetime
from pathlib import Path

from . import aircraft as AC
from . import airlines as AL
from . import airports as A
from . import parse_calendar as PC

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data"
RAW = DATA / "raw"

# Name variants that identify the archive's owner. Bookings ticketed to anyone
# else (family trips booked on his card) are kept but flagged, so they never
# silently inflate "where have I flown".
SELF_NAMES = {"daniel", "daniel ansher", "daniel e ansher", "daniel eulogio ansher",
              "ansher/daniel", "mr daniel eulogio ansher", "danieleulogio"}


def _is_self(name: str | None) -> bool | None:
    if not name:
        return None
    n = " ".join(str(name).replace("/", " ").replace(".", " ").lower().split())
    n = n.replace("mr ", "").replace("ms ", "").replace("mrs ", "").strip()
    if any(k in n for k in ("daniel", "danieleulogio")):
        return True
    return False


def load_overrides() -> list[dict]:
    """Rules marking bookings made for other people (see the ref file)."""
    path = DATA / "ref" / "traveler_overrides.json"
    if not path.exists():
        return []
    return json.loads(path.read_text()).get("not_self", [])


def apply_overrides(records: list[dict]) -> list[dict]:
    rules = load_overrides()
    for rec in records:
        route = f"{rec.get('origin')}-{rec.get('destination')}"
        for rule in rules:
            m = rule.get("match", {})
            if m.get("airline") and rec.get("airline") != m["airline"]:
                continue
            if m.get("routes") and route not in m["routes"]:
                continue
            if m.get("date_from") and rec["date"] < m["date_from"]:
                continue
            if m.get("date_to") and rec["date"] > m["date_to"]:
                continue
            rec["is_self"] = False
            rec["booked_for"] = rule.get("booked_for")
            rec["not_self_reason"] = rule.get("reason")
            break
    return records


def drop_rescheduled(records: list[dict]) -> list[dict]:
    """Collapse a flight that a schedule change re-dated by a day or two.

    An airline moving a segment leaves two calendar entries with the same
    carrier, number and city pair a day or so apart. Only one was ever flown,
    so keep the later (post-change) record.
    """
    from datetime import date as _date

    keep: list[dict] = []
    seen: dict[tuple, dict] = {}
    for rec in sorted(records, key=lambda r: r["date"]):
        if not (rec.get("airline") and rec.get("flight_number")):
            keep.append(rec)
            continue
        key = (rec["airline"], rec["flight_number"], rec.get("origin"), rec.get("destination"))
        prev = seen.get(key)
        if prev is not None:
            try:
                gap = (_date.fromisoformat(rec["date"]) - _date.fromisoformat(prev["date"])).days
            except ValueError:
                gap = 99
            if 0 <= gap <= 3:
                merged = _merge(prev, rec)
                merged["date"] = rec["date"]
                merged["rescheduled_from"] = prev["date"]
                keep[keep.index(prev)] = merged
                seen[key] = merged
                continue
        seen[key] = rec
        keep.append(rec)
    return keep


def _richness(rec: dict) -> int:
    """How many useful fields a record carries -- used to pick a merge winner."""
    keys = ("airline", "flight_number", "aircraft_type", "pnr", "cabin", "seat",
            "traveler", "arrive_local", "price_usd", "trip_purpose")
    return sum(1 for k in keys if rec.get(k))


def _merge(a: dict, b: dict) -> dict:
    """Merge two records for the same flight, preferring populated fields."""
    hi, lo = (a, b) if _richness(a) >= _richness(b) else (b, a)
    out = dict(hi)
    for k, v in lo.items():
        if out.get(k) in (None, "", []) and v not in (None, "", []):
            out[k] = v
    # A cancellation recorded anywhere wins over a stale confirmation.
    if "cancelled" in (a.get("status"), b.get("status")):
        out["status"] = "cancelled"
    return out


def dedupe(records: list[dict]) -> list[dict]:
    """Collapse duplicate calendar entries for the same physical flight."""
    by_key: dict[tuple, dict] = {}
    for rec in records:
        if rec.get("airline") and rec.get("flight_number"):
            key = ("fn", rec["date"], rec["airline"], rec["flight_number"])
        else:
            key = ("rt", rec["date"], rec.get("origin"), rec.get("destination"))
        if key in by_key:
            by_key[key] = _merge(by_key[key], rec)
        else:
            by_key[key] = rec

    # Second pass: an entry lacking a flight number that duplicates a routed
    # flight on the same day (e.g. "Flight to New York City" beside "DL 822").
    out: list[dict] = []
    routed = {(r["date"], r.get("origin"), r.get("destination")) for r in by_key.values()
              if r.get("flight_number")}
    for key, rec in by_key.items():
        if key[0] == "rt" and (rec["date"], rec.get("origin"), rec.get("destination")) in routed:
            continue
        out.append(rec)
    return sorted(out, key=lambda r: (r["date"], r.get("depart_local") or ""))


def load_gmail_seed(path: Path) -> list[dict]:
    """Booking records extracted from Gmail confirmations (PNR, fare, purpose)."""
    if not path.exists():
        return []
    recs = []
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line:
            continue
        d = json.loads(line)
        org, _, dst = (d.get("route") or "-").partition("-")
        recs.append({
            "date": d["date"],
            "origin": org or None,
            "destination": dst or None,
            "airline": d.get("airline"),
            "flight_number": str(d["flight"]).lstrip("0") if d.get("flight") else None,
            "cabin": d.get("cabin"),
            "seat": d.get("seat"),
            "pnr": d.get("pnr"),
            "traveler": d.get("traveler"),
            "price_usd": d.get("price_usd"),
            "trip_purpose": d.get("purpose"),
            "status": d.get("status", "confirmed"),
            "source": "gmail",
            "source_id": d.get("thread"),
            "dest_confidence": "exact",
        })
    return recs


def enrich(rec: dict, today: date) -> dict:
    org, dst = A.get(rec.get("origin")), A.get(rec.get("destination"))
    rec["origin_name"] = org.name if org else None
    rec["origin_city"] = org.city if org else None
    rec["origin_country"] = org.country if org else None
    rec["destination_name"] = dst.name if dst else None
    rec["destination_city"] = dst.city if dst else None
    rec["destination_country"] = dst.country if dst else None

    if org and dst:
        km = A.haversine_km(org, dst)
        rec["distance_km"] = round(km, 1)
        rec["distance_mi"] = round(km * 0.621371, 1)
        rec["international"] = org.country != dst.country
    else:
        rec["distance_km"] = rec["distance_mi"] = None
        rec["international"] = None

    rec["airline_name"] = AL.name_for().get(rec.get("airline") or "", rec.get("airline"))

    key = AC.normalise(rec.get("aircraft_type"))
    prov = "confirmed" if key else "unknown"
    if not key:
        # A type on record for this flight outranks every inference.
        hit = AC.known_for(rec.get("airline"), rec.get("flight_number"), rec.get("date"))
        if hit:
            key, prov = hit["type"], "confirmed"
            rec["aircraft_note"] = hit.get("note")
    op = AC.resolve_operator(rec.get("airline"), rec.get("flight_number"),
                             rec.get("origin"), rec.get("destination"))
    rec["operator"] = op["operator"]
    rec["operator_kind"] = op["kind"]
    rec["operator_note"] = op["label"]
    rec["operator_name"] = AL.name_for().get(op["operator"] or "", op["operator"])
    rec["codeshare"] = op["kind"] == "codeshare"
    if not key:
        key, prov = AC.infer_from_fleet(
            op["operator"], rec.get("date"), rec.get("distance_km"),
            role_override="regional" if op["kind"] == "regional" else None)
        if key and op["kind"] == "codeshare":
            prov = "inferred-fleet-operator"
    if not key:
        # Route equipment is a last resort and only trustworthy short-haul.
        if (rec.get("distance_km") or 0) < 2000:
            key, prov = AC.infer(rec.get("airline"), rec.get("origin"),
                                 rec.get("destination"), rec.get("date"))
    rec["aircraft_key"] = key
    rec["aircraft_provenance"] = prov
    info = AC.describe(key, rec.get("date"))
    rec["aircraft_label"] = info.get("label")
    rec["aircraft_manufacturer"] = info.get("manufacturer")
    rec["aircraft_family"] = info.get("family")
    rec["aircraft_first_delivery"] = info.get("first_delivery")
    rec["aircraft_production"] = info.get("production")
    rec["aircraft_service_status"] = info.get("service_status")
    rec["aircraft_body"] = info.get("body")
    rec["aircraft_type_age_at_flight"] = info.get("type_age_years_at_flight")
    rec["tail_number"] = rec.get("tail_number")

    rec["is_self"] = _is_self(rec.get("traveler"))
    try:
        d = date.fromisoformat(rec["date"])
        rec["upcoming"] = d > today
        rec["year"] = d.year
    except ValueError:
        rec["upcoming"], rec["year"] = None, None
    return rec


def build(today: date | None = None) -> list[dict]:
    today = today or date.today()
    events = PC.load(RAW / "calendar" / "all.json")
    segs, rejected = PC.parse_events(events)
    segs = PC.chain_origins(segs)
    records = [asdict(s) for s in segs]
    records += load_gmail_seed(RAW / "bookings_seed.jsonl")
    records = dedupe(records)
    records = drop_rescheduled(records)
    records = [enrich(r, today) for r in records]
    records = apply_overrides(records)

    (DATA / "rejected_events.json").write_text(json.dumps(rejected, indent=2))
    (DATA / "flights.json").write_text(json.dumps(records, indent=2))
    return records


if __name__ == "__main__":
    recs = build()
    print(f"built {len(recs)} flight records -> data/flights.json")

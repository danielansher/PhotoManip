"""Turn Google Calendar events into normalised flight segments.

The calendar carries four useful shapes, in descending order of reliability:

1. `DEFAULT` events whose description holds a full coded itinerary, including
   aircraft type ("Flight SQ 901 from Cebu (CEB) to Singapore (SIN)...").
2. `FROM_GMAIL` events Google auto-created from booking mail: title carries
   destination + flight number, `location` carries the origin.
3. `DEFAULT` events from booking tools whose description is line-oriented
   ("Delta flight 569 / Atlanta ATL 5:35pm - New York JFK 8:01pm").
4. Hand-written entries ("DELTA EWR > ATL // 4:45 PM").

Anything else matching the word "flight" is a reminder or to-do ("Book flight
for AA credit"). Those are rejected explicitly and written to a review file
rather than dropped, so the extraction stays auditable.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, asdict
from datetime import datetime
from pathlib import Path

from . import airports as A
from . import airlines as AL

# Titles describing an intention or chore rather than a flight taken. Anchored
# at the start so "Flight to X" is never caught by a stray verb later on.
REJECT_PREFIX = re.compile(
    r"^\s*(book|buy|cancel|pay|pick|file|find|confirm|research|look|apply|"
    r"renew|print|upgrade|select|add|change|rebook|refund|claim|submit|"
    r"remember|call|move|sign|go to|tell|hold|last chance|check[\s-]?in|"
    r"check in|choose|make sure|don'?t|do not)\b",
    re.I,
)
REJECT_ANY = re.compile(
    r"(check-?in reminder|reminder for your flight|\bcredit\b|\bdeadline\b|"
    r"\btodo\b|appointment|\bdmv\b)",
    re.I,
)

SUM_AUTO = re.compile(
    r"^Flight to\s+(?P<dest>.+?)"
    r"(?:\s*\((?P<al>[A-Z0-9]{2})\s*(?P<no>\d{1,4})\))?\s*$",
    re.I,
)
DESC_FULL = re.compile(
    r"Flight\s+(?P<al>[A-Z0-9]{2})\s*(?P<no>\d{1,4})\s+from\s+.*?\((?P<org>[A-Z]{3})\)"
    r"\s*to\s+.*?\((?P<dst>[A-Z]{3})\)",
    re.I,
)
# "Flight# AS531 from LAX -> SEA"  (Amazon/Concur exports)
CONCUR = re.compile(
    r"Flight#?\s*(?P<al>[A-Z0-9]{2})\s*(?P<no>\d{1,4})\s+from\s+(?P<org>[A-Z]{3})"
    r"\s*(?:->|→|to)\s*(?P<dst>[A-Z]{3})",
    re.I,
)
SUM_CODED = re.compile(
    r"Flight\s+(?P<al>[A-Z]{2})\s*0*(?P<no>\d{1,4})\s*:\s*(?P<org>[A-Z]{3})\s+to\s+(?P<dst>[A-Z]{3})",
    re.I,
)
# "Flight Number DL 2042" / "View Details of DL 2042"
FLIGHT_CODE = re.compile(r"\b(?P<al>[A-Z]{2})\s?(?P<no>\d{2,4})\b")
FLIGHT_NUM_LABEL = re.compile(r"Flight\s*(?:Number|#)?\s*(?P<al>[A-Z]{2})\s*(?P<no>\d{1,4})", re.I)
# "Delta flight 569" / "Southwest flight 4250"
NAMED_FLIGHT = re.compile(r"(?P<alname>[A-Za-z][A-Za-z' ]{2,25}?)\s+flight\s*#?\s*(?P<no>\d{1,4})\b", re.I)

AIRCRAFT = re.compile(
    r"on\s+an?\s+(?P<ac>(?:Boeing|Airbus|Embraer|Bombardier|McDonnell|ATR|"
    r"De Havilland|Canadair|Cessna)[^.;\n]*)",
    re.I,
)
CABIN = re.compile(r"Cabin Class:\s*([^.;(\n]+)", re.I)
SEAT = re.compile(r"Seat:\s*([0-9]{1,3}[A-K])", re.I)
CONF = re.compile(r"Confirmation\s*(?:number|code|#)?\s*:?\s*#?\s*([A-Z0-9]{5,7})\b", re.I)
PAX = re.compile(r"Passenger:\s*([^.;\n]+)", re.I)
IATA_TOKEN = re.compile(r"\b([A-Z]{3})\b")


@dataclass
class Segment:
    date: str
    airline: str | None = None
    flight_number: str | None = None
    origin: str | None = None
    destination: str | None = None
    depart_local: str | None = None
    arrive_local: str | None = None
    duration_h: float | None = None
    aircraft_type: str | None = None
    cabin: str | None = None
    seat: str | None = None
    pnr: str | None = None
    traveler: str | None = None
    status: str = "confirmed"
    source: str = "calendar"
    source_id: str | None = None
    dest_confidence: str | None = None
    raw_summary: str | None = None
    raw_location: str | None = None


def _dt(node: dict) -> datetime | None:
    v = (node or {}).get("dateTime") or (node or {}).get("date")
    if not v:
        return None
    try:
        return datetime.fromisoformat(v.replace("Z", "+00:00"))
    except ValueError:
        return None


def _iata_sequence(text: str) -> list[str]:
    """Valid airport codes appearing in `text`, in order, de-duplicated."""
    seen: list[str] = []
    for tok in IATA_TOKEN.findall(text or ""):
        if tok in AL.STOP or A.get(tok) is None:
            continue
        if not seen or seen[-1] != tok:
            seen.append(tok)
    return seen


def _reject(summary: str) -> bool:
    return bool(REJECT_PREFIX.search(summary) or REJECT_ANY.search(summary))


def parse_events(events: list[dict], prior: dict[str, int] | None = None) -> tuple[list["Segment"], list[dict]]:
    segs: list[Segment] = []
    rejected: list[dict] = []
    prior = dict(prior or {})

    for ev in events:
        summary = (ev.get("summary") or "").strip()
        desc = ev.get("description") or ""
        loc = (ev.get("location") or "").strip()
        blob = f"{summary}\n{desc}"
        start, end = _dt(ev.get("start")), _dt(ev.get("end"))

        if start is None:
            rejected.append({"summary": summary, "why": "no start time"})
            continue
        if _reject(summary):
            rejected.append({"summary": summary, "why": "reminder/to-do"})
            continue
        if not re.search(r"\bflight", blob, re.I) and not DESC_FULL.search(blob):
            rejected.append({"summary": summary, "why": "no flight keyword"})
            continue

        dur = round((end - start).total_seconds() / 3600, 3) if end else None
        seg = Segment(
            date=start.date().isoformat(),
            depart_local=start.isoformat(),
            arrive_local=end.isoformat() if end else None,
            duration_h=dur,
            source_id=ev.get("id"),
            raw_summary=summary,
            raw_location=loc or None,
            status="cancelled" if ev.get("status") == "cancelled" else "confirmed",
        )

        matched = False
        for rx in (DESC_FULL, CONCUR, SUM_CODED):
            m = rx.search(blob)
            if m:
                code = m.group("al").upper()
                if not AL._valid_code(code):
                    continue
                seg.airline = code
                seg.flight_number = str(int(m.group("no")))
                seg.origin = m.group("org").upper()
                seg.destination = m.group("dst").upper()
                seg.dest_confidence = "exact"
                matched = True
                break

        if not matched:
            m = SUM_AUTO.match(summary)
            if m:
                if m.group("al") and AL._valid_code(m.group("al").upper()):
                    seg.airline = m.group("al").upper()
                    seg.flight_number = str(int(m.group("no")))
                seg.origin = A.parse_location(loc)
                # A parenthesised code in the title beats a city-name guess.
                inline = _iata_sequence(m.group("dest"))
                if inline:
                    seg.destination, seg.dest_confidence = inline[-1], "exact"
                else:
                    seg.destination, seg.dest_confidence = A.resolve_destination(
                        m.group("dest"), seg.origin, seg.airline, dur, prior
                    )
                matched = True

        if not matched or not seg.origin or not seg.destination:
            # Fall back to reading airport codes straight out of the text, using
            # location for the origin when the body only names one endpoint.
            # Prefer whichever field yields a usable pair: structured
            # descriptions are authoritative, but a description full of
            # marketing boilerplate can surface a single spurious code.
            d_codes, s_codes = _iata_sequence(desc), _iata_sequence(summary)
            if len(d_codes) >= 2:
                codes = d_codes
            elif len(s_codes) >= 2:
                codes = s_codes
            else:
                codes = d_codes or s_codes
            loc_code = A.parse_location(loc)
            if len(codes) >= 2:
                seg.origin = seg.origin or codes[0]
                seg.destination = seg.destination or codes[1]
                seg.dest_confidence = seg.dest_confidence or "exact"
            elif len(codes) == 1 and loc_code and codes[0] != loc_code:
                seg.origin = seg.origin or loc_code
                seg.destination = seg.destination or codes[0]
                seg.dest_confidence = seg.dest_confidence or "exact"
            elif len(codes) == 1 and not seg.destination:
                seg.destination, seg.dest_confidence = codes[0], "exact"
                seg.origin = seg.origin or loc_code

        if not seg.flight_number:
            m = FLIGHT_NUM_LABEL.search(blob) or NAMED_FLIGHT.search(blob)
            if m:
                gd = m.groupdict()
                code = AL.to_iata(gd.get("al") or gd.get("alname"))
                if code and AL._valid_code(code):
                    seg.airline = seg.airline or code
                    seg.flight_number = str(int(m.group("no")))
        if not seg.airline:
            m = NAMED_FLIGHT.search(blob)
            if m:
                seg.airline = AL.to_iata(m.group("alname"))

        for rx, attr, cast in (
            (AIRCRAFT, "aircraft_type", lambda s: s.strip().rstrip(".")),
            (CABIN, "cabin", lambda s: s.strip()),
            (SEAT, "seat", lambda s: s.strip().upper()),
            (CONF, "pnr", lambda s: s.strip().upper()),
            (PAX, "traveler", lambda s: s.strip().title()),
        ):
            mm = rx.search(blob)
            if mm:
                setattr(seg, attr, cast(mm.group(1)))

        if not seg.destination or (seg.origin and seg.origin == seg.destination):
            rejected.append({"summary": summary, "why": "endpoints not resolved"})
            continue

        for code in (seg.origin, seg.destination):
            prior[code] = prior.get(code, 0) + 1
        segs.append(seg)

    return segs, rejected


def load(path: Path) -> list[dict]:
    return json.loads(path.read_text()).get("events", [])


def to_dicts(segs: list["Segment"]) -> list[dict]:
    return [asdict(s) for s in segs]


def chain_origins(segs: list["Segment"], max_gap_days: int = 21) -> list["Segment"]:
    """Fill a missing origin from the previous segment's destination.

    Some auto-created events carry no `location`, so the origin is unknown even
    though the flight plainly happened. Where the traveller's previous known
    landing point is recent enough to still hold, adopt it and mark the segment
    so the inference stays visible downstream.
    """
    from datetime import date

    ordered = sorted(segs, key=lambda s: (s.date, s.depart_local or ""))
    last_dest: str | None = None
    last_date: date | None = None
    for seg in ordered:
        try:
            d = date.fromisoformat(seg.date)
        except ValueError:
            continue
        if not seg.origin and last_dest and last_date is not None:
            if 0 <= (d - last_date).days <= max_gap_days and last_dest != seg.destination:
                seg.origin = last_dest
                seg.dest_confidence = (seg.dest_confidence or "") + "+chained-origin"
        if seg.destination:
            last_dest, last_date = seg.destination, d
    return ordered

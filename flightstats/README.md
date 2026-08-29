# flightstats

A personal flight history pipeline: it reconstructs every flight from Gmail
booking mail and Google Calendar, enriches each segment with airport geography
and aircraft data, and produces headline statistics plus an interactive
dashboard.

## Why it is built this way

Booking email is a messy source. Three problems dominate, and the pipeline
addresses each explicitly rather than hoping they average out:

1. **Not every booking is yours.** Flights bought for family arrive in the same
   mailbox. Left alone they inflate your totals and can hand you a "most
   frequent destination" you have never been to. `data/ref/traveler_overrides.json`
   records who a booking was really for; those segments stay in the dataset but
   are excluded from headline stats.
2. **Not every booking was flown.** Cancellations and airline schedule changes
   leave stale confirmations behind. Cancelled segments are marked, and a flight
   an airline re-dated by a day or two is collapsed to the single flight taken.
3. **Destinations arrive as city names.** "Flight to New York City" could be JFK,
   LGA or EWR. `airports.resolve_destination` scores candidates on whether the
   carrier actually flies the pair (OpenFlights), whether the block time matches
   the great-circle distance, and prior airport frequency — and records which
   evidence won, so low-confidence rows stay visible.

## Aircraft data: what is knowable

Airline booking email does **not** carry the aircraft type for most flights —
verified against Delta, United, American and Navan confirmations. So:

- **Confirmed** — the type was stated in the booking record.
- **Inferred** — taken from equipment the carrier scheduled on that route in the
  OpenFlights snapshot, filtered so a type can never predate the flight or be one
  already retired from passenger service by then. Directionally useful, not gospel.
- **Airframe age and retirement status need a tail number**, which booking mail
  never contains. `aircraft.lookup_tail()` is wired for a provider; set
  `FLIGHTSTATS_AERO_API_KEY` to enable it. Unconfigured it returns `None` — the
  pipeline never invents airframe facts.

## Layout

```
data/ref/        reference data (OpenFlights dumps, curated aircraft types, overrides)
data/raw/        captured source records (calendar export, Gmail booking seed)
data/flights.json  enriched per-segment output
data/stats.json    aggregated statistics
src/flightstats/
  airports.py       airport lookup, name resolution, great-circle distance
  airlines.py       carrier name <-> IATA resolution
  aircraft.py       type normalisation, route inference, tail-number hook
  parse_calendar.py calendar events -> flight segments
  build.py          dedupe, merge, enrich -> flights.json
  stats.py          aggregation -> stats.json
dashboard/       self-contained interactive dashboard
```

## Running it

```bash
pip install airportsdata
cd flightstats
PYTHONPATH=src python3 -m flightstats.build    # -> data/flights.json
PYTHONPATH=src python3 -m flightstats.stats    # -> data/stats.json
PYTHONPATH=src python3 -m pytest tests -q      # parser and resolver tests
```

Refreshing the source data means re-exporting calendar events and booking mail
into `data/raw/`; see `scripts/README.md`.

## Auditability

Every event the parser declines is written to `data/rejected_events.json` with a
reason, so a flight that goes missing can be traced rather than silently lost.

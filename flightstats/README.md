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
- **Inferred from fleet** — the primary method. `data/ref/carrier_fleets.json`
  records what each carrier actually operated, by role (long-haul widebody /
  medium / short) and by year; the leg's great-circle distance picks the role and
  the date picks the fleet. This replaced inference from the OpenFlights route
  dump, which is a 2014 snapshot: it was assigning 747-400s to Virgin Atlantic in
  2026 and United in 2027 — both retired theirs years earlier — and never once
  proposed a 787 or A350 across forty long-haul flights.
- **Historic route equipment** — the old method, now a last resort and only used
  under 2000 km, where fleets have turned over far less.
### Who actually flew it

A marketing flight number says who sold the seat, not who flew the aircraft, so
aircraft is resolved against the **operating** carrier:

- `data/ref/flight_number_bands.json` splits each carrier's numbers into
  mainline, regional affiliate and codeshare blocks. A Delta Connection or
  United Express number now draws from that carrier's regional jets rather than
  its mainline narrowbodies.
- `data/ref/codeshare_operators.json` names the partner on a codeshare — Delta
  5922 LHR–JFK is Virgin Atlantic, American 8649/8652 LAX–MAD is Iberia — and
  the aircraft comes from that partner's fleet.
- A codeshare whose operator is not on record is left blank rather than credited
  to the marketing carrier, so a partner's widebody never becomes American metal
  by default.

- **Known** — `data/ref/known_aircraft.json` records types confirmed by the
  traveller or a document. These outrank every inference. Add an entry and rebuild
  when you spot a wrong one.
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

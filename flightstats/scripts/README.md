# Refreshing the source data

The pipeline reads two captured sources from `data/raw/`.

## `calendar/all.json`

Google Calendar events matching the word "flight", covering the full archive.
Shape: `{"events": [ ...Google Calendar Events API resources... ]}`.

Fields used: `summary`, `location`, `description`, `start`, `end`, `status`,
`eventType`, `id`. Both auto-created `FROM_GMAIL` events and `DEFAULT` events
from booking tools are parsed.

Export it with the Calendar API (`events.list`) using `q=flight`,
`singleEvents=true`, a wide `timeMin`/`timeMax`, and follow `nextPageToken`
until exhausted, concatenating every page's `events` into one array.

## `bookings_seed.jsonl`

One JSON object per line, extracted from Gmail booking confirmations. It
supplies detail the calendar lacks — fare paid, trip purpose, PNR, cabin and
cancellations. Minimum fields:

```json
{"pnr":"GZAR2A","date":"2026-07-23","route":"LGA-BNA","src":"navan",
 "airline":"DL","flight":"2748","cabin":"Economy","price_usd":341.80,
 "traveler":"Daniel Eulogio Ansher","status":"confirmed"}
```

`status` may be `confirmed` or `cancelled`; a cancellation recorded here wins
over a stale calendar confirmation.

# Dashboard

`index.html` is a self-contained page: styles, behaviour, world geometry and the
flight data are all inlined, so it opens from disk with no server.

Rebuild the embedded payload after re-running the pipeline:

```bash
PYTHONPATH=src python3 -m flightstats.build
PYTHONPATH=src python3 -m flightstats.stats
python3 scripts/build_dashboard.py     # regenerates data.js and index.html
```

The page recomputes headline figures in the browser so the year filter is live;
that computation applies the same two rules as `stats.py` — bookings made for
other people and cancelled segments never count.

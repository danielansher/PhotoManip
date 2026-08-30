#!/usr/bin/env python3
"""Regenerate the dashboard payload and inline it into dashboard/index.html."""
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from flightstats import airports as A  # noqa: E402

DASH = ROOT / "dashboard"


def main() -> int:
    flights = json.loads((ROOT / "data" / "flights.json").read_text())
    stats = json.loads((ROOT / "data" / "stats.json").read_text())
    world = json.loads((DASH / "world.json").read_text()) if (DASH / "world.json").exists() else None
    if world is None:
        # Reuse the geometry already embedded in the current page.
        cur = (DASH / "data.js").read_text()
        world = json.loads(cur[len("window.FS="):-1])["world"]

    codes = {c for f in flights for c in (f.get("origin"), f.get("destination")) if c}
    aps = {}
    for c in sorted(codes):
        ap = A.get(c)
        if ap:
            aps[c] = {"n": ap.name, "c": ap.city, "k": ap.country,
                      "y": round(ap.lat, 3), "x": round(ap.lon, 3)}

    compact = [{
        "d": f["date"], "o": f.get("origin"), "t": f.get("destination"),
        "al": f.get("airline"), "aln": f.get("airline_name"), "fn": f.get("flight_number"),
        "km": f.get("distance_km"), "h": f.get("duration_h"),
        "ac": f.get("aircraft_label"), "acp": f.get("aircraft_provenance"),
        "acf": f.get("aircraft_first_delivery"), "acs": f.get("aircraft_service_status"),
        "acpr": f.get("aircraft_production"), "acb": f.get("aircraft_body"),
        "st": f.get("status"), "up": f.get("upcoming"), "self": f.get("is_self"),
        "bf": f.get("booked_for"), "cab": f.get("cabin"), "seat": f.get("seat"),
        "pnr": f.get("pnr"), "conf": (f.get("dest_confidence") or "").split("+")[0],
        "intl": f.get("international"), "y": f.get("year"),
        "op": f.get("operator"), "opn": f.get("operator_name"),
        "opk": f.get("operator_kind"), "cs": f.get("codeshare"),
    } for f in flights]

    payload = {"stats": stats, "flights": compact, "airports": aps, "world": world}
    js = "window.FS=" + json.dumps(payload, separators=(",", ":")) + ";"
    (DASH / "data.js").write_text(js)

    html = (DASH / "index.html").read_text()
    start = html.index("<script>") + len("<script>")
    end = html.index("</script>", start)
    html = html[:start] + js + html[end:]
    (DASH / "index.html").write_text(html)
    print(f"dashboard rebuilt: {len(compact)} flights, {len(aps)} airports")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

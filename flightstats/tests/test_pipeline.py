"""Tests for the parts of the pipeline where a silent error would be costly:
place-name resolution, event classification, and the correctness rules that
keep other people's bookings and cancelled flights out of the headline stats.
"""
import sys
from datetime import date
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from flightstats import aircraft as AC
from flightstats import airlines as AL
from flightstats import airports as A
from flightstats import build as B
from flightstats import parse_calendar as PC
from flightstats import stats as S


def ev(summary, location=None, description=None, start="2026-05-01T09:00:00-04:00",
       end="2026-05-01T12:00:00-04:00", event_type="FROM_GMAIL", status="confirmed", eid="x"):
    return {"summary": summary, "location": location, "description": description,
            "start": {"dateTime": start}, "end": {"dateTime": end},
            "eventType": event_type, "status": status, "id": eid}


class TestAirports:
    def test_parses_trailing_code_from_location(self):
        assert A.parse_location("Greensboro GSO") == "GSO"
        assert A.parse_location("Washington, D.C. DCA") == "DCA"
        assert A.parse_location("Seattle Tacoma Intl Apt (SEA)") == "SEA"

    def test_alias_beats_city_lookup(self):
        assert A.candidates("LaGuardia") == ["LGA"]
        assert A.candidates("Kennedy Intl") == ["JFK"]

    def test_resolves_name_appearing_inside_airport_name(self):
        # 'Cebu' is in the airport name but the dataset's city is Lapu-Lapu City.
        assert A.candidates("Cebu") == ["CEB"]

    def test_route_evidence_disambiguates_multi_airport_city(self):
        # LHR is the only London field Virgin flies to from JFK.
        code, why = A.resolve_destination("London", "JFK", "VS", 7.0, {})
        assert code == "LHR"
        assert why in {"route", "duration", "prior"}

    def test_duration_separates_same_named_airports(self):
        # Athens GA (AHN) is minutes from nowhere; Athens Greece is 3h from Munich.
        code, _ = A.resolve_destination("Athens", "MUC", "LH", 2.5, {})
        assert code == "ATH"

    def test_distance_is_great_circle(self):
        km = A.haversine_km(A.get("JFK"), A.get("LAX"))
        assert 3900 < km < 4050


class TestAirlines:
    @pytest.mark.parametrize("name,code", [
        ("Delta", "DL"), ("Southwest", "WN"), ("JetBlue", "B6"),
        ("Cebu Pacific", "5J"), ("TAP AIR PORTUGAL", "TP"), ("Korean Air", "KE"),
    ])
    def test_resolves_common_names(self, name, code):
        assert AL.to_iata(name) == code


class TestAircraft:
    @pytest.mark.parametrize("text,key", [
        ("Boeing 737-8 MAX", "B737-8"), ("Airbus A321neo", "A321neo"),
        ("B738", "B737-800"), ("777-300ER", "B777-300"), ("A359", "A350-900"),
    ])
    def test_normalises_free_text(self, text, key):
        assert AC.normalise(text) == key

    def test_never_infers_a_type_that_did_not_exist_yet(self):
        assert AC._plausible("B737-8", 2015) is False
        assert AC._plausible("B737-8", 2019) is True

    def test_never_infers_a_type_retired_by_then(self):
        assert AC._plausible("MD-88", 2026) is False
        assert AC._plausible("MD-88", 2015) is True

    def test_tail_lookup_returns_none_when_unconfigured(self, monkeypatch):
        monkeypatch.delenv("FLIGHTSTATS_AERO_API_KEY", raising=False)
        assert AC.lookup_tail("N123AA") is None


class TestParser:
    def test_extracts_auto_created_event(self):
        segs, _ = PC.parse_events([ev("Flight to Nashville (DL 2748)", "New York LGA")])
        assert len(segs) == 1
        s = segs[0]
        assert (s.airline, s.flight_number, s.origin, s.destination) == ("DL", "2748", "LGA", "BNA")

    def test_extracts_aircraft_and_pnr_from_rich_description(self):
        desc = ("Flight SQ 901 from Cebu (CEB) to Singapore (SIN). Confirmation: DUREZW. "
                "Cabin Class: Economy (X). Seat: 52H. "
                "Flight operated by Singapore Airlines on a Boeing 737-8 MAX.")
        segs, _ = PC.parse_events([ev("Flight to Singapore (SQ 901)", None, desc, event_type="DEFAULT")])
        s = segs[0]
        assert (s.origin, s.destination, s.pnr, s.seat) == ("CEB", "SIN", "DUREZW", "52H")
        assert AC.normalise(s.aircraft_type) == "B737-8"

    def test_parses_line_oriented_booking_description(self):
        desc = ("Delta flight 569\nAtlanta ATL 5:35pm (local time) - New York JFK 8:01pm "
                "(local time)\n\nConfirmation number: H75VLY")
        segs, _ = PC.parse_events([ev("Daniel's Flight to New York", "Atlanta ATL", desc,
                                      event_type="DEFAULT")])
        s = segs[0]
        assert (s.airline, s.flight_number, s.origin, s.destination) == ("DL", "569", "ATL", "JFK")

    @pytest.mark.parametrize("summary", [
        "Book flight for AA credit", "Check in for jetblue flight",
        "Cancel Frenchbee flight", "make sure dad pays you back for united flight",
        "Check-in Reminder for your flight to Athens Athens (ATH)",
    ])
    def test_rejects_reminders_and_todos(self, summary):
        segs, rej = PC.parse_events([ev(summary, None, None, event_type="DEFAULT")])
        assert segs == []
        assert rej

    def test_chains_origin_from_previous_landing(self):
        segs, _ = PC.parse_events([
            ev("Flight to Tokyo (JL 3)", "New York JFK", start="2027-01-09T00:40:00-05:00",
               end="2027-01-09T14:40:00-05:00", eid="a"),
            ev("Flight to Cebu (UA 32)", None, start="2027-01-17T03:50:00-05:00",
               end="2027-01-17T09:00:00-05:00", eid="b"),
        ])
        chained = PC.chain_origins(segs)
        leg = [s for s in chained if s.destination == "CEB"][0]
        assert leg.origin is not None
        assert "chained-origin" in (leg.dest_confidence or "")


class TestCorrectnessRules:
    def _rec(self, **kw):
        base = {"date": "2027-01-07", "origin": "SFO", "destination": "MNL",
                "airline": "UA", "flight_number": "809", "status": "confirmed",
                "distance_km": 11228.6, "duration_h": 14.0, "year": 2027,
                "upcoming": True, "is_self": None}
        base.update(kw)
        return base

    def test_override_marks_a_booking_made_for_family(self):
        recs = B.apply_overrides([self._rec()])
        assert recs[0]["is_self"] is False
        assert recs[0]["booked_for"]

    def test_headline_excludes_other_peoples_bookings(self):
        mine = self._rec(origin="JFK", destination="HND", airline="JL",
                         flight_number="3", distance_km=10875.2, upcoming=False)
        theirs = self._rec(upcoming=False, is_self=False)
        s = S.compute([mine, theirs], today=date(2027, 6, 1))
        assert s["headline"]["flights_flown"] == 1
        assert s["data_quality"]["excluded_booked_for_others"] == 1

    def test_headline_excludes_cancelled_segments(self):
        flown = self._rec(upcoming=False)
        cancelled = self._rec(upcoming=False, status="cancelled", flight_number="810")
        s = S.compute([flown, cancelled], today=date(2027, 6, 1))
        assert s["headline"]["flights_flown"] == 1
        assert s["data_quality"]["excluded_cancelled"] == 1

    def test_upcoming_is_not_counted_as_flown(self):
        s = S.compute([self._rec(upcoming=True)], today=date(2026, 8, 29))
        assert s["headline"]["flights_flown"] == 0
        assert s["headline"]["flights_upcoming"] == 1

    def test_reschedule_collapses_to_one_flight(self):
        out = B.drop_rescheduled([
            self._rec(date="2027-02-06"),
            self._rec(date="2027-02-07"),
        ])
        assert len(out) == 1
        assert out[0]["date"] == "2027-02-07"
        assert out[0]["rescheduled_from"] == "2027-02-06"

    def test_distinct_flights_on_the_same_route_are_kept(self):
        out = B.drop_rescheduled([
            self._rec(date="2026-01-05"),
            self._rec(date="2026-06-05"),
        ])
        assert len(out) == 2


class TestFleetInference:
    """Regressions for the bug where a 2014 route snapshot assigned 747-400s to
    carriers that had long since replaced them, and never proposed a 787 or A350."""

    def test_confirmed_type_beats_any_inference(self):
        hit = AC.known_for("VS", "26", "2026-04-14")
        assert hit and hit["type"] == "A350-1000"

    def test_virgin_transatlantic_is_not_a_retired_747(self):
        key, prov = AC.infer_from_fleet("VS", "2026-04-14", 5540)
        assert key == "A350-1000"
        assert prov == "inferred-fleet"

    def test_carrier_gets_the_747_only_while_it_flew_one(self):
        assert AC.infer_from_fleet("VS", "2015-06-01", 5540)[0] != "A350-1000"
        assert AC.infer_from_fleet("UA", "2027-01-07", 11228)[0] != "B747-400"

    def test_long_haul_picks_a_widebody(self):
        for airline, when in [("UA", "2027-01-07"), ("JL", "2027-01-09"), ("AA", "2025-02-06")]:
            key, _ = AC.infer_from_fleet(airline, when, 9000)
            assert AC.reference()[key]["body"] == "wide", (airline, key)

    def test_short_haul_picks_a_narrowbody(self):
        key, _ = AC.infer_from_fleet("WN", "2024-05-01", 900)
        assert AC.reference()[key]["body"] in {"narrow", "regional"}

    def test_role_bands(self):
        assert AC.role_for(6000) == "long"
        assert AC.role_for(3000) == "medium"
        assert AC.role_for(800) == "short"

    def test_unknown_carrier_yields_nothing_rather_than_a_guess(self):
        assert AC.infer_from_fleet("ZZ", "2026-01-01", 6000) == (None, "unknown")


class TestCodeAndPlaceFixes:
    def test_numeric_only_carrier_code_is_rejected(self):
        assert AL._valid_code("11") is False
        assert AL._valid_code("B6") is True
        assert AL.to_iata("11") is None

    def test_florence_resolves_to_italy_not_south_carolina(self):
        assert A.candidates("Florence") == ["FLR"]


class TestOperatorResolution:
    """A marketing flight number says who sold the seat, not who flew the plane.
    Crediting a partner's widebody to the marketing carrier was the bug here."""

    def test_named_codeshare_resolves_to_the_operating_carrier(self):
        op = AC.resolve_operator("DL", "5922", "LHR", "JFK")
        assert op["operator"] == "VS" and op["kind"] == "codeshare"

    def test_codeshare_uses_the_operators_fleet_not_the_marketers(self):
        op = AC.resolve_operator("AA", "8649", "LAX", "MAD")
        assert op["operator"] == "IB"
        key, _ = AC.infer_from_fleet(op["operator"], "2019-06-28", 9385)
        assert key in {"A350-900", "A330-300", "A330-200"}

    def test_regional_band_yields_a_regional_jet_not_a_mainline_narrowbody(self):
        op = AC.resolve_operator("DL", "5439", "GSO", "LGA")
        assert op["kind"] == "regional"
        key, _ = AC.infer_from_fleet(op["operator"], "2026-08-23", 750,
                                     role_override="regional")
        assert AC.reference()[key]["body"] == "regional"

    def test_unnamed_codeshare_is_not_credited_to_the_marketing_carrier(self):
        op = AC.resolve_operator("UA", "8123", "EWR", "FCO")
        assert op["kind"] == "codeshare"
        assert op["operator"] is None
        assert AC.infer_from_fleet(op["operator"], "2024-01-01", 7000) == (None, "unknown")

    def test_mainline_number_is_left_alone(self):
        op = AC.resolve_operator("DL", "78", "JFK", "PRG")
        assert op["kind"] == "mainline" and op["operator"] == "DL"

    def test_partner_carriers_have_fleets_to_draw_on(self):
        for code in ["IB", "NH", "PR", "EK", "AZ", "KL", "SQ", "JL", "VS"]:
            key, _ = AC.infer_from_fleet(code, "2024-06-01", 9000)
            assert key is not None, code

"""Airline name/code resolution, backed by the OpenFlights airline dump."""
from __future__ import annotations

import csv
import re
from functools import lru_cache
from pathlib import Path

REF = Path(__file__).resolve().parents[2] / "data" / "ref"

# Carriers that appear in this archive under colloquial names, plus a few whose
# OpenFlights entries are ambiguous (defunct duplicates sharing a code).
CURATED = {
    "delta": "DL", "delta air lines": "DL", "delta airlines": "DL",
    "united": "UA", "united airlines": "UA",
    "american": "AA", "american airlines": "AA",
    "southwest": "WN", "southwest airlines": "WN",
    "jetblue": "B6", "jetblue airways": "B6",
    "alaska": "AS", "alaska airlines": "AS",
    "spirit": "NK", "frontier": "F9", "allegiant": "G4",
    "hawaiian": "HA", "hawaiian airlines": "HA",
    "sun country": "SY", "breeze": "MX",
    "lufthansa": "LH", "swiss": "LX", "austrian": "OS", "austrian airlines": "OS",
    "brussels": "SN", "eurowings": "EW", "air dolomiti": "EN",
    "british airways": "BA", "virgin atlantic": "VS", "aer lingus": "EI",
    "air france": "AF", "klm": "KL", "iberia": "IB", "vueling": "VY",
    "ryanair": "FR", "ryan air": "FR", "easyjet": "U2", "wizz": "W6",
    "tap": "TP", "tap air portugal": "TP", "tap portugal": "TP",
    "finnair": "AY", "sas": "SK", "norwegian": "DY",
    "turkish": "TK", "turkish airlines": "TK",
    "emirates": "EK", "qatar": "QR", "qatar airways": "QR", "etihad": "EY",
    "singapore": "SQ", "singapore airlines": "SQ",
    "cathay": "CX", "cathay pacific": "CX",
    "japan airlines": "JL", "jal": "JL", "ana": "NH", "all nippon": "NH",
    "korean air": "KE", "korean": "KE", "asiana": "OZ",
    "philippine airlines": "PR", "pal": "PR",
    "cebu pacific": "5J", "cebgo": "DG", "jetstar": "3K", "jetstar asia": "3K",
    "airasia": "AK", "air asia": "AK", "scoot": "TR",
    "avianca": "AV", "copa": "CM", "latam": "LA", "aeromexico": "AM",
    "royal air maroc": "AT", "air canada": "AC", "westjet": "WS",
    "air europa": "UX", "condor": "DE", "aegean": "A3", "frenchbee": "BF",
    "french bee": "BF", "level": "LV", "norse": "N0",
}

STOP = {
    "PDF", "USD", "EUR", "GBP", "PHP", "APP", "FAA", "TSA", "DOT", "ETA",
    "MAX", "NEW", "THE", "AND", "FOR", "YOU", "NOT", "ALL", "VIA", "NON",
    "TRA", "SUN", "TAX", "CAR", "GMT", "UTC", "EST", "PST", "CST", "MST",
    "EDT", "PDT", "CDT", "MDT", "MON", "TUE", "WED", "THU", "FRI", "SAT",
    "JAN", "FEB", "MAR", "APR", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC",
    "ONE", "TWO", "TBD", "N/A", "PNR", "SEE", "GET", "NOW", "OUR", "OUT",
    "HOW", "WHY", "WHO", "ITS", "CAN", "MAY", "WAS", "ARE", "HAS", "HAD",
}


@lru_cache(maxsize=1)
def _openflights() -> dict[str, str]:
    """Normalised airline name -> IATA code (active carriers preferred)."""
    path = REF / "openflights_airlines.dat"
    out: dict[str, str] = {}
    if not path.exists():
        return out
    with path.open(encoding="utf-8", errors="replace") as fh:
        for row in csv.reader(fh):
            if len(row) < 8:
                continue
            name, iata, active = row[1].strip(), row[3].strip(), row[7].strip()
            if len(iata) != 2 or iata in {"-", "\\N"} or not name:
                continue
            key = name.lower()
            if key not in out or active == "Y":
                out[key] = iata.upper()
    return out


def _valid_code(code: str) -> bool:
    """A real IATA carrier code is two characters with at least one letter."""
    return len(code) == 2 and any(c.isalpha() for c in code)


def to_iata(name: str | None) -> str | None:
    if not name:
        return None
    n = re.sub(r"\s+", " ", name.strip().lower())
    n = re.sub(r"\b(air ?lines?|airways|air)\b\s*$", "", n).strip() or n
    raw = name.strip()
    if len(raw) == 2 and raw.isupper():
        return raw if _valid_code(raw) else None
    for key in (n, n + " airlines", n + " airways"):
        if key in CURATED:
            return CURATED[key]
    return _openflights().get(n)


@lru_cache(maxsize=1)
def name_for(code: str | None = None) -> dict[str, str]:
    """IATA code -> display name, curated entries winning over the dump."""
    rev: dict[str, str] = {}
    for nm, c in _openflights().items():
        rev.setdefault(c, nm.title())
    nice = {
        "DL": "Delta Air Lines", "UA": "United Airlines", "AA": "American Airlines",
        "WN": "Southwest Airlines", "B6": "JetBlue Airways", "AS": "Alaska Airlines",
        "NK": "Spirit Airlines", "F9": "Frontier Airlines", "HA": "Hawaiian Airlines",
        "LH": "Lufthansa", "OS": "Austrian Airlines", "LX": "SWISS", "SN": "Brussels Airlines",
        "BA": "British Airways", "VS": "Virgin Atlantic", "EI": "Aer Lingus",
        "AF": "Air France", "KL": "KLM", "IB": "Iberia", "VY": "Vueling",
        "FR": "Ryanair", "U2": "easyJet", "W6": "Wizz Air", "TP": "TAP Air Portugal",
        "AY": "Finnair", "SK": "SAS", "TK": "Turkish Airlines", "EK": "Emirates",
        "QR": "Qatar Airways", "SQ": "Singapore Airlines", "CX": "Cathay Pacific",
        "JL": "Japan Airlines", "NH": "ANA", "KE": "Korean Air", "OZ": "Asiana Airlines",
        "PR": "Philippine Airlines", "5J": "Cebu Pacific", "DG": "Cebgo",
        "3K": "Jetstar Asia", "AK": "AirAsia", "TR": "Scoot", "AV": "Avianca",
        "CM": "Copa Airlines", "LA": "LATAM", "AM": "Aeroméxico", "AT": "Royal Air Maroc",
        "AC": "Air Canada", "EN": "Air Dolomiti", "A3": "Aegean Airlines",
        "EW": "Eurowings", "UX": "Air Europa", "BF": "French Bee", "MX": "Breeze Airways",
    }
    rev.update(nice)
    return rev

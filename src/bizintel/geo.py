"""Places and approximate distances (T-13).

No geocoding service: `places.json` in this package lists Swiss towns, cross-border towns
around Basel, Geneva and Konstanz, and the foreign sites that come up for Swiss pharma, with
town-centre coordinates. Distances are straight lines between town centres, rounded, and always
shown as approximate ("approx. 75 km" / "ca. 75 km"). A place that is not listed gets no
distance; it is reported, never guessed.
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from functools import cache
from importlib import resources
from typing import Any

from bizintel.verify import fold

PLACES_FILE = "places.json"
DEFAULT_RADIUS_KM = 10
APPROX = {"en": "approx.", "de": "ca.", "fr": "env."}


@dataclass(frozen=True)
class Place:
    name: str
    country: str
    lat: float
    lon: float


@cache
def _index() -> dict[str, Place]:
    raw = json.loads(resources.files("bizintel").joinpath(PLACES_FILE).read_text("utf-8"))
    index: dict[str, Place] = {}
    for p in raw["places"]:
        place = Place(p["name"], p["country"], p["lat"], p["lon"])
        for name in [p["name"], *p.get("aliases", [])]:
            index[_key(name)] = place
    return index


def _key(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", fold(name)).strip()


def lookup(name: str) -> Place | None:
    """The listed place a location string refers to: the whole string, then without the part
    in brackets, then each part ("Basel (Konzern)" → Basel, "Zürich-Altstetten" → Zürich)."""
    index = _index()
    if not name or not name.strip():
        return None
    outside = re.sub(r"\(.*?\)", " ", name)
    candidates = [name, outside, *re.split(r"[,/;()]|\s[-–]\s|-", name)]
    for cand in candidates:
        hit = index.get(_key(cand))
        if hit:
            return hit
    return None


def distance_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance (haversine)."""
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def rounded_km(km: float) -> int:
    """Rounded for display: whole km below 50 km, else to 5 km (never below 1)."""
    if km < 50:
        return max(1, round(km))
    return int(5 * round(km / 5))


def approx_label(km: float, lang: str = "en") -> str:
    return f"{APPROX.get(lang, APPROX['en'])} {rounded_km(km)} km"


def resolve_target(target: dict[str, Any]) -> dict[str, Any]:
    """The target region with coordinates: its own, else from the place list."""
    out = dict(target)
    out["radius_km"] = out.get("radius_km") or DEFAULT_RADIUS_KM
    if out.get("lat") is None or out.get("lon") is None:
        hit = lookup(out.get("name") or "")
        if hit:
            out.update(lat=hit.lat, lon=hit.lon, coords_from="places")
        else:
            out.update(lat=None, lon=None, coords_from=None)
    else:
        out.setdefault("coords_from", out.get("origin") or "config")
    return out


def locate(name: str, target: dict[str, Any]) -> dict[str, Any]:
    """A location string measured against the target: place, country, distance, in radius."""
    hit = lookup(name)
    if hit is None:
        return {"place": name, "known": False}
    info: dict[str, Any] = {
        "place": name,
        "known": True,
        "listed": hit.name,
        "country": hit.country,
    }
    if target.get("lat") is not None and target.get("lon") is not None:
        km = distance_km(target["lat"], target["lon"], hit.lat, hit.lon)
        info.update(
            distance_km=round(km, 1),
            approx_km=rounded_km(km),
            within_radius=km <= target["radius_km"],
        )
    return info


def all_names(place: str) -> list[str]:
    """The listed name and aliases of a place (empty if not listed)."""
    hit = lookup(place)
    if hit is None:
        return []
    return [n for n, p in _names().items() if p == hit.name]


@cache
def _names() -> dict[str, str]:
    raw = json.loads(resources.files("bizintel").joinpath(PLACES_FILE).read_text("utf-8"))
    return {n: p["name"] for p in raw["places"] for n in [p["name"], *p.get("aliases", [])]}

"""Turn-by-turn walking directions in plain English.

OSRM returns each step as a maneuver (type + modifier) plus a street name, but no
text. This module writes the sentence, merges the many tiny "the path changes name"
steps that foot routes produce, and makes a simple compass instruction when only a
straight-line estimate is available.
"""
from __future__ import annotations

import math

from .geo import haversine_m
from .models import Step

COMPASS = ("north", "northeast", "east", "southeast", "south", "southwest", "west", "northwest")

# Steps shorter than this that only continue (no real turn) are folded into the previous one.
MERGE_BELOW_M = 40


def compass(bearing: float) -> str:
    """0 = north, 90 = east -> "north", "east", ..."""
    return COMPASS[int(((bearing % 360) + 22.5) // 45) % 8]


def bearing_deg(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dl = math.radians(lon2 - lon1)
    x = math.sin(dl) * math.cos(p2)
    y = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    return (math.degrees(math.atan2(x, y)) + 360) % 360


def _onto(street: str) -> str:
    return f" onto {street}" if street else ""


def _on(street: str) -> str:
    return f" on {street}" if street else ""


def _turn(modifier: str) -> str:
    return {
        "left": "Turn left",
        "right": "Turn right",
        "slight left": "Bear left",
        "slight right": "Bear right",
        "sharp left": "Turn sharp left",
        "sharp right": "Turn sharp right",
        "uturn": "Turn around",
        "straight": "Go straight",
    }.get(modifier, "Continue")


def instruction(maneuver: str, modifier: str, street: str, bearing_after: float | None = None,
                exit_no: int | None = None) -> str:
    """One English sentence for an OSRM maneuver."""
    if maneuver == "depart":
        head = f"Head {compass(bearing_after)}" if bearing_after is not None else "Start walking"
        return head + _on(street)
    if maneuver == "arrive":
        side = {"left": " on your left", "right": " on your right"}.get(modifier, "")
        return f"Arrive at the next stop{side}"
    if maneuver in ("roundabout", "rotary", "roundabout turn", "exit roundabout", "exit rotary"):
        if exit_no:
            return f"At the roundabout, take exit {exit_no}{_onto(street)}"
        return "Go around the roundabout" + _onto(street)
    if maneuver == "fork":
        side = "left" if "left" in modifier else "right" if "right" in modifier else ""
        return (f"Keep {side} at the fork" if side else "Continue at the fork") + _onto(street)
    if maneuver == "end of road":
        return f"At the end of the road, {_turn(modifier).lower()}{_onto(street)}"
    if maneuver in ("merge", "on ramp", "off ramp"):
        side = "left" if "left" in modifier else "right" if "right" in modifier else ""
        return (f"Keep {side}" if side else "Continue") + _onto(street)
    if maneuver in ("new name", "continue", "notification", "use lane"):
        if modifier in ("left", "right", "sharp left", "sharp right", "uturn"):
            return _turn(modifier) + _on(street)
        if modifier in ("slight left", "slight right"):
            return _turn(modifier) + _onto(street)
        return "Continue" + (_onto(street) if maneuver == "new name" else _on(street))
    # "turn" and anything unknown
    if modifier == "straight":
        return "Continue straight" + _onto(street)
    return _turn(modifier) + _onto(street)


def _is_soft(step: Step) -> bool:
    """A step that only keeps going the same way (no turn worth reading out)."""
    if step.maneuver in ("depart", "arrive"):
        return False
    if step.maneuver in ("new name", "continue", "notification", "use lane"):
        return step.modifier in ("", "straight", "slight left", "slight right")
    return step.maneuver == "turn" and step.modifier == "straight"


def tidy(steps: list[Step]) -> list[Step]:
    """Fold short no-turn steps, and unnamed "new name" steps, into the step before them."""
    out: list[Step] = []
    for step in steps:
        prev = out[-1] if out else None
        fold = prev is not None and prev.maneuver != "arrive" and _is_soft(step) and (
            step.distance_m < MERGE_BELOW_M or not step.street or step.street == prev.street
        )
        if fold:
            path = prev.path + (step.path[1:] if prev.path and step.path else step.path)
            out[-1] = prev.model_copy(update={"distance_m": prev.distance_m + step.distance_m, "path": path})
        else:
            out.append(step)
    return out


def from_osrm_leg(leg: dict) -> list[Step]:
    """Steps of one OSRM route leg (requested with steps=true, geometries=geojson)."""
    steps = []
    for st in leg.get("steps", []):
        man = st.get("maneuver", {})
        mtype = man.get("type", "turn")
        modifier = man.get("modifier", "") or ""
        street = (st.get("name") or st.get("ref") or "").strip()
        lon, lat = man.get("location", [0, 0])
        path = [[round(la, 6), round(lo, 6)] for lo, la in st.get("geometry", {}).get("coordinates", [])]
        steps.append(Step(
            text=instruction(mtype, modifier, street, man.get("bearing_after"), man.get("exit")),
            maneuver=mtype, modifier=modifier, street=street,
            distance_m=round(st.get("distance", 0)), lat=lat, lon=lon, path=path,
        ))
    return tidy(steps)


def estimate_leg(a: tuple[float, float], b: tuple[float, float], distance_m: float) -> list[Step]:
    """Directions when no street route is available: a compass heading and a distance."""
    heading = compass(bearing_deg(a[0], a[1], b[0], b[1]))
    line = [[a[0], a[1]], [b[0], b[1]]]
    return [
        Step(text=f"Head {heading} toward the next stop (about {round(haversine_m(*a, *b) / 10) * 10:.0f} m as the crow flies)",
             maneuver="depart", distance_m=round(distance_m), lat=a[0], lon=a[1], path=line),
        Step(text="Arrive at the next stop", maneuver="arrive", lat=b[0], lon=b[1], path=[[b[0], b[1]]]),
    ]

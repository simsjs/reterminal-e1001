"""
Car market screen for the bridges service: used Polestar 3 and Volvo EX90 for sale.

Two columns, one per model. Each shows how many are for sale, the lowest price,
how many are under your budget, a picture (yours, or the cheapest car's own
listing photo turned into e-ink), a 30-day trend of the lowest price, and the
cheapest cars with year, trim, colour, miles, where they are and how far away.
Cars first seen in the last two days are marked NEW, and a price cut shows how
much it dropped.

Data comes from the auto.dev Vehicle Listings API (US dealer listings). Its free
plan allows 1,000 calls a month; the screen uses one call per model per refresh
and keeps a count, so it stops calling before the month's allowance runs out.

    GET /cars.json      panel data (what the recipe uses)

Environment:
    CARS_API_KEY            auto.dev API key (free account at https://www.auto.dev)
    CARS_BRIDGE_TOKEN       shared secret LaraPaper must send (optional; listings aren't private)
    CARS_SEARCHES           the models, comma-separated, "Make Model" and optionally ":budget".
                            Default "Polestar 3:45000, Volvo EX90"
    CARS_PACKS              packs a car must have, per model: "Make Model: Pack + Pack", models separated
                            by ";". Default "Polestar 3: Pilot + Plus". A car counts if its trim names every
                            pack, or is a trim that comes with them all (Polestar 3 Launch Edition). Empty = any car
    CARS_DRIVETRAIN         drivetrain per model: "Make Model: AWD", models separated by ";".
                            Default "Volvo EX90: AWD". Empty = any drivetrain
    CARS_FEATURES           equipment a car must have, per model: "Kia EV9: 360 camera". auto.dev doesn't list
                            equipment, so it's judged by trim and model year (see FEATURE_TRIMS)
    CARS_BUDGET_ONLY        "on": show only cars under the model's budget, instead of highlighting them (default off)
    CARS_SHEET_ONLY         "on": with a title sheet, look up only the sheet's cars and skip the general search,
                            which saves one auto.dev call per model per refresh (default off)
    CARS_ACCIDENTS          "none" (default): only cars whose history reports no accidents (cars with no
                            history are left out); "unknown-ok": leave out only cars with a reported
                            accident; "any": no accident check
    CARS_TITLE_SHEET        the Google Sheet of cars with a checked clean title (its ID or link), kept by the
                            Polestar 3 and EX90 watches. When set, the screen shows only cars whose VIN is on it.
                            The sheet must be viewable by anyone with the link (the bridge reads it as CSV)
    CARS_TITLE_TABS         which tab holds which model, default "polestar-3=Polestar 3; volvo-ex90=EX90"
    CARS_SHEET_FALLBACK     "on" (default): a clean-title car auto.dev doesn't list is shown from the sheet's own
                            details, if a watch re-checked its listing within CARS_SHEET_MAX_AGE_DAYS (default 4)
    CARS_CONDITION          used (default, includes certified), cpo (certified only) or all
    CARS_MIN_PRICE          ignore listings priced below this, default 15000 (placeholder prices)
    CARS_ZIP, CARS_DISTANCE search near a ZIP within this many miles; empty = all of the US (default)
    CARS_HOME_ZIP           where "mi away" is measured from, default 22042. Distances run from ZIP
                            centre to ZIP centre (zips.csv, Census Bureau), since auto.dev's map
                            position is sometimes missing (0, 0)
    CARS_HOME_LAT/LON       used instead when CARS_HOME_ZIP isn't a known ZIP; default WEATHER_LAT/LON
    CARS_REFRESH_MINUTES    default 240 (minimum 60). Each refresh uses one call per model, plus one more per
                            model to look up clean-title cars by VIN that weren't among the cheapest 20:
                            at most 4 calls x 6 a day = ~720 a month
    CARS_MONTHLY_CALLS      stop calling auto.dev after this many calls in a month, default 900
    CARS_NEW_HOURS          a car counts as NEW for this long after it first shows up, default 48
    CARS_STUDIO             "on" (default): download each model's official studio side view once and use it
                            as the column's picture (Polestar only; Volvo's servers refuse the bridge)
    CARS_PICTURES           other studio pictures to try, e.g. "volvo-ex90=https://...png"; several URLs for
                            one model are separated by "|" and the widest side view wins; models by ";"
    CARS_PHOTOS             "on" (default): with neither of those, use the cheapest car's listing photo
    CARS_IMAGES_DIR         your own pictures, default /app/images/cars (cars/images on the Pi,
                            out of git), named after the model, e.g. polestar-3.png, volvo-ex90.jpg
    CARS_DEMO               "1" to serve made-up listings without the API
    TZ                      IANA time zone, default America/New_York
"""

from __future__ import annotations

import asyncio
import base64
import io
import json
import logging
import math
import os
import random
import re
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import httpx
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from common import check_token, flag, page_info, refresh_forever, setting

# This file can run as more than one page. suvs.py loads it a second time with its own PANEL
# (name, settings prefix and defaults); on its own it's the Polestar 3 / EX90 "cars" page.
PANEL: dict[str, Any] = globals().get("PANEL") or {}
NAME = PANEL.get("name", "cars")
PREFIX = PANEL.get("prefix", "CARS")
DEFAULTS = {
    "SEARCHES": "Polestar 3:45000, Volvo EX90", "PACKS": "Polestar 3: Pilot + Plus", "DRIVETRAIN": "Volvo EX90: AWD",
    "TITLE_TABS": "polestar-3=Polestar 3; volvo-ex90=EX90", "DATA_DIR": "/data/cars", "REFRESH_MINUTES": "240",
    "MONTHLY_CALLS": "900",
} | PANEL.get("defaults", {})
# Settings each page has for itself; any other setting a second page leaves unset falls back to CARS_<NAME>.
OWN = {"SEARCHES", "PACKS", "DRIVETRAIN", "FEATURES", "BUDGET_ONLY", "SHEET_ONLY", "TITLE_TABS", "PICTURES",
       "DATA_DIR", "REFRESH_MINUTES", "MONTHLY_CALLS", "DEMO"}
log = logging.getLogger(NAME)


def cfg(name: str, default: str = "") -> str:
    """<PREFIX>_<name>, else (for a second page) CARS_<name>, else this page's default."""
    v = os.getenv(f"{PREFIX}_{name}")
    if v is None and PREFIX != "CARS" and name not in OWN:
        v = os.getenv(f"CARS_{name}")
    return v if v is not None else DEFAULTS.get(name, default)

TZ = ZoneInfo(os.getenv("TZ") or "America/New_York")
API_KEY = cfg("API_KEY").strip()
BRIDGE_TOKEN = cfg("BRIDGE_TOKEN")
REFRESH_MINUTES = max(60, int(cfg("REFRESH_MINUTES") or 240))
MONTHLY_CALLS = int(cfg("MONTHLY_CALLS") or 900)
CONDITION = (cfg("CONDITION", "used") or "used").strip().lower()
MIN_PRICE = int(cfg("MIN_PRICE", "15000") or 15000)
ZIP = cfg("ZIP").strip()
DISTANCE = cfg("DISTANCE").strip()
NEW_HOURS = int(cfg("NEW_HOURS", "48") or 48)
PHOTOS = (cfg("PHOTOS", "on") or "on").strip().lower() in ("1", "on", "true", "yes")
STUDIO = (cfg("STUDIO", "on") or "on").strip().lower() in ("1", "on", "true", "yes")
IMAGES_DIR = Path(cfg("IMAGES_DIR", "/app/images/cars"))
DATA_DIR = Path(cfg("DATA_DIR"))
DEMO = cfg("DEMO", "0").strip().lower() in ("1", "true", "yes", "on")
ACCIDENTS = (cfg("ACCIDENTS", "none") or "none").strip().lower()
SHEET_FALLBACK = (cfg("SHEET_FALLBACK", "on") or "on").strip().lower() in ("1", "on", "true", "yes")
SHEET_MAX_AGE = int(cfg("SHEET_MAX_AGE_DAYS", "4") or 4)
BUDGET_ONLY = cfg("BUDGET_ONLY", "off").strip().lower() in ("1", "on", "true", "yes")
SHEET_ONLY = cfg("SHEET_ONLY", "off").strip().lower() in ("1", "on", "true", "yes")
_sheet = cfg("TITLE_SHEET").strip()
_m = re.search(r"/d/([A-Za-z0-9_-]{20,})", _sheet)
TITLE_SHEET = _m.group(1) if _m else _sheet
TITLE_TABS = {k.strip().lower(): v.strip() for k, _, v in
              (part.partition("=") for part in (cfg("TITLE_TABS")).split(";"))
              if k.strip() and v.strip()}
# auto.dev's free plan: 1,000 calls a month for the whole account, shared by every car page.
ACCOUNT_CALLS = int(os.getenv("AUTODEV_MONTHLY_CALLS") or 950)
CALLS_FILE = Path(os.getenv("AUTODEV_CALLS_FILE") or "/data/cars/api-calls.json")


def _shared_calls(month: str) -> dict[str, int]:
    try:
        d = json.loads(CALLS_FILE.read_text())
        return {k: int(v) for k, v in d.get("calls", {}).items()} if d.get("month") == month else {}
    except Exception:
        return {}


def _save_shared_calls(month: str, calls: dict[str, int]) -> None:
    try:
        CALLS_FILE.parent.mkdir(parents=True, exist_ok=True)
        CALLS_FILE.write_text(json.dumps({"month": month, "calls": calls}))
    except Exception as err:
        log.warning("Could not save the shared auto.dev call count: %s", err)


VIN_RE = re.compile(r"\b[A-HJ-NPR-Z0-9]{17}\b")


def _float(v: str) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _load_zips(path: Path) -> dict[str, tuple[float, float]]:
    """zips.csv: "zip,lat,lon" for every US ZIP code area, from the Census Bureau Gazetteer."""
    out: dict[str, tuple[float, float]] = {}
    try:
        for line in path.read_text().splitlines():
            if line and not line.startswith("#"):
                z, lat, lon = line.split(",")
                out[z] = (float(lat), float(lon))
    except Exception as err:
        log.warning("Could not read %s (%s); distances use the listings' own map positions", path, err)
    return out


ZIPS = _load_zips(Path(__file__).with_name("zips.csv"))


def zip_point(z: Any) -> tuple[float, float] | None:
    """A ZIP's centre (lat, lon); a ZIP missing from the table (PO boxes, new ones) takes its
    nearest neighbour in the same area, e.g. 22040 -> 22041."""
    z = str(z or "").strip()[:5]
    if not re.fullmatch(r"\d{5}", z) or not ZIPS:
        return None
    if z in ZIPS:
        return ZIPS[z]
    near = [k for k in ZIPS if k[:3] == z[:3]]
    return ZIPS[min(near, key=lambda k: abs(int(k) - int(z)))] if near else None


HOME_ZIP = cfg("HOME_ZIP", "22042").strip()
HOME = zip_point(HOME_ZIP) or (_float(cfg("HOME_LAT") or os.getenv("WEATHER_LAT", "")),
                               _float(cfg("HOME_LON") or os.getenv("WEATHER_LON", "")))

API = "https://api.auto.dev/listings"
PAGE = 20           # the free plan's largest page
ROWS = 3            # cars listed per column (big enough to read across the kitchen)
TREND_DAYS = 30
PHOTO_W, PHOTO_H = 164, 96   # inside the 2 px border of the 168 x 100 box
DROP_DAYS = 7       # how long a price cut stays marked


# ── Settings: which models ──
def parse_searches(raw: str) -> list[dict[str, Any]]:
    """"Polestar 3:45000, Volvo EX90" -> [{make, model, budget, key, label}, ...] (at most 2)."""
    out = []
    for part in raw.split(","):
        part = part.strip()
        if not part:
            continue
        name, _, budget = part.partition(":")
        make, _, model = name.strip().partition(" ")
        if not model:
            log.warning("CARS_SEARCHES: %r needs a make and a model, e.g. 'Volvo EX90'", part)
            continue
        digits = re.sub(r"[^\d]", "", budget)
        out.append({
            "make": make.strip(), "model": model.strip(),
            "budget": int(digits) if digits else None,
            "key": re.sub(r"[^a-z0-9]+", "-", f"{make} {model}".lower()).strip("-"),
            "label": f"{make.strip()} {model.strip()}",
        })
    if len(out) > 2:
        log.warning("CARS_SEARCHES: the screen has room for two models; using the first two")
    return out[:2]


SEARCHES = parse_searches(cfg("SEARCHES"))

# Trims that come with every pack, so they qualify without naming them (Polestar 3 Launch
# Editions have the Pilot and Plus packs as standard).
FULLY_LOADED = {"polestar-3": ("launch edition",)}


def parse_packs(raw: str) -> dict[str, list[str]]:
    """"Polestar 3: Pilot + Plus; Volvo EX90: Ultra" -> {"polestar-3": ["pilot", "plus"], ...}."""
    out: dict[str, list[str]] = {}
    for part in raw.split(";"):
        name, _, packs = part.partition(":")
        key = re.sub(r"[^a-z0-9]+", "-", name.strip().lower()).strip("-")
        names = [p.strip().lower() for p in packs.split("+") if p.strip()]
        if key and names:
            out[key] = names
    return out


PACKS = parse_packs(cfg("PACKS"))
DRIVETRAINS = {k: v[0].upper() for k, v in parse_packs(cfg("DRIVETRAIN")).items()}
FEATURES = parse_packs(cfg("FEATURES"))
# Which trims come with a feature as standard, by first model year of each rule. Sources: Kia's 2024 EV9
# feature list; Kelley Blue Book's 2025 and 2026 EV9 and 2026 Ioniq 9 specs. The EV9 Wind gained the
# 360 camera (Surround View Monitor) for 2026; the Ioniq 9 S and SE don't have it.
FEATURE_TRIMS: dict[tuple[str, str], list[tuple[int, tuple[str, ...]]]] = {
    ("kia-ev9", "360 camera"): [(2024, ("land", "gt line", "gt")), (2026, ("wind", "land", "gt line", "gt"))],
    ("hyundai-ioniq-9", "360 camera"): [(2025, ("sel", "limited", "calligraphy"))],
}
for _s in SEARCHES:
    _s["features"] = FEATURES.get(_s["key"], [])
    for _f in _s["features"]:
        if (_s["key"], _f) not in FEATURE_TRIMS:
            log.warning("%s_FEATURES: don't know which %s trims have %r; ignoring it", PREFIX, _s["label"], _f)
    _s["features"] = [f for f in _s["features"] if (_s["key"], f) in FEATURE_TRIMS]
    _s["packs"] = PACKS.get(_s["key"], [])
    _s["drivetrain"] = DRIVETRAINS.get(_s["key"], "")


def has_features(trim: str, year: Any, s: dict[str, Any]) -> bool:
    """Does this trim, in this model year, come with every feature the model needs? An unknown
    year is judged by the oldest rule."""
    t = re.sub(r"[-_]", " ", (trim or "").lower())
    try:
        y = int(year)
    except (TypeError, ValueError):
        y = 0
    for f in s.get("features", []):
        rules = FEATURE_TRIMS[(s["key"], f)]
        trims = next((names for start, names in reversed(rules) if y >= start), rules[0][1])
        if not any(re.search(rf"\b{re.escape(n)}\b", t) for n in trims):
            return False
    return True


def has_packs(trim: str, s: dict[str, Any]) -> bool:
    """Does a trim name say the car has every pack this model needs?"""
    t = (trim or "").lower()
    if not s.get("packs"):
        return True
    if any(f in t for f in FULLY_LOADED.get(s["key"], ())):
        return True
    return all(re.search(rf"\b{re.escape(p)}\b", t) for p in s["packs"])


# auto.dev's listings carry no title history, so the only sign of a branded title is the
# dealer saying so in the listing's trim or page address.
BRANDED = re.compile(r"salvage|rebuil|reconstruct|branded|flood|lemon|buy-?back|hail|theft[- ]recover|junk", re.I)


def branded(item: dict[str, Any]) -> bool:
    text = " ".join(str(_get(item, f) or "") for f in ("vehicle.trim", "vehicle.series", "retailListing.vdp"))
    return bool(BRANDED.search(text))


# ── Formatting ──
def _money(n: float | int | None) -> str:
    return f"${n:,.0f}" if n else "–"


def _short_money(n: float | int) -> str:
    """$1,500 -> "$1.5k", $800 -> "$800"."""
    if n >= 1000:
        s = f"{n / 1000:.1f}".rstrip("0").rstrip(".")
        return f"${s}k"
    return f"${n:,.0f}"


def _clock(t: datetime) -> str:
    return t.strftime("%I:%M %p").lstrip("0")


def _miles_away(lon: float | None, lat: float | None) -> int | None:
    if None in (lon, lat) or None in HOME or (not lon and not lat):
        return None
    hlat, hlon = HOME
    p1, p2 = math.radians(hlat), math.radians(lat)
    dp, dl = p2 - p1, math.radians(lon - hlon)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return round(3958.8 * 2 * math.asin(math.sqrt(a)))


def _get(d: dict[str, Any], *paths: str) -> Any:
    """The first non-empty value among dotted paths, e.g. _get(x, "retailListing.miles", "vehicle.mileage")."""
    for path in paths:
        cur: Any = d
        for part in path.split("."):
            cur = cur.get(part) if isinstance(cur, dict) else None
            if cur is None:
                break
        if cur not in (None, "", 0):
            return cur
    return None


def _trim(raw: str | None, model: str) -> str:
    """Tidy a trim for a narrow column: drop the model name and drivetrain words that repeat on every car."""
    if not raw:
        return ""
    t = re.sub(rf"\b{re.escape(model)}\b", "", raw, flags=re.I)
    t = re.sub(r"\b(AWD|4dr|SUV|Sport Utility|Utility|Long Range)\b", "", t, flags=re.I)
    t = re.sub(r"\bEdition\b", "Ed.", t, flags=re.I)   # "Launch Edition" -> "Launch Ed." to fit the big type
    t = re.sub(r"\s{2,}", " ", t).strip(" -·,")
    # "dual motor performance" -> "Dual Motor Performance"; keep codes like "B5" or "PHEV" as they are.
    return " ".join(w if w.isupper() or w[1:] != w[1:].lower() or any(ch.isdigit() for ch in w) else w.capitalize() for w in t.split())


COLOURS = ("black", "white", "silver", "grey", "gray", "blue", "red", "green", "snow", "space", "thunder",
           "magnesium", "midnight", "storm", "jupiter", "jade", "onyx", "crystal", "denim", "vapour", "sand", "mulberry")


def _colour(raw: str | None) -> str:
    """"Snow Metallic" -> "Snow", "Crystal White Metallic" -> "Crystal White"."""
    if not raw:
        return ""
    words = [w for w in re.split(r"\s+", raw.strip()) if w.lower() not in ("metallic", "pearl", "paint", "exterior")]
    return " ".join(words[:2]).title()


# ── Listings ──
def _where(item: dict[str, Any], lon: Any, lat: Any) -> tuple[Any, Any]:
    """The listing's (lon, lat): its ZIP's centre, else auto.dev's map position."""
    pt = zip_point(_get(item, "retailListing.zip"))
    return (pt[1], pt[0]) if pt else (lon, lat)


def reject_reason(item: dict[str, Any], s: dict[str, Any], trusted: bool = False) -> str | None:
    """Why a listing can't go on the screen, or None if it can. "Trusted" listings are the clean-title
    sheet's cars, which the price watches already checked: for those a missing accident history or
    a trim name that doesn't spell out the packs isn't held against them, only a reported problem is."""
    vin = _get(item, "vehicle.vin", "vin")
    price = _get(item, "retailListing.price")
    if not vin or not price:
        return "no price"
    if price < MIN_PRICE:
        return "price below CARS_MIN_PRICE"
    if branded(item):
        return "branded title"
    hist = item.get("history") if isinstance(item.get("history"), dict) else {}
    crashes = hist.get("accidentCount")
    if trusted:
        if ACCIDENTS != "any" and (crashes or hist.get("accidents")):
            return "accident reported"
    else:
        if ACCIDENTS == "none" and crashes != 0:
            return "accident reported or no accident history"
        if ACCIDENTS == "unknown-ok" and (crashes or hist.get("accidents")):
            return "accident reported"
    drive = str(_get(item, "vehicle.drivetrain") or "").upper()
    if s.get("drivetrain") and drive != s["drivetrain"] and not (trusted and not drive):
        return f"drivetrain {drive or 'not listed'}"
    if not trusted and not has_packs(" ".join(str(_get(item, f) or "") for f in ("vehicle.trim", "vehicle.series", "retailListing.vdp")).replace("-", " "), s):
        return "trim doesn't show the packs"
    if not trusted and not has_features(" ".join(str(_get(item, f) or "") for f in ("vehicle.trim", "vehicle.series", "vehicle.style")),
                                        _get(item, "vehicle.year"), s):
        return "trim without " + " + ".join(s["features"])
    return None


def normalise(item: dict[str, Any], s: dict[str, Any], trusted: bool = False) -> dict[str, Any] | None:
    """One auto.dev listing -> the fields the screen uses, or None if it isn't a usable listing."""
    if reject_reason(item, s, trusted):
        return None
    vin = _get(item, "vehicle.vin", "vin")
    price = _get(item, "retailListing.price")
    loc = item.get("location") if isinstance(item.get("location"), list) else [None, None]
    lon, lat = (loc + [None, None])[:2]
    city, state = _get(item, "retailListing.city") or "", _get(item, "retailListing.state") or ""
    return {
        "vin": str(vin).upper(),
        "price": int(price),
        "year": _get(item, "vehicle.year"),
        "trim": _trim(_get(item, "vehicle.trim", "vehicle.style"), s["model"]),
        "colour": _colour(_get(item, "vehicle.exteriorColor", "retailListing.exteriorColor", "vehicle.color")),
        "miles": _get(item, "retailListing.miles", "retailListing.mileage", "vehicle.mileage", "vehicle.miles"),
        "cpo": bool(_get(item, "retailListing.cpo")),
        "place": ", ".join(p for p in (str(city).title(), state) if p),
        "away": _miles_away(*_where(item, lon, lat)),
        "dealer": _get(item, "retailListing.dealer") or "",
        "photo_url": _get(item, "retailListing.primaryImage"),
        "listed": str(_get(item, "createdAt") or "")[:10] or None,   # the day the dealer listed it
    }


class Memory:
    """What the screen remembers between refreshes, in /data/cars/state.json:
    each car's first-seen time and price history, the lowest price each day, and
    this month's API calls."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.data: dict[str, Any] = {"month": "", "calls": 0, "cars": {}, "lows": {}}
        try:
            self.data.update(json.loads(path.read_text()))
        except FileNotFoundError:
            pass
        except Exception as err:
            log.warning("Could not read %s (%s); starting fresh", path, err)

    def save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.data))
            tmp.replace(self.path)
        except Exception as err:
            log.warning("Could not save %s: %s", self.path, err)

    # API allowance
    def calls_left(self, now: datetime) -> int:
        """Calls this page may still make this month: within its own limit, and within the
        account's free allowance, which every car page shares (AUTODEV_MONTHLY_CALLS)."""
        month = now.strftime("%Y-%m")
        if self.data.get("month") != month:
            self.data["month"], self.data["calls"] = month, 0
        own = int(self.data.get("calls", 0))
        shared = _shared_calls(month)
        if shared.get(NAME) != own:          # keep this page's count in the shared file
            shared[NAME] = own
            _save_shared_calls(month, shared)
        return min(MONTHLY_CALLS - own, ACCOUNT_CALLS - sum(shared.values()))

    def count_call(self) -> None:
        month = datetime.now(TZ).strftime("%Y-%m")
        if self.data.get("month") != month:
            self.data["month"], self.data["calls"] = month, 0
        self.data["calls"] = int(self.data.get("calls", 0)) + 1
        shared = _shared_calls(month)
        shared[NAME] = int(self.data["calls"])
        _save_shared_calls(month, shared)

    def reset_if_changed(self, key: str, signature: str) -> None:
        """Forget a model's cars and daily lows when what counts as a match changes,
        so cars that newly qualify aren't all marked NEW and the trend isn't mixed.
        The trend's earlier days are then rebuilt by backfill_lows."""
        sigs = self.data.setdefault("filters", {})
        if sigs.get(key) != signature:
            if key in sigs or self.data["cars"].get(key):
                log.info("%s: the search changed; starting its NEW marks and trend afresh", key)
            self.data["cars"].pop(key, None)
            self.data["lows"].pop(key, None)
            sigs[key] = signature

    # Cars: NEW and price cuts
    def note(self, key: str, cars: list[dict[str, Any]], now: datetime) -> None:
        store = self.data["cars"].setdefault(key, {})
        first_run = not store
        ts = now.isoformat()
        for c in cars:
            seen = store.get(c["vin"])
            if not seen:
                # On the very first refresh everything is "new"; mark none of it.
                seen = store[c["vin"]] = {"first": "" if first_run else ts, "price": c["price"]}
            elif c["price"] < seen["price"]:
                seen.update(was=seen["price"], cut_at=ts, price=c["price"])
            elif c["price"] > seen["price"]:
                seen.update(price=c["price"], was=None, cut_at=None)
            seen["last"] = ts
            first = datetime.fromisoformat(seen["first"]) if seen.get("first") else None
            c["new"] = bool(first and now - first < timedelta(hours=NEW_HOURS))
            cut_at = datetime.fromisoformat(seen["cut_at"]) if seen.get("cut_at") else None
            c["cut"] = _short_money(seen["was"] - c["price"]) if cut_at and seen.get("was") and now - cut_at < timedelta(days=DROP_DAYS) else ""
        # Forget cars not seen for 60 days.
        cutoff = now - timedelta(days=60)
        for vin in [v for v, s in store.items() if s.get("last") and datetime.fromisoformat(s["last"]) < cutoff]:
            del store[vin]

    def note_low(self, key: str, low: int, now: datetime) -> None:
        lows = self.data["lows"].setdefault(key, {})
        day = now.date().isoformat()
        lows[day] = min(low, lows.get(day, low))
        for d in sorted(lows)[:-90]:
            del lows[d]

    def backfill_lows(self, key: str, signature: str, cars: list[dict[str, Any]], now: datetime) -> int:
        """Fill in the trend's earlier days from the cars that qualify now, once per search: each car counts
        from the day it was listed, at today's price. auto.dev keeps no price history, so this can't see
        cars that sold before today or price changes; days the bridge recorded itself are never replaced.
        Runs on a model's first refresh and again whenever its search changes."""
        done = self.data.setdefault("backfilled", {})
        if done.get(key) == signature:
            return 0
        done[key] = signature
        lows = self.data["lows"].setdefault(key, {})
        today = now.date()
        added = 0
        for back in range(TREND_DAYS - 1, 0, -1):
            day = (today - timedelta(days=back)).isoformat()
            prices = [c["price"] for c in cars if c.get("listed") and c["listed"] <= day]
            if prices and day not in lows:
                lows[day] = min(prices)
                added += 1
        return added

    def trend(self, key: str, now: datetime) -> dict[str, Any] | None:
        """The lowest price per day over the last 30 days as a polyline for the recipe."""
        lows = self.data["lows"].get(key, {})
        start = (now - timedelta(days=TREND_DAYS - 1)).date()
        pts = sorted((datetime.fromisoformat(d).date(), p) for d, p in lows.items() if datetime.fromisoformat(d).date() >= start)
        if len(pts) < 2:
            return {"days": len(pts)}
        W, H, PAD = 196, 52, 4
        lo, hi = min(p for _, p in pts), max(p for _, p in pts)
        span = max(hi - lo, 1)
        def xy(d, p):
            x = PAD + (d - start).days / (TREND_DAYS - 1) * (W - 2 * PAD)
            y = PAD + (hi - p) / span * (H - 2 * PAD) if hi != lo else H / 2
            return f"{x:.1f},{y:.1f}"
        first, last = pts[0][1], pts[-1][1]
        change = last - first
        return {
            "days": len(pts), "w": W, "h": H,
            "points": " ".join(xy(d, p) for d, p in pts),
            "end": xy(*pts[-1]).split(","),
            "hi": _short_money(hi), "lo": _short_money(lo),
            "change": ("▼ " if change < 0 else "▲ " if change > 0 else "") + (_short_money(abs(change)) if change else "No change"),
            "since": f"{pts[0][0]:%b} {pts[0][0].day}",
        }


# ── Pictures ──
# The makers' own studio renders, on transparent backgrounds. Polestar's image server has six angles
# of each car (0-5); the bridge tries them all and keeps the side view (the widest outline). Volvo's
# image servers refuse the bridge (403), so the EX90 has no download: put volvo-ex90.png in cars/images.
_P3 = "https://car-images.polestar.com/359/2025/summary-uncrop/EE/70700/_/RP0000/31/001150/_/_/XPFWHE/1/000179/default/{n}.png?q=80&w=1600"
STUDIO_DEFAULTS: dict[str, list[str]] = {
    "polestar-3": [_P3.format(n=n) for n in range(6)],
}


def _studio_urls(key: str) -> list[str]:
    extra: dict[str, list[str]] = {}
    for part in cfg("PICTURES").split(";"):
        k, _, urls = part.partition("=")
        if k.strip() and urls.strip():
            extra[k.strip().lower()] = [u.strip() for u in urls.split("|") if u.strip()]
    return extra.get(key) or STUDIO_DEFAULTS.get(key, [])


def _outline_box(im: Any) -> tuple[Any, tuple[int, int, int, int] | None]:
    """The picture as RGBA and the box around the car: its opaque pixels, or failing that its non-white ones."""
    from PIL import Image

    im = im.convert("RGBA")
    alpha = im.getchannel("A")
    if alpha.getextrema()[0] < 250:
        # Only the solid car: makers' renders add a soft, half-see-through floor shadow,
        # which would otherwise dither into a dark smudge under the car.
        return im, alpha.point(lambda v: 255 if v > SOLID else 0).getbbox()
    gray = im.convert("L")
    return im, gray.point(lambda v: 255 if v < 245 else 0).getbbox()


def side_view_score(raw: bytes) -> float:
    """How wide the car is for its height. A side view is the widest (about 3:1); front three-quarter
    views are about 2:1, straight-on and top-down views narrower."""
    from PIL import Image

    _, box = _outline_box(Image.open(io.BytesIO(raw)))
    if not box:
        return 0.0
    return (box[2] - box[0]) / max(1, box[3] - box[1])


SOLID = 230   # transparency cut-off: pixels more opaque than this are the car, the rest is shadow


def _already_eink(im: Any, w: int, h: int) -> bool:
    """True for a picture that is already pure black and white and fits the box."""
    if im.width > w or im.height > h:
        return False
    if im.mode == "1":
        return True
    if im.mode not in ("L", "P", "RGB", "RGBA", "LA"):
        return False
    colours = im.convert("L").getcolors(4)
    return bool(colours) and all(v in (0, 255) for _, v in colours)


def eink_cutout(raw: bytes, w: int = PHOTO_W, h: int = PHOTO_H) -> str:
    """A car on a transparent (or white) background: trimmed, fitted whole, dithered, and given a black
    outline so a white or silver car still stands out from the white screen."""
    from PIL import Image, ImageChops, ImageEnhance, ImageFilter, ImageOps

    src = Image.open(io.BytesIO(raw))
    if _already_eink(src, w, h):
        # Already converted (pure black and white, no bigger than the box): use it as it is, centred,
        # since shrinking a dithered picture again turns it to mush.
        canvas = Image.new("1", (w, h), 1)
        canvas.paste(src.convert("1"), ((w - src.width) // 2, (h - src.height) // 2))
        buf = io.BytesIO()
        canvas.save(buf, format="PNG", optimize=True)
        return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()
    im, box = _outline_box(ImageOps.exif_transpose(src))
    if box:
        im = im.crop(box)
    scale = min((w - 16) / im.width, (h - 12) / im.height)
    im = im.resize((max(1, round(im.width * scale)), max(1, round(im.height * scale))), Image.Resampling.LANCZOS)
    mask = im.getchannel("A").point(lambda v: 255 if v > SOLID else 0)
    flat = Image.new("RGBA", im.size, (255, 255, 255, 255))
    flat.alpha_composite(im)
    gray = ImageOps.autocontrast(flat.convert("L"), cutoff=1)
    # Lift the mid-tones so dark paint dithers to a readable grey instead of a solid blob,
    # then sharpen so wheels, lights and windows keep their edges.
    gray = gray.point(lambda v: round(255 * (v / 255) ** 0.6))
    gray = ImageEnhance.Contrast(gray).enhance(1.4)
    gray = gray.filter(ImageFilter.UnsharpMask(1.5, 160, 2))
    body = gray.convert("1").convert("L")                       # Floyd–Steinberg dithering
    body = ImageChops.lighter(body, ImageChops.invert(mask))    # nothing outside the car
    edge = ImageChops.subtract(mask.filter(ImageFilter.MaxFilter(3)), mask)  # a 1 px ring around it
    body = ImageChops.darker(body, ImageChops.invert(edge))
    canvas = Image.new("L", (w, h), 255)
    # Sit the car on the bottom of the box, like the other pictures, with a little room to spare.
    canvas.paste(body, ((w - body.width) // 2, h - body.height - 6 if body.height < h - 8 else (h - body.height) // 2))
    bw = canvas.point(lambda v: 255 if v > 127 else 0).convert("1")
    buf = io.BytesIO()
    bw.save(buf, format="PNG", optimize=True)
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


_studio_failed: dict[str, datetime] = {}


async def studio_picture(client: httpx.AsyncClient | None, key: str) -> str:
    """The model's studio side view as e-ink, downloaded and converted once, then kept in /data/cars/pictures."""
    urls = _studio_urls(key)
    if not (STUDIO and urls):
        return ""
    import hashlib

    tag = hashlib.sha1("\n".join(urls).encode()).hexdigest()[:10]
    path = DATA_DIR / "pictures" / f"{key}-{tag}.txt"
    ck = f"studio:{path}"
    if ck in _photo_cache:
        return _photo_cache[ck]
    if path.exists():
        _photo_cache[ck] = path.read_text()
        return _photo_cache[ck]
    if not client:
        return ""
    failed = _studio_failed.get(key)
    if failed and datetime.now(TZ) - failed < timedelta(hours=12):
        return ""
    best: tuple[float, bytes, str] | None = None
    accept = {"Accept": "image/png,image/webp;q=0.9,image/jpeg;q=0.8,*/*;q=0.5"}
    for url in urls:
        try:
            r = await client.get(url, timeout=30, headers=accept)
            r.raise_for_status()
            score = await asyncio.to_thread(side_view_score, r.content)
            log.info("Studio picture %s: %s (width %.2f x height)", key, url.split("?")[0][-40:], score)
            if not best or score > best[0]:
                best = (score, r.content, url)
        except Exception as err:
            log.info("Studio picture %s: could not use %s (%s)", key, url.split("?")[0][-40:], err)
    if not best or best[0] < 1.6:
        log.warning("No usable studio picture for %s; trying again in 12 hours", key)
        _studio_failed[key] = datetime.now(TZ)
        return ""
    src = await asyncio.to_thread(eink_cutout, best[1])
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        for old in path.parent.glob(f"{key}-*.txt"):
            old.unlink()
        path.write_text(src)
    except Exception as err:
        log.warning("Could not save %s: %s", path, err)
    log.info("Using studio picture for %s: %s", key, best[2].split("?")[0])
    _photo_cache[ck] = src
    return src
_photo_cache: dict[str, str] = {}
IMG_EXTS = (".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp")


def _own_picture(key: str) -> Path | None:
    if not IMAGES_DIR.is_dir():
        return None
    for f in IMAGES_DIR.iterdir():
        if f.is_file() and f.stem.lower() == key and f.suffix.lower() in IMG_EXTS:
            return f
    return None


def eink_photo(raw: bytes, w: int = PHOTO_W, h: int = PHOTO_H, own: bool = False) -> str:
    """Fill a w x h box (cropping the edges) and dither to pure black and white.
    Your own pictures (usually a car on white) are fitted whole instead of cropped."""
    from PIL import Image, ImageEnhance, ImageOps

    im = ImageOps.exif_transpose(Image.open(io.BytesIO(raw))).convert("RGBA")
    flat = Image.new("RGBA", im.size, (255, 255, 255, 255))
    flat.alpha_composite(im)
    gray = flat.convert("L")
    if own:
        bbox = gray.point(lambda v: 255 if v < 245 else 0).getbbox()
        if bbox:
            gray = gray.crop(bbox)
        gray = ImageOps.contain(gray, (w, h), Image.Resampling.LANCZOS)
        canvas = Image.new("L", (w, h), 255)
        canvas.paste(gray, ((w - gray.width) // 2, (h - gray.height) // 2))
        gray = canvas
    else:
        # Dealer photos: crop a little to lose lot clutter at the edges, then lift the contrast.
        gray = ImageOps.fit(gray, (w, h), Image.Resampling.LANCZOS, centering=(0.5, 0.55))
        gray = ImageOps.autocontrast(gray, cutoff=2)
        gray = ImageEnhance.Contrast(gray).enhance(1.25)
    bw = gray.convert("1")  # Floyd–Steinberg dithering
    buf = io.BytesIO()
    bw.save(buf, format="PNG", optimize=True)
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


async def picture(client: httpx.AsyncClient | None, s: dict[str, Any], cheapest: dict[str, Any] | None) -> dict[str, Any] | None:
    own = _own_picture(s["key"])
    if own:
        ck = f"own:{own}:{own.stat().st_mtime}"
        if ck not in _photo_cache:
            try:
                _photo_cache[ck] = await asyncio.to_thread(eink_cutout, own.read_bytes())
            except Exception as err:
                log.warning("Could not load %s: %s", own, err)
                _photo_cache[ck] = ""
        return {"src": _photo_cache[ck], "w": PHOTO_W, "h": PHOTO_H, "own": True} if _photo_cache[ck] else None
    studio = await studio_picture(client, s["key"])
    if studio:
        return {"src": studio, "w": PHOTO_W, "h": PHOTO_H, "own": True}
    if not (PHOTOS and client and cheapest and cheapest.get("photo_url")):
        return None
    url = cheapest["photo_url"]
    if url not in _photo_cache:
        try:
            r = await client.get(url, timeout=20)
            r.raise_for_status()
            _photo_cache[url] = await asyncio.to_thread(eink_photo, r.content)
        except Exception as err:
            log.info("No photo for %s (%s)", cheapest["vin"], err)
            _photo_cache[url] = ""
        listing_urls = [k for k in _photo_cache if not k.startswith(("own:", "studio:"))]
        for k in listing_urls[:-30]:
            _photo_cache.pop(k, None)
    return {"src": _photo_cache[url], "w": PHOTO_W, "h": PHOTO_H, "own": False} if _photo_cache[url] else None


# ── Building a column ──
def build_column(s: dict[str, Any], cars: list[dict[str, Any]], total: int | None, mem: Memory, now: datetime,
                 pic: dict[str, Any] | None) -> dict[str, Any]:
    cars = sorted(cars, key=lambda c: c["price"])
    budget = s["budget"]
    only = bool(BUDGET_ONLY and budget)
    for c in cars:
        # With a hard limit every car shown is under it, so there's nothing to highlight.
        c["under"] = bool(budget and c["price"] <= budget and not only)
        c["price_s"] = _money(c["price"])
        m = c.get("miles")
        c["miles_s"] = f"{int(m):,} mi" if isinstance(m, (int, float)) and m else ""
        c["year_s"] = f"’{str(c['year'])[-2:]}" if c.get("year") else ""
        c["away_s"] = f"{c['away']:,} mi away" if c.get("away") is not None else ""
        c.pop("photo_url", None)
    under = sum(1 for c in cars if c["under"])
    count = total if total is not None else len(cars)
    fresh = sum(1 for c in cars if c.get("new"))
    if budget:
        # Only the cheapest 20 are fetched, so "under budget" is exact unless all 20 are under it.
        under_s = f"{under}{'+' if under == len(cars) == PAGE else ''} under {_short_money(budget)}"
    else:
        under_s = ""
    low, nearest = (_money(cars[0]["price"]) if cars else "–"), None
    if only:
        inside = [c for c in cars if c["price"] < budget]
        if cars and not inside:
            c = cars[0]
            nearest = {"price": c["price_s"], "what": " ".join(x for x in (c["year_s"], c["trim"]) if x), "place": c["place"]}
        cars, count, under_s = inside, len(inside), ""
        fresh = sum(1 for c in inside if c.get("new"))
    return {
        "limit": _short_money(budget) if only else "", "nearest": nearest,
        "needs": [x for x in (s.get("drivetrain"), *("360°" if f == "360 camera" else f for f in s.get("features", []))) if x],
        "key": s["key"], "make": s["make"].upper(), "model": s["model"].upper(), "label": s["label"],
        "count": count, "count_s": f"{count:,}",
        "low": low,
        "budget": _short_money(budget) if budget else "",
        "under_s": under_s, "new_count": fresh,
        "rows": cars[:ROWS], "more": max(0, count - ROWS),
        "trend": mem.trend(s["key"], now),
        "photo": pic,
        "photo_caption": (f"Cheapest · {pic['place']}" if pic and not pic.get("own") and pic.get("place") else ""),
    }


# ── Demo data ──
DEMO_POOL = {
    "polestar-3": dict(years=(2024, 2025), trims=["Long Range Dual Motor", "Long range Dual motor Performance", "Long Range Single Motor"],
                       colours=["Snow", "Thunder", "Magnesium", "Space", "Jupiter", "Storm"], base=(41500, 62000)),
    "volvo-ex90": dict(years=(2025, 2026), trims=["Twin Motor Plus", "Twin Motor Ultra", "Twin Motor Performance Ultra"],
                       colours=["Crystal White", "Onyx Black", "Denim Blue", "Vapour Grey", "Sand Dune", "Silver Dawn"], base=(54000, 82000)),
    "kia-ev9": dict(years=(2024, 2026), trims=["Light Long Range RWD", "Wind AWD", "Land AWD", "GT-Line AWD"],
                    colours=["Snow White Pearl", "Pebble Gray", "Panthera Metal", "Aurora Black Pearl", "Ocean Blue"], base=(31000, 56000)),
    "hyundai-ioniq-9": dict(years=(2025, 2026), trims=["S RWD", "SE AWD", "SEL AWD", "Performance Limited AWD", "Calligraphy AWD"],
                            colours=["Ceramic White", "Abyss Black", "Celadon Gray", "Ecotronic Gray", "Cosmic Blue"], base=(44000, 72000)),
}
DEMO_PLACES = [("Princeton, NJ", 40.35, -74.66), ("Tysons, VA", 38.92, -77.22), ("Portland, OR", 45.52, -122.68),
               ("Rockville, MD", 39.08, -77.15), ("Ramsey, NJ", 41.06, -74.14), ("Raleigh, NC", 35.78, -78.64),
               ("Philadelphia, PA", 39.95, -75.17), ("Austin, TX", 30.27, -97.74), ("Danbury, CT", 41.39, -73.45)]


def _demo(s: dict[str, Any], mem: Memory, now: datetime) -> tuple[list[dict[str, Any]], int]:
    pool = DEMO_POOL.get(s["key"], DEMO_POOL["polestar-3"])
    rng = random.Random(s["key"])
    cars = []
    for i in range(PAGE):
        place, lat, lon = rng.choice(DEMO_PLACES)
        cars.append({
            "vin": f"DEMO{s['key'][:3].upper()}{i:09d}", "price": round(rng.uniform(*pool["base"]) / 100) * 100 - 9,
            "year": rng.randint(*pool["years"]), "trim": _trim(rng.choice(pool["trims"]), s["model"]), "colour": rng.choice(pool["colours"]),
            "miles": rng.choice([196, 461, 1037, 2436, 4820, 7922, 11982, 15400]), "cpo": rng.random() < 0.4,
            "place": place, "away": _miles_away(lon, lat), "dealer": "", "photo_url": None,
        })
    cars = [c for c in cars if has_features(c["trim"], c["year"], s) and not (s.get("drivetrain") == "AWD" and "RWD" in c["trim"])]
    cars.sort(key=lambda c: c["price"])
    # A believable month of daily lows, ending at today's.
    if not mem.data["lows"].get(s["key"]):
        low = cars[0]["price"]
        drift = rng.uniform(2500, 5000)
        for d in range(TREND_DAYS - 1, 0, -1):
            day = (now - timedelta(days=d)).date().isoformat()
            mem.data["lows"].setdefault(s["key"], {})[day] = int(low + drift * d / TREND_DAYS + rng.uniform(-600, 600))
    return cars, rng.randint(28, 140)


def _demo_clean(cars: list[dict[str, Any]]) -> set[str] | None:
    """Demo: pretend the cheapest two are buybacks that never made the clean-title sheet."""
    if not TITLE_SHEET:
        return None
    return {c["vin"] for c in sorted(cars, key=lambda c: c["price"])[2:14]}


def _demo_flags(cars: list[dict[str, Any]]) -> None:
    """Show off the NEW and price-cut markers in demo mode."""
    cars = sorted(cars, key=lambda c: c["price"])
    if len(cars) > 3:
        cars[1]["new"] = True
        cars[3]["cut"] = "$1.5k"


# ── The clean-title sheet ──
def _num(v: str) -> int | None:
    digits = re.sub(r"[^\d]", "", v or "")
    return int(digits) if digits else None


async def read_title_sheet(client: httpx.AsyncClient, tab: str) -> dict[str, dict[str, Any]]:
    """The cars on one tab of the clean-title sheet, by VIN, read through Google's CSV export
    (works when the sheet is viewable by anyone with the link)."""
    import csv

    url = f"https://docs.google.com/spreadsheets/d/{TITLE_SHEET}/gviz/tq"
    r = await client.get(url, params={"tqx": "out:csv", "sheet": tab}, timeout=30)
    if r.status_code in (401, 403) or "accounts.google.com" in str(r.url) or r.headers.get("content-type", "").startswith("text/html"):
        raise RuntimeError("the clean-title sheet isn't viewable by link; in Google Sheets: Share → General access → "
                           "Anyone with the link → Viewer")
    r.raise_for_status()
    rows = list(csv.reader(io.StringIO(r.text)))
    if not rows:
        return {}
    head = [h.strip().lower() for h in rows[0]]
    col = head.index("vin") if "vin" in head else 0
    title_col = head.index("title") if "title" in head else None
    cars: dict[str, dict[str, Any]] = {}
    for row in rows[1:]:
        if col >= len(row):
            continue
        if title_col is not None and title_col < len(row) and row[title_col].strip() and row[title_col].strip().lower() != "clean":
            continue
        m = VIN_RE.search(row[col].strip().upper())
        if not m:
            continue
        cell = {h: (row[i].strip() if i < len(row) else "") for i, h in enumerate(head)}
        cars[m.group(0)] = {
            "price": _num(cell.get("price", "")), "miles": _num(cell.get("miles", "")),
            "year": _num(cell.get("year", "")), "trim": cell.get("trim", ""), "colour": cell.get("color", ""),
            "place": cell.get("city, state", ""), "checked": cell.get("last checked", ""),
            "cpo": "certified pre-owned" in cell.get("packs", "").lower() and "not certified" not in cell.get("packs", "").lower(),
        }
    return cars


# ── Live data ──
class Source:
    async def _clean_vins(self, client: httpx.AsyncClient, s: dict[str, Any], now: datetime) -> dict[str, dict[str, Any]] | None:
        """The model's VINs from the clean-title sheet, or None when no sheet is set up. If the sheet
        can't be read, the last copy that was read (kept for up to 3 days) is used."""
        if not TITLE_SHEET:
            return None
        tab = TITLE_TABS.get(s["key"])
        if not tab:
            log.warning("CARS_TITLE_TABS has no tab for %s; showing none of its cars", s["label"])
            return {}
        store = self.mem.data.setdefault("title_sheet", {})
        try:
            rows = await read_title_sheet(client, tab)
            store[s["key"]] = {"at": now.isoformat(), "vins": sorted(rows), "rows": rows}
            log.info("%s: %d cars with a clean title on the sheet", s["label"], len(rows))
            return rows
        except Exception as err:
            kept = store.get(s["key"])
            if kept and now - datetime.fromisoformat(kept["at"]) < timedelta(days=3):
                log.warning("Could not read the clean-title sheet (%s); using the copy from %s", err, kept["at"][:16])
                return kept.get("rows") or {v: {} for v in kept["vins"]}
            raise RuntimeError(f"Could not read the clean-title sheet: {err}")

    def _from_sheet(self, s: dict[str, Any], rows: dict[str, dict[str, Any]], have: set[str],
                    now: datetime) -> list[dict[str, Any]]:
        """Clean-title cars auto.dev doesn't have (or wouldn't look up), straight from the sheet, as long as
        a watch re-checked the listing in the last few days. auto.dev doesn't carry every dealer."""
        out = []
        for vin, r in rows.items():
            if vin in have or not r.get("price"):
                continue
            try:
                age = (now.date() - datetime.fromisoformat(r.get("checked") or "").date()).days
            except ValueError:
                continue
            if age > SHEET_MAX_AGE:
                continue
            out.append({"vin": vin, "price": r["price"], "year": r.get("year"), "trim": _trim(r.get("trim"), s["model"]),
                        "colour": _colour(r.get("colour")), "miles": r.get("miles"), "cpo": bool(r.get("cpo")),
                        "place": r.get("place") or "", "away": None, "dealer": "", "photo_url": None, "listed": None,
                        "from_sheet": True})
        if out:
            self.diag.setdefault(s["key"], {})["from_sheet"] = len(out)
            log.info("%s: %d clean-title cars shown from the sheet (not in auto.dev's listings)", s["label"], len(out))
        return out

    async def _by_vin(self, client: httpx.AsyncClient, s: dict[str, Any], vins: list[str]) -> list[dict[str, Any]]:
        """Look up clean-title cars that weren't among the cheapest 20, by VIN, in one call."""
        diag = self.diag.setdefault(s["key"], {})
        flag = self.mem.data.get("vin_lookup")
        if flag == "unsupported" or (isinstance(flag, str) and flag.startswith("unsupported:")
                                     and datetime.now(TZ).date().isoformat() < flag.split(":", 1)[1]):
            diag["vin_lookup"] = "skipped (auto.dev refused it earlier; retried weekly)"
            if flag == "unsupported":   # from an older version: try again from now on
                self.mem.data["vin_lookup"] = None
            else:
                return []
        if not vins:
            return []
        params = {"vin": ",".join(vins[:PAGE]), "limit": PAGE}
        r = await client.get(API, params=params, headers={"Authorization": f"Bearer {API_KEY}"})
        self.mem.count_call()
        if r.status_code == 400:
            log.warning("auto.dev won't look up several VINs at once (%s); trying again in a week", r.text[:200])
            self.mem.data["vin_lookup"] = "unsupported:" + (datetime.now(TZ) + timedelta(days=7)).date().isoformat()
            diag["vin_lookup"] = f"refused by auto.dev: {r.text[:120]}"
            return []
        r.raise_for_status()
        body = r.json()
        items = body.get("data") or []
        if isinstance(items, dict):
            items = [items]
        found, reasons = [], {}
        for i in items:
            why = reject_reason(i, s, trusted=True)
            if why:
                reasons[why] = reasons.get(why, 0) + 1
                if why != "no price":
                    self.rejected.add(str(_get(i, "vehicle.vin", "vin") or "").upper())
            else:
                found.append(normalise(i, s, trusted=True))
        diag.update(vin_lookup="ok", looked_up=len(vins[:PAGE]), returned=len(items), passed=len(found), dropped=reasons)
        log.info("%s: looked up %d clean-title VINs: auto.dev returned %d, %d passed%s", s["label"], len(vins[:PAGE]),
                 len(items), len(found), (" (dropped: " + ", ".join(f"{n} {k}" for k, n in reasons.items()) + ")") if reasons else "")
        return found

    def __init__(self) -> None:
        self.panel: dict[str, Any] | None = None
        self.error: str | None = None
        self.last_ok: datetime | None = None
        self.mem = Memory(DATA_DIR / ("demo.json" if DEMO else "state.json"))
        self.rejected: set[str] = set()
        self.diag: dict[str, dict[str, Any]] = {}   # per model: where the cars dropped out, for /health

    async def _trims(self, client: httpx.AsyncClient, s: dict[str, Any], now: datetime) -> list[str] | None:
        """The trim names that have the model's packs, from auto.dev's trim list. That list
        costs a call, so it's fetched once a day. None means any trim will do."""
        if not s.get("packs"):
            return None
        cache = self.mem.data.setdefault("trims", {}).get(s["key"])
        today = now.date().isoformat()
        if not cache or cache.get("day") != today:
            p = {k: v for k, v in self._params(s).items() if k not in ("sort", "includes")}
            p.update(limit=1, includes="facets")
            r = await client.get(API, params=p, headers={"Authorization": f"Bearer {API_KEY}"})
            self.mem.count_call()
            if r.status_code in (401, 403):
                raise RuntimeError(f"auto.dev refused the API key ({r.status_code}); check CARS_API_KEY")
            r.raise_for_status()
            facets = (r.json().get("facets") or {}).get("trims") or {}
            names = [re.sub(r"\s*\(\d+\)$", "", t) for t in facets]
            cache = self.mem.data["trims"][s["key"]] = {"day": today, "all": names}
        ok = [t for t in cache["all"] if has_packs(t, s)]
        log.info("%s: trims with %s: %s", s["label"], " + ".join(p.title() for p in s["packs"]), ", ".join(ok) or "none")
        return ok

    def _params(self, s: dict[str, Any]) -> dict[str, Any]:
        p: dict[str, Any] = {
            "vehicle.make": s["make"], "vehicle.model": s["model"],
            "retailListing.price": f"{MIN_PRICE}-500000",
            "sort": "price.asc", "limit": PAGE, "includes": "total",
        }
        if s.get("drivetrain"):
            p["vehicle.drivetrain"] = s["drivetrain"]
        if ACCIDENTS == "none":
            p["history.accidentCount"] = 0
        if CONDITION == "cpo":
            p["retailListing.cpo"] = "true"
        elif CONDITION != "all":
            p["retailListing.used"] = "true"
        if ZIP:
            p["zip"] = ZIP
            if DISTANCE:
                p["distance"] = DISTANCE
        return p

    async def refresh(self) -> None:
        now = datetime.now(TZ)
        if not SEARCHES:
            raise RuntimeError("CARS_SEARCHES has no models")
        if not DEMO and not API_KEY:
            raise RuntimeError("Set CARS_API_KEY in larapaper/.env (a free key from auto.dev)")
        if not DEMO and self.mem.calls_left(now) < len(SEARCHES) * (2 if TITLE_SHEET else 1) + sum(1 for s in SEARCHES if s.get("packs")):
            msg = f"Used this month's {MONTHLY_CALLS} auto.dev calls; resumes on the 1st"
            if self.panel:
                self.error = msg
                log.warning(msg)
                return
            raise RuntimeError(msg)

        columns = []
        headers = {"User-Agent": "reterminal-e1001 (personal e-paper display)", "Accept": "application/json"}
        async with httpx.AsyncClient(timeout=30, headers=headers, follow_redirects=True) as client:
            for s in SEARCHES:
                signature = "+".join(s.get("packs", [])) + ("/" + s["drivetrain"] if s.get("drivetrain") else "") + "/accidents-" + ACCIDENTS + ("/clean-titles" if TITLE_SHEET else "") + "".join("/" + f for f in s.get("features", []))
                self.mem.reset_if_changed(s["key"], signature)
                sheet_only = bool(SHEET_ONLY and TITLE_SHEET and not DEMO)
                trims = None if DEMO or sheet_only else await self._trims(client, s, now)
                if DEMO:
                    cars, total = _demo(s, self.mem, now)
                elif sheet_only:
                    cars, total = [], None   # the sheet's cars are looked up by VIN below
                elif trims == []:
                    cars, total = [], 0
                else:
                    params = self._params(s)
                    if trims:
                        params["vehicle.trim"] = ",".join(trims)
                    r = await client.get(API, params=params, headers={"Authorization": f"Bearer {API_KEY}"})
                    self.mem.count_call()
                    if r.status_code in (401, 403):
                        raise RuntimeError(f"auto.dev refused the API key ({r.status_code}); check CARS_API_KEY")
                    r.raise_for_status()
                    body = r.json()
                    items = body.get("data") or []
                    cars = [c for c in (normalise(i, s) for i in items) if c]
                    total = body.get("total") if isinstance(body.get("total"), int) else None
                    if len(items) < PAGE:
                        # Everything came in one page, so count what passed the checks here;
                        # auto.dev's total can include cars its own filters then leave out.
                        total = len(cars)
                    if not items:
                        log.info("%s: no listings. If that seems wrong, check how auto.dev names the model "
                                 "(CARS_SEARCHES uses \"Make Model\").", s["label"])
                    elif items and not cars:
                        log.info("%s: %d listings, none usable; first one's keys: %s", s["label"], len(items), sorted(items[0]))
                listed = total if total is not None else len(cars)
                rows = ({v: {} for v in _demo_clean(cars) or ()} if DEMO and TITLE_SHEET else
                        None if DEMO else await self._clean_vins(client, s, now))
                clean = set(rows) if rows is not None else None
                if clean is not None:
                    self.diag[s["key"]] = diag = {"sheet": len(clean), "cheapest_listed": len(cars)}
                    have = {c["vin"] for c in cars}
                    in_cheapest = [c for c in cars if c["vin"] in clean]
                    diag["matched_in_cheapest"] = len(in_cheapest)
                    # The sheet's other cars, cheapest first (the lookup takes 20 at a time).
                    missing = sorted(clean - have, key=lambda v: rows.get(v, {}).get("price") or 10**9)
                    self.rejected = set()   # cars the lookup turned down: they mustn't come back via the sheet
                    extra = await self._by_vin(client, s, missing) if missing and not DEMO else []
                    cars = in_cheapest + [c for c in extra if c["vin"] in clean and c["vin"] not in have]
                    if SHEET_FALLBACK and not DEMO:
                        cars += self._from_sheet(s, rows, {c["vin"] for c in cars} | self.rejected, now)
                    diag["shown"] = len(cars)
                    total = len(cars)
                self.mem.note(s["key"], cars, now)
                if DEMO:
                    _demo_flags(cars)
                if cars:
                    self.mem.note_low(s["key"], min(c["price"] for c in cars), now)
                    if not DEMO:
                        added = self.mem.backfill_lows(s["key"], signature, cars, now)
                        if added:
                            log.info("%s: filled in %d earlier days of the trend from when today's cars were listed",
                                     s["label"], added)
                # The cheapest car with a photo: cars shown from the sheet alone don't come with one.
                with_photo = [c for c in cars if c.get("photo_url")] or cars
                star = min(with_photo, key=lambda c: c["price"]) if with_photo else None
                pic = await picture(client, s, star)
                if pic and star:
                    pic["place"] = star.get("place") if star is min(cars, key=lambda c: c["price"]) else ""
                col = build_column(s, cars, total, self.mem, now, pic)
                col["checked"] = clean is not None
                col["listed_s"] = f"{listed:,}" if listed is not None and not sheet_only else ""
                col["sheet_count"] = len(clean) if clean is not None else None
                columns.append(col)
                log.info("Refreshed %s: %s for sale, lowest %s", s["label"], columns[-1]["count_s"], columns[-1]["low"])
        self.mem.save()
        left = self.mem.calls_left(now)
        self.panel = {"ok": True, "demo": DEMO, "as_of": _clock(now), "columns": columns,
                      "condition": {"cpo": "Certified", "all": "New & used"}.get(CONDITION, "Used"),
                      "where": f"within {DISTANCE} mi of {ZIP}" if ZIP and DISTANCE else f"near {ZIP}" if ZIP else "US-wide",
                      "calls_left": left}
        self.error, self.last_ok = None, now


source = Source()
router = APIRouter()


def start() -> list:
    return [refresh_forever(source, REFRESH_MINUTES, log)]


def health() -> dict[str, Any]:
    return {
        "ok": source.error is None and source.panel is not None,
        "demo": DEMO,
        "models": [s["label"] for s in SEARCHES],
        "calls_this_month": source.mem.data.get("calls", 0),
        "calls_all_car_pages": _shared_calls(datetime.now(TZ).strftime("%Y-%m")),
        "title_sheet": {k: {"read_at": v.get("at"), "cars": len(v.get("vins", []))}
                        for k, v in source.mem.data.get("title_sheet", {}).items()} if TITLE_SHEET else "not set",
        "matching": source.diag,
        "last_ok": source.last_ok.isoformat() if source.last_ok else None,
        "error": source.error,
    }


@router.get(f"/{NAME}.json")
async def cars_json(request: Request) -> JSONResponse:
    check_token(request, BRIDGE_TOKEN)
    if source.panel:
        out = dict(source.panel)
        if source.error:
            out["warning"] = source.error
        return JSONResponse({**out, **page_info(NAME)})
    return JSONResponse({"ok": False, "error": source.error or "Starting up…", **page_info(NAME)})

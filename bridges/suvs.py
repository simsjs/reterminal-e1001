"""
A second car market page: used Kia EV9 and Hyundai Ioniq 9 for sale, under $40k, with
all-wheel drive, a 360 camera and a checked clean title.

It's the same screen as the Polestar 3 / EX90 page (cars.py), loaded a second time with
its own settings: everything is read from SUVS_<NAME> instead of CARS_<NAME>, and a setting
left unset here falls back to the car page's (the auto.dev key, clean-title sheet, home ZIP,
accident rule and so on). The models, title-sheet tabs, refresh and data folder are this page's own.

    GET /suvs.json      panel data (what the recipe uses)

Both pages share auto.dev's free allowance (1,000 calls a month for the account): each
counts its calls into one shared file and stops before the total reaches
AUTODEV_MONTHLY_CALLS (default 950). This page refreshes every 12 hours by default,
2 calls each time (it looks up only the clean-title sheet's cars), about 125 calls a month.
"""

import importlib.util
import sys
from pathlib import Path

PANEL = {
    "name": "suvs",
    "prefix": "SUVS",
    "defaults": {
        "SEARCHES": "Kia EV9:40000, Hyundai Ioniq 9:40000",
        "PACKS": "",
        "DRIVETRAIN": "Kia EV9: AWD; Hyundai Ioniq 9: AWD",
        "FEATURES": "Kia EV9: 360 camera; Hyundai Ioniq 9: 360 camera",
        "BUDGET_ONLY": "on",
        "SHEET_ONLY": "on",
        "TITLE_TABS": "kia-ev9=EV9; hyundai-ioniq-9=Ioniq 9",
        "DATA_DIR": "/data/cars/suvs",
        "REFRESH_MINUTES": "720",
        "MONTHLY_CALLS": "200",
    },
}

_spec = importlib.util.spec_from_file_location("suvs_market", Path(__file__).with_name("cars.py"))
_page = importlib.util.module_from_spec(_spec)
_page.PANEL = PANEL
sys.modules["suvs_market"] = _page
_spec.loader.exec_module(_page)

NAME = _page.NAME
router = _page.router
start = _page.start
health = _page.health
source = _page.source

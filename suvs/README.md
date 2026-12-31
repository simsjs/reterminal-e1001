# EV SUV market screen

A second car market page for the E1001: used **Kia EV9** and **Hyundai Ioniq 9** for sale across the US, side by side: **under $40k, all-wheel drive, with a 360 camera and a checked clean title**. It's the same screen as the [car market](../cars/README.md) (Polestar 3 and Volvo EX90): the same header row, with **EV SUV MARKET** as the title.

![EV SUV market screen](preview/full.png)

The preview uses made-up listings and the plain SUV drawing in place of a picture.

Each column shows:

- **How many match under $40k**, and the lowest price among all matches, over budget or not.
- **A picture:** your own if you've added one, otherwise the cheapest car's listing photo in black and white.
- **The lowest price over the last 30 days** (cars over $40k included, so you can see it approach your budget), filled in a day at a time.
- **The three cheapest cars under $40k**, or the closest match if there are none: price, year, trim, colour, miles, where it is and how far from home. **NEW** marks a car listed in the last two days, **▼$1.5k** a recent price cut and **CPO** a certified pre-owned car.

As on the car page, only cars whose history reports no accidents are shown (`CARS_ACCIDENTS`).

## What counts as a match

- **Price:** under the budget in `SUVS_SEARCHES`. This is a hard limit; set `SUVS_BUDGET_ONLY=off` to highlight cars under budget instead, as the car page does.
- **All-wheel drive:** `SUVS_DRIVETRAIN`.
- **360 camera** (Kia and Hyundai call it Surround View Monitor): auto.dev doesn't list equipment, so it's judged by trim and model year.

  | | 2024-2025 | 2026 on |
  | --- | --- | --- |
  | EV9 | Land, GT-Line | Wind, Land, GT-Line |
  | Ioniq 9 | - | SEL, Limited, Calligraphy |

  From Kia's 2024 feature list and Kelley Blue Book's 2025 and 2026 specs. The rules are in `FEATURE_TRIMS` in `bridges/cars.py`.
- **Clean title:** only cars on the *Car Market - Clean Title Cars* Google Sheet, tabs `EV9` and `Ioniq 9`. A scheduled Claude task checks titles and keeps the tabs current. The page uses the car page's `CARS_TITLE_SHEET`, so there's nothing extra to set. Without that setting there's no lemon filter.

## How it works

`bridges/suvs.py` loads the car market code (`bridges/cars.py`) a second time with its own settings, all starting with `SUVS_`. LaraPaper reads it from the same bridge, at `http://cars-bridge:8765/suvs.json`.

Any setting you don't give a `SUVS_` value uses the car page's `CARS_` one: the auto.dev key, home ZIP, accident rule, minimum price and so on. These are this page's own:

| Variable | Default | |
| --- | --- | --- |
| `SUVS_SEARCHES` | `Kia EV9:40000, Hyundai Ioniq 9:40000` | The two models, left then right, each with its budget |
| `SUVS_BUDGET_ONLY` | on | Show only cars under budget |
| `SUVS_FEATURES` | `Kia EV9: 360 camera; Hyundai Ioniq 9: 360 camera` | Equipment a car must have. Empty turns it off |
| `SUVS_SHEET_ONLY` | on | Look up only the sheet's cars, which halves the auto.dev calls |
| `SUVS_DRIVETRAIN` | `Kia EV9: AWD; Hyundai Ioniq 9: AWD` | All-wheel drive only |
| `SUVS_REFRESH_MINUTES` | 720 | Every 12 hours |
| `SUVS_MONTHLY_CALLS` | 200 | This page's own monthly limit of auto.dev calls |
| `SUVS_TITLE_SHEET` | same as `CARS_TITLE_SHEET` | Only if these models should use a different sheet |
| `SUVS_DEMO` | 0 | `1` shows made-up listings |

**auto.dev's free allowance is shared.** Your account gets 1,000 calls a month in total. Both pages count their calls in one shared file and stop before the total reaches `AUTODEV_MONTHLY_CALLS` (950). The car page uses about 775 a month and this page about 125. `http://localhost:4575/health` shows both counts under `calls_all_car_pages`.

**Pictures:** put your own in `cars/images` (shared with the car page) as `kia-ev9.png` and `hyundai-ioniq-9.png`. See [`cars/images/README.md`](../cars/images/README.md).

## Setup on the Pi

1. **Update.**
   ```bash
   cd ~/Projects/reterminal-e1001 && git pull
   cd larapaper && docker compose up -d --build bridges
   ```
2. **Add `suvs` to `SCREEN_ORDER`** in `larapaper/.env` where you want its dot, then run `docker compose up -d bridges` again.
3. **Import the recipe in LaraPaper:** Plugins → Add Recipe → Import Recipe Archive, and upload `suvs/suvs-recipe.zip`. Leave its Bridge URL as `http://cars-bridge:8765`.
4. **Add *EV SUV Market* to the Day playlist** on the E1001's device page.

Check it at `http://localhost:4575/suvs.json`. The log line looks like `suvs: Refreshed Kia EV9: ... for sale`. If a column is empty, look at `suvs` → `matching` on `http://localhost:4575/health`: it shows how many cars are on the sheet and why any were dropped.

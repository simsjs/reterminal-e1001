# EV SUV market screen

A second car market page for the E1001: used **Kia EV9** and **Hyundai Ioniq 9** for sale across the US, side by side. It's the same screen as the [car market](../cars/README.md) (Polestar 3 and Volvo EX90): the same header row, with **EV SUV MARKET** as the title.

![EV SUV market screen](preview/full.png)

The preview uses made-up listings and the plain SUV drawing in place of a picture.

Each column shows:

- **How many are for sale** and the **lowest price**.
- **A picture:** your own if you've added one, otherwise the cheapest car's listing photo in black and white.
- **The lowest price over the last 30 days**, filled in a day at a time.
- **The three cheapest cars:** price, year, trim, colour, miles, where it is and how far from home. **NEW** marks a car listed in the last two days, **▼$1.5k** a recent price cut and **CPO** a certified pre-owned car.

As on the car page, only cars whose history reports no accidents are shown (`CARS_ACCIDENTS`).

## How it works

`bridges/suvs.py` loads the car market code (`bridges/cars.py`) a second time with its own settings, all starting with `SUVS_`. LaraPaper reads it from the same bridge, at `http://cars-bridge:8765/suvs.json`.

Any setting you don't give a `SUVS_` value uses the car page's `CARS_` one: the auto.dev key, home ZIP, accident rule, minimum price and so on. These are this page's own:

| Variable | Default | |
| --- | --- | --- |
| `SUVS_SEARCHES` | `Kia EV9, Hyundai Ioniq 9` | The two models, left then right; add `:budget` to either, e.g. `Kia EV9:45000` |
| `SUVS_DRIVETRAIN` | (empty) | e.g. `Kia EV9: AWD; Hyundai Ioniq 9: AWD` to show only all-wheel drive |
| `SUVS_REFRESH_MINUTES` | 720 | Every 12 hours |
| `SUVS_MONTHLY_CALLS` | 200 | This page's own monthly limit of auto.dev calls |
| `SUVS_TITLE_SHEET` | (empty) | A clean-title sheet for these models, with tabs `EV9` and `Ioniq 9`; works like `CARS_TITLE_SHEET` |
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

Check it at `http://localhost:4575/suvs.json`. The log line looks like `suvs: Refreshed Kia EV9: ... for sale`. If a column says **None for sale**, auto.dev may name the model differently (for example `IONIQ 9`). The log says so; change `SUVS_SEARCHES` to match.

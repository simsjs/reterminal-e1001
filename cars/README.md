# Car market screen

A full-screen LaraPaper recipe for the E1001 that watches the used market for the **Polestar 3** and the **Volvo EX90**, side by side. It has the same header row as the other screens: page dots, **CAR MARKET**, the update time, Wi-Fi and battery.

![Car market screen](preview/full.png)

Each model gets a column with:

- **How many are for sale** and the **lowest price**, with a tag for how many are under your budget (the Polestar 3's is $45k; set your own in `CARS_SEARCHES`).
- **A picture of the car:** your own picture from `cars/images` (see its README) if there is one. Otherwise, for the Polestar 3, Polestar's own studio side view, turned into black and white with an outline so the car stands out whatever its colour; the bridge downloads it once and keeps it in the `cars` volume. Volvo's image servers refuse the bridge, so the EX90 needs a picture in `cars/images`.
- **The lowest price over the last 30 days** as a line, with how much it has moved. It fills in a day at a time, starting the day you turn the screen on.
- **The three cheapest cars:** price, year, trim, colour, miles, where it is and how far from home. Prices under your budget are printed white on black. **NEW** marks a car that showed up in the last two days, and **▼$1.5k** marks a price cut in the last week. **CPO** means certified pre-owned.

The preview uses made-up listings and a plain drawing in place of the studio pictures.

There's a second page on the same code for the Kia EV9 and Hyundai Ioniq 9: see [`suvs/README.md`](../suvs/README.md). Both pages share auto.dev's 1,000 free calls a month.

## How it works

The screen is one part of the `bridges` service (`bridges/cars.py`, which LaraPaper reaches as `cars-bridge`). Every 3 hours it asks the [auto.dev Vehicle Listings API](https://www.auto.dev/listings) for the 20 cheapest used cars of each model across the US, which covers listings from US dealers. It remembers what it has seen (in the `cars` Docker volume) to spot new cars and price cuts, and the lowest price each day for the trend line.

The trend line starts over when a model's search changes (a new filter, or the clean-title sheet), so it never mixes two different sets of cars. On the next refresh the bridge fills in the earlier days from the cars that qualify now: each counts from the day its dealer listed it (auto.dev's `createdAt`), at today's price. That's an estimate, because auto.dev keeps no price history, and cars that sold before today can't be seen. From then on, each refresh records the real lowest price for the day, and the bridge never overwrites a day it recorded itself.

auto.dev's free plan allows 1,000 calls a month. The screen uses one call per model per refresh, about 480 a month at the defaults. It counts its calls and stops at 900 a month, keeping the last listings on screen until the 1st.

The listings don't say which packs a car has (Plus, Pilot and so on), so check the listing itself before you get excited.

## Setup on the Pi

1. **Get a free auto.dev API key.** Sign up at [auto.dev](https://www.auto.dev), then in the dashboard go to **API Keys → Create New Key**.

2. **Pull and update `.env`.**

   ```bash
   cd ~/Projects/reterminal-e1001 && git pull
   cd larapaper
   nano .env   # add the "Car market screen" block from .env.example
   ```

   - `CARS_API_KEY`: the key from step 1.
   - Add `cars` to `SCREEN_ORDER` where you want its dot, e.g. `SCREEN_ORDER=week,polestar,energy,fitness,weather,football,cars`.
   - `CARS_BRIDGE_TOKEN` is optional. Listings aren't private, so you can leave it empty.
   - For a first look without a key, set `CARS_DEMO=1`.

3. **Restart the services.**

   ```bash
   docker compose up -d --build
   docker compose logs -f bridges   # look for "cars: Refreshed Polestar 3: ... for sale, lowest $..."
   ```

4. **Import the recipe in LaraPaper.** Go to Plugins → Add Recipe → Import Recipe Archive and upload `cars/cars-recipe.zip` (download it from GitHub). In its settings, the **Bridge URL** is `http://cars-bridge:8765`; leave the rest as they are.

5. **Add it to a playlist.** On the E1001's device page, add *Car Market* to the **Day** playlist with the other screens.

## Extras

- **Raw panel data:** `http://localhost:4575/cars.json`
- **Status, and this month's API calls:** `http://localhost:4575/health`
- **Your own pictures:** see [`images/README.md`](images/README.md). A picture of your own wins over the studio one.
- **Which studio picture was used:** `docker compose logs bridges | grep "Studio picture"`. Polestar's server has six angles of the car; the bridge tries them all and keeps the widest outline, which is the side view.


## Clean titles only

Many cheap used Polestar 3s are lemon-law manufacturer buybacks, and auto.dev's listings don't say which. Your two Claude price watches, **Polestar 3 under $40K** and **Used Volvo EX90**, check each car's title history on the listing sites and keep a Google Sheet of the cars whose title is clean: **Car Market - Clean Title Cars** in Drive's *ReTerminal E1001 Assets* folder, with one tab per model. Each row has the VIN, the listing, where the title was checked and when.

With `CARS_TITLE_SHEET` set, the screen shows **only cars whose VIN is on that sheet and which auto.dev still lists**. Anything else, lemons included, is left off. The big number becomes **CLEAN TITLE**, the count of those cars. A clean-title car that isn't among the 20 cheapest gets looked up by VIN, which costs one more call per model, so the default refresh is every 4 hours.

To turn it on:

1. In Google Sheets, open the sheet and choose **Share → General access → Anyone with the link → Viewer**. The bridge reads it as CSV and has no Google sign-in. The sheet holds only dealer listings, which are public anyway.
2. In `larapaper/.env`, add `CARS_TITLE_SHEET=` followed by the sheet's link or ID.
3. Run `docker compose up -d bridges`, then check `http://localhost:4575/health`: `title_sheet` shows how many cars each tab had.

The sheet's cars have already been checked by the watches, so the screen is more lenient with them. A missing accident history, or a trim name that doesn't spell out the packs, doesn't count against them; only a reported problem does. A clean-title car that auto.dev doesn't list at all is shown using the sheet's own details, if a watch re-checked its listing in the last 4 days. Set `CARS_SHEET_FALLBACK=off` to turn that off.

`http://localhost:4575/health` has a `matching` section per model. It shows how many cars are on the sheet, how many matched among auto.dev's 20 cheapest, how many the VIN lookup found and why any were dropped, and how many were shown from the sheet.

If the sheet can't be read, the screen keeps using the last copy for up to 3 days. The sheet is only as current as the watches: they re-check each car every few days and drop sold ones.

## Settings (`larapaper/.env`)

| Variable | Default | |
| --- | --- | --- |
| `CARS_SEARCHES` | `Polestar 3:45000, Volvo EX90` | The two models, left then right, each "Make Model" with an optional `:budget` |
| `CARS_PACKS` | `Polestar 3: Pilot + Plus` | Packs a car must have, per model, models separated by `;`. A car counts if its trim names every pack, or is a trim that has them all as standard (Polestar 3 Launch Edition). Empty shows every car |
| `CARS_DRIVETRAIN` | `Volvo EX90: AWD` | Drivetrain a car must have, per model, models separated by `;` (`AWD`, `RWD`, `FWD`). Empty allows any |
| `CARS_ACCIDENTS` | `none` | `none`: only cars whose history reports no accidents; cars with no history are left out. `unknown-ok`: leave out only cars with a reported accident. `any`: no check |
| `CARS_TITLE_SHEET` | (empty) | The clean-title sheet's link or ID; when set, only cars on it are shown |
| `CARS_TITLE_TABS` | `polestar-3=Polestar 3; volvo-ex90=EX90` | Which tab holds which model |
| `CARS_CONDITION` | `used` | `used` (includes certified), `cpo` (certified only) or `all` (new too) |
| `CARS_ZIP`, `CARS_DISTANCE` | (empty) | Search near a ZIP within this many miles. Empty means the whole US |
| `CARS_MIN_PRICE` | 15000 | Ignore listings priced below this (dealers' placeholder prices) |
| `CARS_REFRESH_MINUTES` | 240 | How often to check (at least 60). Shorter uses more of the free allowance |
| `CARS_MONTHLY_CALLS` | 900 | Stop calling auto.dev after this many calls in a month |
| `CARS_NEW_HOURS` | 48 | How long a new listing is marked **NEW** |
| `CARS_STUDIO` | `on` | `off` to skip the makers' studio pictures |
| `CARS_PICTURES` | (empty) | Other studio pictures to try, e.g. `volvo-ex90=https://...png`. Several for one model go with `\|` between them (the widest side view wins), models with `;` |
| `CARS_PHOTOS` | `on` | With no studio picture, use the cheapest car's listing photo; `off` to skip it |
| `CARS_DEMO` | 0 | `1` shows made-up listings |

"mi away" is a straight line from the centre of `CARS_HOME_ZIP` (default 22042) to the centre of the listing's ZIP, from the Census Bureau's ZIP table in `bridges/zips.csv`. auto.dev's own map position for a listing is sometimes missing, so it's used only when a ZIP isn't known.

## Notes

- If a column says **None for sale** when you know there are some, auto.dev may name the model differently. The bridge log says so; try e.g. `Polestar Polestar 3` in `CARS_SEARCHES`.
- **Packs:** auto.dev only knows the packs a car has when they're in its trim name. A Polestar 3 listed as plain "Long Range Dual Motor" may still have Pilot and Plus, but it won't show; check the bigger listing sites now and then. The list of trims costs one extra call per model a day.
- **Accidents:** "no accidents" means none reported in the history auto.dev has. That isn't a guarantee, so the Carfax is still worth reading.
- **Branded titles:** auto.dev's listings say nothing about the title (salvage, rebuilt, flood, lemon buyback). The screen leaves out a car only when its trim or listing address says so, so check the Carfax before you buy.
- With a budget, the "under" count is exact unless all 20 cheapest cars are under it, in which case it shows "20+".

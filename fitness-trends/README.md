# Fitness Trends screen (Strava)

The second fitness page. One bar per week for the last 16 weeks, in four rows: total, cycling, running and strength. Each bar has its hours on top, this week's bar is striped, and the left side of each row shows this week's hours and the average of the 15 full weeks before it. All four rows use the same scale, so the bars compare across rows.

![Fitness Trends screen](preview/full.png)

The preview uses made-up data.

It uses the same Strava connection, token and rules as the [Fitness screen](../strava/README.md): rides (including Zwift) count as cycling; runs, trail runs and treadmill runs as running; `WeightTraining`, `Workout`, `Crossfit`, `HIIT` and anything with "ruck" in its title as strength; and everything counts toward the total. Hours are moving time.

## Setup on the Pi

Set up the [Fitness screen](../strava/README.md) first. Then:

1. **Pi, over SSH:** update and add the screen to the page dots.

   ```bash
   cd ~/reterminal-e1001 && git pull
   cd larapaper && nano .env
   ```

   Add `fitness-trends` to `SCREEN_ORDER` where you want its dot, e.g. `SCREEN_ORDER=week,polestar,energy,fitness,fitness-trends,weather,football`. Then:

   ```bash
   docker compose up -d --build bridges
   ```

2. **Laptop, in LaraPaper:** go to Plugins → Add Recipe → Import Recipe Archive and upload `fitness-trends/fitness-trends-recipe.zip` (download it from GitHub). In its settings:
   - **Bridge URL:** `http://strava-bridge:8765`
   - **Bridge token:** the same value as `STRAVA_BRIDGE_TOKEN` in `larapaper/.env`

3. **Laptop, in LaraPaper:** on the E1001's device page, add *Fitness Trends* to the playlist, right after *Fitness*.

## Settings (`larapaper/.env`)

| Variable | Default | |
| --- | --- | --- |
| `STRAVA_TREND_WEEKS` | 16 | Weeks shown, this week included (8 to 26). More weeks means thinner bars. |

The raw data is at `http://localhost:4571/fitness-trends.json?token=<STRAVA_BRIDGE_TOKEN>` on the Pi.

# Your own model pictures (optional)

Put a picture of each model here, on the Pi, named after it:

```
cars/images/polestar-3.png
cars/images/volvo-ex90.jpg
```

The name is the model from `CARS_SEARCHES` in lower case, with dashes for spaces. A car on a plain white background works best; the bridge trims the white, fits it in the box and turns it into black and white.

Without a picture of your own, the screen uses the cheapest car's listing photo (set `CARS_PHOTOS=off` to stop that), and without either, a plain drawing of an SUV.

These files stay out of git. After adding one, run `docker compose restart bridges`.

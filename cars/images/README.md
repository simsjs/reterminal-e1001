# Your own model pictures (optional)

Put a picture of each model here, on the Pi, named after it:

```
cars/images/polestar-3.png
cars/images/volvo-ex90.jpg
```

The name is the model from `CARS_SEARCHES` in lower case, with dashes for spaces. A car on a plain white background works best; the bridge trims the white, fits it in the box and turns it into black and white.

Without a picture of your own, the screen uses Polestar's own studio side view (downloaded once by the bridge; Volvo's image servers refuse it, so the EX90 needs a picture here), then the cheapest car's listing photo, and failing all of those a plain drawing of an SUV. A PNG with a transparent background works best: the bridge gives the car a black outline.

These files stay out of git. After adding one, run `docker compose restart bridges`.

A picture that's already converted to pure black and white and no bigger than 164 × 96 is used exactly as it is.

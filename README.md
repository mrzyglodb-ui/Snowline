# SnowLine

A personal ski app: forecasts at each resort's base, mid and summit elevation, measured snowpack, and trip picks ranked by your pass (Ikon, Epic or Indy), snow and estimated trip cost.

**Open it:** https://mrzyglodb-ui.github.io/snowline/
On iPhone, open the link in Safari and tap **Share → Add to Home Screen**.

## How it works

Everything is in `index.html`, with no build step and no server. Each time you open it, your browser downloads fresh data directly:

- **Forecasts:** [Open-Meteo](https://open-meteo.com/), run at each resort's base, mid and summit elevation. Free for non-commercial use.
- **Snowpack:** USDA NRCS [SNOTEL](https://www.nrcs.usda.gov/wps/portal/wcc/home/) stations (western US only).

Your settings (pass, home city, party size and so on) are saved only in your browser.

**Places to stay:** tap **See places** on a trip pick to list real hotels and vacation rentals for your dates (Google Hotels via SerpApi). This needs the small lodging service in [`worker/`](worker/README.md).

## Estimates

Flight, lodging and lift ticket costs are rough estimates for comparing resorts. Use the in-app links (Google Flights, Hotels, Airbnb, Vrbo) for real prices. Pass coverage is a best guess for the 2026–27 season. Check your tier's blackout dates.

# CoolCity AI

**A climate digital twin of Jaipur.** Draw a park, lake, buildings or a road on the map, and an
XGBoost model trained on real satellite data predicts how much hotter or cooler the ground gets,
on the site and up to 300 m around it, how many residents are affected, and how storm runoff changes.

**Live demo:** https://coolcity.orbool.com

Built by **Team Bug Bashers** (Harsh Saini, Devesh Sharma, Naveen Sharma) at **ENIGMA 2.0, RIET Jaipur**,
for problem statement **EN2-07** (AI-based urban climate resilience and zoning planner).

---

## Why

A city project costs hundreds of crores. Before approval, everyone asks about money, time and traffic.
Almost nobody asks what it does to the city's **heat** or **flooding**, and those costs arrive later as hotter
neighbourhoods, higher power bills and waterlogged streets. CoolCity AI answers that question in seconds,
before the money is spent.

## Features

- **Heat map of Jaipur:** 7.7 lakh cells of 30 m, coloured by summer land-surface temperature (Landsat 8/9).
- **Draw and predict:** park, lake, buildings or road/flyover, as a rectangle or freeform shape. Results in under a second.
- **Storm runoff:** SCS curve-number method for a 100 mm storm, plus how much rain a new lake can store.
- **Residents affected:** from Meta's 30 m population map.
- **Click to explain:** why any spot is hot or cool, in plain language (XGBoost feature contributions).
- **Compare scenarios A / B** and download a **one-page PDF report**.
- **Best places to cool:** ranks open plots inside built-up areas by cooling × residents.

## Example results (real model output)

| Scenario | Result |
| --- | --- |
| 20 ha open plot by the B2 Bypass (54 °C today) made a park | −8.7 °C on the site, −1.1 °C up to 300 m around, −54 % storm runoff |
| 17 ha complex on green land near Gandhi Nagar / Jhalana | +3.8 °C on the site, ~920 residents hotter, +87 lakh litres of runoff |
| Same complex plus an 8 ha park with a 1.8 ha lake beside it | −0.4 °C on average, ~2,500 residents cooler, the lake stores 2.7 crore litres |

Temperatures are daytime **land-surface** temperatures (what the satellite measures). Air temperature changes much less.

## Model

- **XGBoost**, 700 trees, depth 8, on **30 features** per cell: greenery (NDVI), built-up (NDBI), water (NDWI),
  six land-cover shares, the same nine averaged over 90 m and 300 m, plus elevation, slope and distance to water.
- **Tested honestly:** Jaipur is split into 90 blocks of 3 km; 18 blocks (166,600 cells) are held out.
  On those unseen areas: **R² 0.82, mean error 1.0 °C** (see `data/metrics.json`).
- Most important clues: farmland within 300 m (33 %), built-up within 300 m (16 %) and 90 m (9 %), elevation (8 %).

## Data (all free and open, via Microsoft Planetary Computer)

| Dataset | Satellite / source | Used for |
| --- | --- | --- |
| Landsat 8/9 Collection 2 Level-2 | NASA / USGS Landsat 8 and 9 | Surface temperature (thermal band), NDVI, NDBI, NDWI. 10 clear scenes, April to June 2023 to 2025 |
| ESA WorldCover 2021 | ESA Sentinel-1 and Sentinel-2 | Land-cover shares per cell |
| Copernicus DEM GLO-30 | TanDEM-X | Elevation and slope |
| Meta High Resolution Settlement Layer | Meta / CIESIN | Residents per cell (WorldPop 2020 as fallback) |

## Tech stack

| Part | Tools |
| --- | --- |
| Data and ML | Python 3.13, NumPy, rasterio, SciPy, XGBoost |
| Back end | FastAPI, uvicorn (JSON API) |
| Front end | Leaflet, Leaflet-Geoman, jsPDF, Esri ArcGIS basemap tiles, OpenStreetMap |
| Hosting | Windows Server, IIS reverse proxy (URL Rewrite + ARR), Let's Encrypt HTTPS |

## Run it locally

Needs Python 3.13. The built data and trained model are already in `data/`.

```powershell
py -3.13 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python -m uvicorn app.server:app --port 8000
```

Then open http://localhost:8000. (On macOS or Linux use `python3.13` and `.venv/bin/python`.)

### Rebuild the data and model (optional)

```powershell
.venv\Scripts\python pipeline\build_grid.py      # downloads Jaipur satellite data, about 10 to 20 min
.venv\Scripts\python pipeline\train_model.py     # trains the model, about 2 to 5 min
```

`build_grid.py` caches every download in `data/cache`, so a dropped connection only costs the current file.
Change the study area in `app/config.py` to build another city.

## How it works

| Part | File | What it does |
| --- | --- | --- |
| Grid | `app/config.py` | Jaipur study area (75.68 to 75.93 E, 26.78 to 27.03 N), 926 × 833 cells of about 30 m |
| Data | `pipeline/build_grid.py` | Downloads and aligns all satellite layers onto the grid |
| Model | `pipeline/train_model.py` | Trains and scores XGBoost on held-out 3 km blocks, writes `data/model.json` |
| Engine | `app/engine.py` | Cells inside a drawn shape take the median values of real Jaipur cells of that land type; the 90 m and 300 m averages are recomputed and the model predicts again. Change = new − baseline. Also runoff, explanations and best spots |
| API | `app/server.py` | `GET /api/meta`, `GET /api/grid`, `POST /api/scenario`, `GET /api/explain`, `GET /api/best-spots` |
| Web app | `app/static/` | Map, heat layer on a canvas, drawing tools, results panel, compare, PDF report. Libraries are in `vendor/`, so only the base map needs internet |
| Deploy | `scripts/`, `settings.ps1`, [`DEPLOY.md`](DEPLOY.md) | Windows Server + IIS scripts used for the live site |
| Demo | `demo/record_demo.py` | Records the backup demo video by driving the app in Chrome (Playwright) |

## Assumptions

- Surface temperature is daytime land-surface temperature from Landsat (about 10:30 am), not air temperature.
- Runoff uses curve numbers for soil group B (TR-55) and a 100 mm design storm (an IMD heavy-rain day).
  A new lake stores its own rain, up to 1.5 m deep.
- A "park" means a well-watered park with dense trees, like Central Park (median of Jaipur cells with NDVI ≥ 0.5 inside built-up areas).
- In Jaipur's summer, dry farmland (about 51.6 °C) is hotter than built-up land (48.1 °C); trees are 46.7 °C and water 37.0 °C.
  So buildings add heat when they replace green cover, and can show cooling on a bare plot.

### Runoff hand check

S = 25400 / CN − 254, Ia = 0.2 S, Q = (P − Ia)² / (P + 0.8 S), 0 when P ≤ Ia. For a park (CN 61) and 100 mm of rain:
S = 162.4 mm, Ia = 32.5 mm, Q = **19.8 mm**. The app matches hand-worked values for CN 55 to 98 and for a full plot, cell by cell, to within 0.02 %.

## Future scope

Cost in ₹ per °C cooled, night-time heat, air temperature from weather stations, more tools (cool roofs, tree rows),
more cities (Jodhpur, Kota, Udaipur), seasonal auto-refresh, GIS import/export, sensor validation,
and a climate check before city projects are approved.

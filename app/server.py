"""CoolCity AI API and web app.

Run from the prototype folder:
    .venv\\Scripts\\python -m uvicorn app.server:app --port 8000
then open http://localhost:8000
"""
import time

import numpy as np
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .config import CELL_AREA_M2, DX, DY, H, NORTH, SOUTH, STATIC_DIR, STORM_MM, W, WEST, EAST
from .engine import TYPES, Engine

t0 = time.time()
engine = Engine()
print(f"Engine ready in {time.time() - t0:.1f} s", flush=True)

app = FastAPI(title="CoolCity AI")
app.add_middleware(GZipMiddleware, minimum_size=1000)


@app.middleware("http")
async def no_cache(request, call_next):
    """Always serve the latest app files during the hackathon (no stale browser copies)."""
    response = await call_next(request)
    if not request.url.path.startswith("/vendor/"):
        response.headers["Cache-Control"] = "no-cache"
    return response


class Shape(BaseModel):
    type: str
    coords: list[list[float]] = Field(..., description="[[lat, lon], ...]")


class ScenarioIn(BaseModel):
    shapes: list[Shape]
    storm_mm: float = STORM_MM


@app.get("/api/meta")
def meta():
    finite = engine.obs[np.isfinite(engine.obs)]
    return {
        "bounds": {"west": WEST, "east": EAST, "south": SOUTH, "north": NORTH},
        "shape": [H, W], "dx": DX, "dy": DY,
        "cell_area_m2": round(CELL_AREA_M2, 1),
        "lst_range": [round(float(np.percentile(finite, 2)), 1), round(float(np.percentile(finite, 98)), 1)],
        "lst_mean": round(float(finite.mean()), 1),
        "types": TYPES,
        "storm_mm": STORM_MM,
        "metrics": {k: engine.metrics[k] for k in ("r2", "mae_c", "rmse_c", "n_cells", "block_km")},
        "scenes": engine.meta["landsat_scenes"],
        "population_source": engine.meta["population_source"],
    }


@app.get("/api/grid")
def grid():
    """Observed surface temperature, int16 tenths of a degree, row 0 = north; -32768 = no data."""
    a = np.where(np.isfinite(engine.obs), np.round(engine.obs * 10), -32768).astype("<i2")
    return Response(a.tobytes(), media_type="application/octet-stream")


@app.post("/api/scenario")
def scenario(body: ScenarioIn):
    try:
        return engine.scenario([s.model_dump() for s in body.shapes], body.storm_mm)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/explain")
def explain(lat: float, lon: float):
    try:
        return engine.explain(lat, lon)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/best-spots")
def best_spots(bbox: str | None = Query(None, description="south,west,north,east")):
    box = [float(v) for v in bbox.split(",")] if bbox else None
    return engine.best_spots(box)


app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")

"""Shared settings for the CoolCity AI grid, model and API."""
import math
import os
from pathlib import Path

from rasterio.transform import from_origin

ROOT = Path(__file__).resolve().parents[1]
DATA = Path(os.environ.get("COOLCITY_DATA", ROOT / "data"))
CACHE = DATA / "cache"
STATIC_DIR = ROOT / "app" / "static"

# Study area: Jaipur city and its edges (lon/lat, WGS84).
WEST, EAST = 75.68, 75.93
SOUTH, NORTH = 26.78, 27.03

# Cell size in degrees: about 30 m x 30 m at Jaipur's latitude.
DX = 0.0003
DY = 0.00027
W = round((EAST - WEST) / DX)
H = round((NORTH - SOUTH) / DY)
TRANSFORM = from_origin(WEST, NORTH, DX, DY)

_LAT0 = math.radians((NORTH + SOUTH) / 2)
DX_M = DX * 111_320 * math.cos(_LAT0)   # metres per cell, east-west
DY_M = DY * 110_850                     # metres per cell, north-south
CELL_AREA_M2 = DX_M * DY_M

# Analysis settings, matching the project document.
ZONE_M = 300          # effect reported inside the shape and up to 300 m around it
STORM_MM = 100        # design storm: an IMD "heavy rain" day (64.5 to 115.5 mm)
LAKE_DEPTH_M = 1.5    # storage depth assumed for a new lake or pond


def cell_of(lat: float, lon: float):
    """Row and column of the cell that contains a point, or None if outside."""
    r = int((NORTH - lat) / DY)
    c = int((lon - WEST) / DX)
    if 0 <= r < H and 0 <= c < W:
        return r, c
    return None


def latlon_of(r: float, c: float):
    """Centre of a cell as (lat, lon)."""
    return NORTH - (r + 0.5) * DY, WEST + (c + 0.5) * DX

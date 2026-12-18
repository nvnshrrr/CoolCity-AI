"""Build the Jaipur 30 m grid from open satellite data.

Sources (all free, read from Microsoft Planetary Computer without an account):
  - Landsat 8/9 Collection 2 Level-2: land-surface temperature, NDVI, NDBI, NDWI
  - ESA WorldCover 2021 (10 m): land-cover shares per 30 m cell
  - Copernicus DEM GLO-30: elevation and slope
  - Meta High Resolution Settlement Layer (about 30 m, AWS open data): residents,
    with WorldPop 2020 (100 m) as the fallback

Every download is cached in data/cache, so a dropped connection only costs the
current file: run the script again and it carries on.

Usage:  python pipeline/build_grid.py [--scenes 10] [--skip-pop]
"""
import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np
import rasterio
from rasterio.enums import Resampling
from rasterio.transform import from_origin
from rasterio.vrt import WarpedVRT
from scipy import ndimage

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.config import (CACHE, DATA, DX, DX_M, DY, DY_M, EAST, H, NORTH, SOUTH,  # noqa: E402
                        TRANSFORM, W, WEST)

STAC_URL = "https://planetarycomputer.microsoft.com/api/stac/v1"
BBOX = [WEST, SOUTH, EAST, NORTH]
HRSL_URL = ("https://dataforgood-fb-data.s3.amazonaws.com/hrsl-cogs/hrsl_general/"
            "hrsl_general-latest.vrt")
WORLDPOP_URL = ("https://data.worldpop.org/GIS/Population/Global_2000_2020_Constrained/"
                "2020/BSGM/IND/ind_ppp_2020_constrained.tif")

GDAL_ENV = dict(
    GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR",
    GDAL_HTTP_MAX_RETRY=8,
    GDAL_HTTP_RETRY_DELAY=3,
    GDAL_HTTP_TIMEOUT=90,
    GDAL_HTTP_CONNECTTIMEOUT=30,
    GDAL_HTTP_MULTIRANGE="YES",
    VSI_CACHE=True,
)

# Landsat Collection 2 Level-2 scale factors.
SR_SCALE, SR_OFFSET = 0.0000275, -0.2
ST_SCALE, ST_OFFSET = 0.00341802, 149.0
# QA_PIXEL bits to reject: fill (0), dilated cloud (1), cloud (3), shadow (4), snow (5).
QA_BAD = 0b111011


def log(msg):
    print(time.strftime("%H:%M:%S"), msg, flush=True)


def stac():
    import planetary_computer
    import pystac_client
    return pystac_client.Client.open(STAC_URL, modifier=planetary_computer.sign_inplace, timeout=60)


def warp_read(href, resampling, transform=TRANSFORM, shape=(H, W), src_nodata=None, nodata=0):
    """Read a remote raster reprojected onto our grid (only the needed window is fetched)."""
    for attempt in range(4):
        try:
            with rasterio.open(href) as src:
                sn = src.nodata if src_nodata is None else src_nodata
                with WarpedVRT(src, crs="EPSG:4326", transform=transform, width=shape[1],
                               height=shape[0], resampling=resampling,
                               src_nodata=sn, nodata=nodata) as vrt:
                    return vrt.read(1)
        except rasterio.errors.RasterioIOError as e:
            if attempt == 3:
                raise
            log(f"  read failed ({e}); retrying in {10 * (attempt + 1)} s")
            time.sleep(10 * (attempt + 1))


def ratio(a, b):
    with np.errstate(divide="ignore", invalid="ignore"):
        return (a - b) / (a + b)


# ---------------------------------------------------------------- Landsat
def landsat_items(n_scenes):
    import planetary_computer
    import pystac
    listing = CACHE / "landsat_items.json"
    if listing.exists():
        items = [pystac.Item.from_dict(d) for d in json.loads(listing.read_text())]
    else:
        items = []
        for year in (2023, 2024, 2025):
            log(f"Landsat: searching April to mid-June {year}")
            for attempt in range(4):
                try:
                    search = stac().search(
                        collections=["landsat-c2-l2"], bbox=BBOX,
                        datetime=f"{year}-04-01/{year}-06-15",
                        query={"eo:cloud_cover": {"lt": 10},
                               "platform": {"in": ["landsat-8", "landsat-9"]}},
                    )
                    items += list(search.items())
                    break
                except Exception as e:
                    if attempt == 3:
                        raise
                    log(f"  search failed ({e}); retrying")
                    time.sleep(10)
        listing.write_text(json.dumps([it.to_dict() for it in items]))
    items = [planetary_computer.sign(it) for it in items]   # fresh download tokens

    # Prefer scenes whose footprint covers the whole study area, then the clearest.
    def covers(it):
        b = it.bbox
        return b[0] <= WEST and b[1] <= SOUTH and b[2] >= EAST and b[3] >= NORTH
    items.sort(key=lambda it: (not covers(it), it.properties.get("eo:cloud_cover", 100)))
    log(f"Landsat: {len(items)} clear pre-monsoon scenes found; using {min(n_scenes, len(items))}")
    return items[:n_scenes]


def landsat_scene(item):
    out = CACHE / f"landsat_{item.id}.npz"
    if out.exists():
        return dict(np.load(out))
    a = item.assets
    log(f"  reading {item.id} ({item.properties['datetime'][:10]}, "
        f"cloud {item.properties.get('eo:cloud_cover', '?')}%)")
    qa = warp_read(a["qa_pixel"].href, Resampling.nearest, src_nodata=1)
    bad = (qa == 0) | ((qa & QA_BAD) != 0)
    bands = {}
    for key in ("lwir11", "red", "green", "nir08", "swir16"):
        dn = warp_read(a[key].href, Resampling.bilinear).astype(np.float32)
        dn[(dn == 0) | bad] = np.nan
        bands[key] = dn
    lst = bands["lwir11"] * ST_SCALE + ST_OFFSET - 273.15
    red, green, nir, swir = (bands[k] * SR_SCALE + SR_OFFSET for k in ("red", "green", "nir08", "swir16"))
    res = dict(lst=lst.astype(np.float32),
               ndvi=ratio(nir, red).astype(np.float32),
               ndbi=ratio(swir, nir).astype(np.float32),
               ndwi=ratio(green, nir).astype(np.float32))
    np.savez_compressed(out, **res)
    return res


def build_landsat(n_scenes):
    stacks = {k: [] for k in ("lst", "ndvi", "ndbi", "ndwi")}
    used = []
    for it in landsat_items(n_scenes):
        s = landsat_scene(it)
        valid = np.isfinite(s["lst"]).mean()
        if valid < 0.3:
            log(f"  skipped {it.id}: only {valid:.0%} of the area is clear")
            continue
        used.append({"id": it.id, "date": it.properties["datetime"][:10], "clear": round(float(valid), 3)})
        for k in stacks:
            stacks[k].append(s[k])
    if not used:
        raise SystemExit("No usable Landsat scenes.")
    log(f"Landsat: median composite of {len(used)} scenes")
    comp = {k: np.nanmedian(np.stack(v), axis=0).astype(np.float32) for k, v in stacks.items()}
    return comp, used


# ---------------------------------------------------------------- WorldCover
WC_GROUPS = {
    "frac_tree": [10],
    "frac_lowveg": [20, 30],
    "frac_crop": [40],
    "frac_built": [50],
    "frac_bare": [60],
    "frac_water": [80, 90],
}


def build_worldcover():
    out = CACHE / "worldcover.npz"
    if out.exists():
        return dict(np.load(out))
    items = list(stac().search(collections=["esa-worldcover"], bbox=BBOX,
                               datetime="2021-01-01/2021-12-31").items())
    log(f"WorldCover: {len(items)} tile(s)")
    fine_t = from_origin(WEST, NORTH, DX / 3, DY / 3)
    lc = np.zeros((H * 3, W * 3), np.uint8)
    for it in items:
        part = warp_read(it.assets["map"].href, Resampling.nearest, transform=fine_t,
                         shape=(H * 3, W * 3), src_nodata=0)
        lc = np.where(lc == 0, part, lc)
    blocks = lc.reshape(H, 3, W, 3)
    res = {k: np.isin(blocks, v).mean(axis=(1, 3)).astype(np.float32) for k, v in WC_GROUPS.items()}
    res["lc_valid"] = (blocks > 0).mean(axis=(1, 3)).astype(np.float32)
    np.savez_compressed(out, **res)
    return res


# ---------------------------------------------------------------- Elevation
def build_dem():
    out = CACHE / "dem.npz"
    if out.exists():
        return dict(np.load(out))
    items = list(stac().search(collections=["cop-dem-glo-30"], bbox=BBOX).items())
    log(f"Copernicus DEM: {len(items)} tile(s)")
    elev = np.full((H, W), np.nan, np.float32)
    for it in items:
        part = warp_read(it.assets["data"].href, Resampling.bilinear, nodata=-9999).astype(np.float32)
        part[part <= -9000] = np.nan
        elev = np.where(np.isnan(elev), part, elev)
    gy, gx = np.gradient(np.nan_to_num(elev, nan=float(np.nanmedian(elev))), DY_M, DX_M)
    slope = np.degrees(np.arctan(np.hypot(gx, gy))).astype(np.float32)
    res = dict(elev=elev, slope=slope)
    np.savez_compressed(out, **res)
    return res


# ---------------------------------------------------------------- Population
def build_population(frac_built, skip):
    out = CACHE / "population.npz"
    if out.exists():
        z = np.load(out)
        return z["pop"], str(z["source"])
    pop, source = None, ""
    sources = [
        (HRSL_URL, "Meta High Resolution Settlement Layer (about 30 m)"),
        (WORLDPOP_URL, "WorldPop 2020 constrained (100 m)"),
    ]
    for url, name in ([] if skip else sources):
        try:
            log(f"Population: reading the Jaipur window of {name}")
            with rasterio.Env(**GDAL_ENV):
                with rasterio.open("/vsicurl/" + url) as src:
                    rx, ry = abs(src.res[0]), abs(src.res[1])
                    nd = src.nodata
                dens = warp_read("/vsicurl/" + url, Resampling.bilinear, src_nodata=nd,
                                 nodata=-1).astype(np.float32)
            dens[~np.isfinite(dens) | (dens < 0)] = 0
            pop = dens * (DX * DY) / (rx * ry)      # people per source pixel -> per grid cell
            source = name
            log(f"  {pop.sum():,.0f} residents in the study area")
            break
        except Exception as e:  # blocked network or format problem: try the next source
            log(f"  failed: {e}")
    if pop is None:
        # Fallback: spread Jaipur's estimated urban population over built-up land.
        total = 4_000_000
        pop = frac_built / frac_built.sum() * total
        source = "Estimate: 4.0 million residents spread over built-up land (population layers not loaded)"
    pop = pop.astype(np.float32)
    np.savez_compressed(out, pop=pop, source=np.array(source))
    return pop, source


# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--scenes", type=int, default=10)
    ap.add_argument("--skip-pop", action="store_true")
    args = ap.parse_args()
    CACHE.mkdir(parents=True, exist_ok=True)
    log(f"Grid: {H} rows x {W} columns ({H * W:,} cells of about {DX_M:.0f} m x {DY_M:.0f} m)")

    with rasterio.Env(**GDAL_ENV):
        wc = build_worldcover()
        dem = build_dem()
        ls, scenes = build_landsat(args.scenes)
    pop, pop_source = build_population(wc["frac_built"], args.skip_pop)

    water = wc["frac_water"] >= 0.5
    if water.any():
        dist_water = ndimage.distance_transform_edt(~water, sampling=(DY_M, DX_M))
    else:
        dist_water = np.full((H, W), 5000.0)
    dist_water = np.minimum(dist_water, 5000).astype(np.float32)

    grid = dict(**ls, **{k: v for k, v in wc.items() if k != "lc_valid"}, **dem,
                dist_water=dist_water, pop=pop)
    np.savez_compressed(DATA / "grid.npz", **grid)
    meta = dict(
        bounds=dict(west=WEST, east=EAST, south=SOUTH, north=NORTH),
        shape=[H, W], dx=DX, dy=DY, cell_m=[round(DX_M, 1), round(DY_M, 1)],
        landsat_scenes=scenes, population_source=pop_source,
        lst_stats={p: round(float(np.nanpercentile(ls["lst"], p)), 2) for p in (2, 50, 98)},
        clear_share=round(float(np.isfinite(ls["lst"]).mean()), 3),
        built=time.strftime("%Y-%m-%d %H:%M"),
    )
    (DATA / "grid_meta.json").write_text(json.dumps(meta, indent=2))
    log(f"Saved data/grid.npz. Surface temperature 2/50/98th percentile: {meta['lst_stats']} °C")


if __name__ == "__main__":
    main()

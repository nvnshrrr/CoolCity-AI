"""CoolCity AI engine: features, heat model, scenarios, runoff, explanations, best spots."""
import json
import math
import threading

import numpy as np
from rasterio import features as rfeatures
from scipy import ndimage

from .config import (CELL_AREA_M2, DATA, DX_M, DY_M, H, LAKE_DEPTH_M, STORM_MM, TRANSFORM, W,
                     ZONE_M, cell_of, latlon_of)

# ---------------------------------------------------------------- features
BASE = ["ndvi", "ndbi", "ndwi", "frac_tree", "frac_lowveg", "frac_crop", "frac_built",
        "frac_bare", "frac_water"]
STATIC = ["elev", "slope", "dist_water"]
WINDOWS = {"90": 3, "300": 11}           # neighbourhood averages: 90 m and 300 m (in cells)
FEATURES = BASE + [f"{b}_{s}" for s in WINDOWS for b in BASE] + STATIC
HALO = max(WINDOWS.values()) // 2 + 1     # extra cells needed around a window for the filters
ZONE_CELLS = math.ceil(ZONE_M / min(DX_M, DY_M))

TYPES = {
    "park": "Park",
    "lake": "Lake",
    "buildings": "Buildings",
    "road": "Road / flyover",
}

# SCS curve numbers, hydrologic soil group B (TR-55), per land-cover share.
CN_CLASS = {"frac_tree": 55, "frac_lowveg": 61, "frac_crop": 78, "frac_built": 92,
            "frac_bare": 86, "frac_water": 98}
CN_TYPE = {"park": 61, "lake": None, "buildings": 92, "road": 98}   # lake stores its own rain


def load_grid():
    z = np.load(DATA / "grid.npz")
    return {k: z[k] for k in z.files}


def fill_layers(g):
    """Model inputs with gaps filled (cloud gaps in indices -> median, shares -> 0)."""
    out = {}
    for k in BASE + STATIC:
        a = g[k].astype(np.float32).copy()
        m = ~np.isfinite(a)
        if m.any():
            a[m] = 0.0 if k.startswith("frac_") else float(np.nanmedian(a))
        out[k] = a
    return out


def feature_stack(layers):
    cols = [layers[b] for b in BASE]
    for size in WINDOWS.values():
        cols += [ndimage.uniform_filter(layers[b], size=size, mode="nearest") for b in BASE]
    cols += [layers[s] for s in STATIC]
    return np.stack(cols, axis=-1)


def scs_runoff_mm(p_mm, cn):
    cn = np.clip(np.asarray(cn, dtype=np.float64), 30, 99.9)
    s = 25400.0 / cn - 254.0
    ia = 0.2 * s
    return np.where(p_mm > ia, (p_mm - ia) ** 2 / (p_mm + 0.8 * s), 0.0)


def curve_numbers(layers):
    total = sum(layers[k] for k in CN_CLASS)
    cn = sum(layers[k] * v for k, v in CN_CLASS.items())
    return np.where(total > 0.05, cn / np.maximum(total, 1e-6), 80.0).astype(np.float32)


# ---------------------------------------------------------------- engine
class Engine:
    def __init__(self):
        import xgboost as xgb
        g = load_grid()
        self.meta = json.loads((DATA / "grid_meta.json").read_text())
        self.metrics = json.loads((DATA / "metrics.json").read_text())
        self.obs = g["lst"]
        self.pop = np.nan_to_num(g["pop"]).astype(np.float32)
        self.layers = fill_layers(g)
        self.booster = xgb.Booster()
        self.booster.load_model(str(DATA / "model.json"))
        self.booster.set_param({"nthread": 0})
        self.X = feature_stack(self.layers)
        self.base_pred = self._predict(self.X.reshape(-1, len(FEATURES))).reshape(H, W)
        self.presets = self._presets()
        self.cn = curve_numbers(self.layers)
        self._spots_lock = threading.Lock()
        self._spots = None

    def _predict(self, X):
        return self.booster.inplace_predict(np.ascontiguousarray(X, dtype=np.float32))

    # Typical surface values of each drawable land type, taken from real Jaipur cells.
    def _presets(self):
        L = self.layers

        def median_of(mask):
            return {b: float(np.median(L[b][mask])) for b in BASE}

        def pick(mask, key, pct, min_cells=200):
            """Cells matching `mask`; if too few, the top `pct` percent of `key` instead."""
            if mask.sum() >= min_cells:
                return mask
            return L[key] >= np.percentile(L[key], 100 - pct)

        # Park = a well-watered city park with dense trees (like Central Park or Ram Niwas
        # Bagh): green cells inside built-up areas. Jaipur's scrub hills are green too, but
        # dry and hot in summer, so they are left out.
        urban = ndimage.uniform_filter(L["frac_built"], size=11) >= 0.3
        park = median_of(pick(urban & (L["ndvi"] >= 0.5), "ndvi", 1))
        lake = median_of(pick(L["frac_water"] >= 0.9, "ndwi", 0.5, min_cells=50))
        built = pick(L["frac_built"] >= 0.9, "frac_built", 3)
        buildings = median_of(built)
        paved = built & (L["ndvi"] <= np.percentile(L["ndvi"][built], 10))
        road = median_of(paved)
        road.update(frac_built=1.0, frac_tree=0.0, frac_lowveg=0.0, frac_crop=0.0,
                    frac_bare=0.0, frac_water=0.0)
        return {"park": park, "lake": lake, "buildings": buildings, "road": road}

    # ------------------------------------------------------------ scenario
    def rasterize(self, coords):
        """coords: [[lat, lon], ...] -> boolean mask over the grid."""
        ring = [(lon, lat) for lat, lon in coords]
        if len(ring) < 3:
            raise ValueError("A shape needs at least 3 points.")
        if ring[0] != ring[-1]:
            ring.append(ring[0])
        geom = {"type": "Polygon", "coordinates": [ring]}
        mask = rfeatures.rasterize([(geom, 1)], out_shape=(H, W), transform=TRANSFORM,
                                   fill=0, dtype="uint8").astype(bool)
        if not mask.any():   # very small shape: take every cell it touches
            mask = rfeatures.rasterize([(geom, 1)], out_shape=(H, W), transform=TRANSFORM,
                                       fill=0, dtype="uint8", all_touched=True).astype(bool)
        return mask

    def _simulate(self, changes, window=None):
        """changes: list of (type, mask in window coords). Returns zone results in window coords."""
        (r0, r1, c0, c1) = window
        L = {k: self.layers[k][r0:r1, c0:c1].copy() for k in BASE + STATIC}
        union = np.zeros((r1 - r0, c1 - c0), bool)
        lake = np.zeros_like(union)
        for kind, m in changes:
            for b in BASE:
                L[b][m] = self.presets[kind][b]
            union |= m
            if kind == "lake":
                lake |= m
        if lake.any():
            d = ndimage.distance_transform_edt(~lake, sampling=(DY_M, DX_M)).astype(np.float32)
            L["dist_water"] = np.minimum(L["dist_water"], d)
        dist = ndimage.distance_transform_edt(~union, sampling=(DY_M, DX_M))
        zone = dist <= ZONE_M
        X = feature_stack(L)[zone]
        new = self._predict(X)
        base = self.base_pred[r0:r1, c0:c1][zone]
        return union, zone, new - base

    def _window(self, mask):
        rows = np.flatnonzero(mask.any(axis=1))
        cols = np.flatnonzero(mask.any(axis=0))
        pad = ZONE_CELLS + HALO + 1
        return (max(0, rows[0] - pad), min(H, rows[-1] + 1 + pad),
                max(0, cols[0] - pad), min(W, cols[-1] + 1 + pad))

    def scenario(self, shapes, storm_mm=STORM_MM):
        if not shapes:
            raise ValueError("Draw at least one shape.")
        masks = []
        for s in shapes:
            if s["type"] not in TYPES:
                raise ValueError(f"Unknown type {s['type']}")
            masks.append((s["type"], self.rasterize(s["coords"])))
        union_full = np.zeros((H, W), bool)
        for _, m in masks:
            union_full |= m
        if not union_full.any():
            raise ValueError("The shape is outside the Jaipur study area.")
        win = self._window(union_full)
        r0, r1, c0, c1 = win
        changes = [(k, m[r0:r1, c0:c1]) for k, m in masks]
        union, zone, dT = self._simulate(changes, win)

        zr, zc = np.nonzero(zone)
        idx = (zr + r0) * W + (zc + c0)
        inside = union[zone]
        pop_zone = self.pop[r0:r1, c0:c1][zone]
        affected = np.abs(dT) >= 0.1

        # Runoff for the design storm, over the changed cells (later shapes win, as above).
        final_type = np.full(union.shape, "", dtype=object)
        for k, m in changes:
            final_type[m] = k
        cn_before = self.cn[r0:r1, c0:c1][union]
        q_before = scs_runoff_mm(storm_mm, cn_before)
        types_in = final_type[union]
        q_after = np.empty_like(q_before)
        for k in TYPES:
            sel = types_in == k
            if sel.any():
                q_after[sel] = 0.0 if CN_TYPE[k] is None else scs_runoff_mm(storm_mm, CN_TYPE[k])
        to_litres = CELL_AREA_M2 / 1000.0 * 1000.0   # mm over a cell -> m3 -> litres
        before_l = float(q_before.sum() * to_litres)
        after_l = float(q_after.sum() * to_litres)
        lake_cells = int((types_in == "lake").sum())

        per_shape = []
        for (k, m), s in zip(changes, shapes):
            sel = m[zone]
            per_shape.append({
                "type": k, "label": TYPES[k],
                "area_ha": round(float(m.sum() * CELL_AREA_M2 / 1e4), 2),
                "dT_inside": round(float(dT[sel].mean()), 2) if sel.any() else None,
            })

        def mean(a):
            return round(float(a.mean()), 2) if a.size else None

        return {
            "cells": {"idx": idx.tolist(), "dT": np.round(dT, 2).tolist()},
            "summary": {
                "area_ha": round(float(union.sum() * CELL_AREA_M2 / 1e4), 2),
                "dT_inside": mean(dT[inside]),
                "dT_around": mean(dT[~inside]),
                "dT_zone": mean(dT),
                "max_cooling": round(float(min(dT.min(), 0)), 2),
                "max_warming": round(float(max(dT.max(), 0)), 2),
                "residents_zone": int(pop_zone.sum()),
                "residents_affected": int(pop_zone[affected].sum()),
                "storm_mm": storm_mm,
                "runoff_before_l": round(before_l),
                "runoff_after_l": round(after_l),
                "runoff_change_pct": round((after_l - before_l) / before_l * 100, 1) if before_l > 0 else None,
                "lake_storage_l": round(lake_cells * CELL_AREA_M2 * LAKE_DEPTH_M * 1000),
            },
            "shapes": per_shape,
        }

    # ------------------------------------------------------------ explain
    GROUP_OF = {
        "ndbi": "Built-up surfaces", "frac_built": "Built-up surfaces",
        "ndvi": "Greenery", "frac_tree": "Greenery", "frac_lowveg": "Greenery",
        "frac_bare": "Bare soil", "frac_crop": "Farmland",
        "ndwi": "Water", "frac_water": "Water", "dist_water": "Water",
        "elev": "Terrain", "slope": "Terrain",
    }

    @staticmethod
    def _base_name(name):
        for s in WINDOWS:
            if name.endswith("_" + s):
                return name[: -len(s) - 1]
        return name

    def explain(self, lat, lon):
        import xgboost as xgb
        rc = cell_of(lat, lon)
        if rc is None:
            raise ValueError("That point is outside the Jaipur study area.")
        r, c = rc
        x = self.X[r, c][None, :].astype(np.float32)
        contrib = self.booster.predict(xgb.DMatrix(x, feature_names=FEATURES), pred_contribs=True)[0]
        f = dict(zip(FEATURES, (float(v) for v in x[0])))
        group_sum = {}
        for name, v in zip(FEATURES, contrib[:-1]):
            g = self.GROUP_OF[self._base_name(name)]
            group_sum[g] = group_sum.get(g, 0.0) + float(v)
        green300 = (f["frac_tree_300"] + f["frac_lowveg_300"]) * 100
        detail = {
            "Built-up surfaces": f"{f['frac_built_300'] * 100:.0f}% built-up within 300 m",
            "Greenery": f"{green300:.0f}% green cover within 300 m (NDVI {f['ndvi']:.2f} here)",
            "Bare soil": f"{f['frac_bare_300'] * 100:.0f}% bare soil within 300 m",
            "Farmland": f"{f['frac_crop_300'] * 100:.0f}% farmland within 300 m",
            "Water": f"nearest water body about {f['dist_water']:.0f} m away"
                     if f["dist_water"] < 5000 else "no water body within 5 km",
            "Terrain": f"elevation {f['elev']:.0f} m, slope {f['slope']:.1f}°",
        }
        b300 = f["frac_built_300"]
        if group_sum.get("Built-up surfaces", 0) > 0 and b300 < 0.5:
            detail["Built-up surfaces"] = (f"only {b300 * 100:.0f}% built-up within 300 m; in Jaipur's "
                                           "summer, open dry ground heats up more than buildings")
        elif group_sum.get("Built-up surfaces", 0) < 0 and b300 >= 0.5:
            detail["Built-up surfaces"] = (f"{b300 * 100:.0f}% built-up within 300 m; buildings shade "
                                           "the ground and stay cooler than open dry land")
        reasons = sorted(({"factor": g, "effect": round(v, 2), "detail": detail[g]}
                          for g, v in group_sum.items()), key=lambda d: -abs(d["effect"]))
        lat_c, lon_c = latlon_of(r, c)
        obs = self.obs[r, c]
        return {
            "lat": round(lat_c, 5), "lon": round(lon_c, 5),
            "observed": None if not np.isfinite(obs) else round(float(obs), 1),
            "predicted": round(float(self.base_pred[r, c]), 1),
            "city_average": round(float(contrib[-1]), 1),
            "residents": round(float(self.pop[r, c]), 1),
            "reasons": reasons,
        }

    # ------------------------------------------------------------ best spots
    SPOT_SIZE = 5          # 5 x 5 cells, about 150 m x 150 m (2.2 ha) pocket park
    SPOT_STEP = 8          # candidate every 8 cells (about 240 m)

    def _score_candidates(self):
        cache = DATA / "spot_candidates.json"
        model_time = (DATA / "model.json").stat().st_mtime
        if cache.exists():
            data = json.loads(cache.read_text())
            if data.get("model_time") == model_time:
                return data["candidates"]
        L = self.layers
        k = self.SPOT_SIZE
        open_land = ndimage.uniform_filter(L["frac_bare"] + L["frac_lowveg"] + L["frac_crop"], size=k)
        water = ndimage.uniform_filter(L["frac_water"], size=k)
        urban = ndimage.uniform_filter(L["frac_built"], size=11)
        half = k // 2
        cands = []
        pad = ZONE_CELLS + HALO + half + 1
        for r in range(pad, H - pad, self.SPOT_STEP):
            for c in range(pad, W - pad, self.SPOT_STEP):
                if open_land[r, c] >= 0.6 and water[r, c] < 0.1 and urban[r, c] >= 0.25 \
                        and np.isfinite(self.obs[r, c]):
                    cands.append((r, c))
        out = []
        for r, c in cands:
            win = (r - pad, r + pad + 1, c - pad, c + pad + 1)
            m = np.zeros((2 * pad + 1, 2 * pad + 1), bool)
            m[pad - half:pad + half + 1, pad - half:pad + half + 1] = True
            union, zone, dT = self._simulate([("park", m)], win)
            popz = self.pop[win[0]:win[1], win[2]:win[3]][zone]
            cooling = np.clip(-dT, 0, None)
            lat, lon = latlon_of(r, c)
            out.append({
                "lat": round(lat, 5), "lon": round(lon, 5),
                "score": round(float((cooling * popz).sum()), 1),
                "dT_inside": round(float(dT[union[zone]].mean()), 2),
                "dT_zone": round(float(dT.mean()), 2),
                "residents": int(popz[dT <= -0.1].sum()),
            })
        cache.write_text(json.dumps({"model_time": model_time, "candidates": out}))
        return out

    def best_spots(self, bbox=None, n=5, min_gap_m=600):
        with self._spots_lock:
            if self._spots is None:
                self._spots = self._score_candidates()
        cands = self._spots
        if bbox:
            s, w, nth, e = bbox
            cands = [c for c in cands if s <= c["lat"] <= nth and w <= c["lon"] <= e]
        cands = sorted(cands, key=lambda d: -d["score"])
        chosen = []
        for c in cands:
            if c["score"] <= 0:
                break
            if all(_dist_m(c, o) >= min_gap_m for o in chosen):
                chosen.append(c)
            if len(chosen) == n:
                break
        area_ha = round(self.SPOT_SIZE ** 2 * CELL_AREA_M2 / 1e4, 1)
        return {"spots": chosen, "park_area_ha": area_ha, "candidates_checked": len(cands)}


def _dist_m(a, b):
    dy = (a["lat"] - b["lat"]) * 110_850
    dx = (a["lon"] - b["lon"]) * 111_320 * math.cos(math.radians(a["lat"]))
    return math.hypot(dx, dy)

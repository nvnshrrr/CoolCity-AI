"""Train the XGBoost heat model on the Jaipur grid and record its accuracy.

Validation uses a spatial block split: the city is cut into 3 km x 3 km blocks and
20% of the blocks are held out, so the score shows how well the model predicts
places it has never seen (a random split would flatter it, because neighbouring
cells look alike).

The final model is then retrained on every cell and saved to data/model.json.
Usage:  python pipeline/train_model.py
"""
import json
import sys
import time
from pathlib import Path

import numpy as np
import xgboost as xgb

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.config import DATA, H, W  # noqa: E402
from app.engine import FEATURES, feature_stack, fill_layers, load_grid  # noqa: E402

PARAMS = dict(
    objective="reg:squarederror", tree_method="hist", max_depth=8, learning_rate=0.05,
    subsample=0.8, colsample_bytree=0.8, min_child_weight=20, reg_lambda=2.0, nthread=0,
)
ROUNDS = 700
BLOCK = 100          # cells per block side (about 3 km)


def log(msg):
    print(time.strftime("%H:%M:%S"), msg, flush=True)


def main():
    g = load_grid()
    y_full = g["lst"]
    X_full = feature_stack(fill_layers(g))
    ok = np.isfinite(y_full) & np.isfinite(g["ndvi"])
    rows, cols = np.nonzero(ok)
    X = X_full[ok]
    y = y_full[ok]
    log(f"{len(y):,} clear cells, {len(FEATURES)} features")

    block = (rows // BLOCK) * (W // BLOCK + 1) + (cols // BLOCK)
    rng = np.random.default_rng(7)
    blocks = np.unique(block)
    test_blocks = rng.choice(blocks, size=max(1, int(len(blocks) * 0.2)), replace=False)
    test = np.isin(block, test_blocks)
    log(f"Spatial split: {len(blocks)} blocks, {len(test_blocks)} held out "
        f"({test.sum():,} test cells)")

    dtrain = xgb.DMatrix(X[~test], label=y[~test], feature_names=FEATURES)
    dtest = xgb.DMatrix(X[test], label=y[test], feature_names=FEATURES)
    t0 = time.time()
    model = xgb.train(PARAMS, dtrain, ROUNDS)
    pred = model.predict(dtest)
    err = pred - y[test]
    r2 = 1 - (err ** 2).sum() / ((y[test] - y[test].mean()) ** 2).sum()
    mae = float(np.abs(err).mean())
    rmse = float(np.sqrt((err ** 2).mean()))
    log(f"Held-out blocks: R² = {r2:.3f}, mean error = {mae:.2f} °C, RMSE = {rmse:.2f} °C "
        f"({time.time() - t0:.0f} s)")

    # Most useful features (total gain), grouped for the deck.
    gain = model.get_score(importance_type="total_gain")
    total = sum(gain.values())
    top = sorted(((k, v / total) for k, v in gain.items()), key=lambda kv: -kv[1])[:10]

    log("Retraining on all cells for the app")
    final = xgb.train(PARAMS, xgb.DMatrix(X, label=y, feature_names=FEATURES), ROUNDS)
    final.save_model(str(DATA / "model.json"))

    metrics = dict(
        r2=round(float(r2), 3), mae_c=round(mae, 2), rmse_c=round(rmse, 2),
        n_cells=int(len(y)), n_test=int(test.sum()), blocks=int(len(blocks)),
        held_out_blocks=int(len(test_blocks)), block_km=round(BLOCK * 0.03, 1),
        features=FEATURES, rounds=ROUNDS, params=PARAMS,
        top_features=[{"feature": k, "share": round(v, 3)} for k, v in top],
        lst_mean=round(float(y.mean()), 2), lst_std=round(float(y.std()), 2),
        trained=time.strftime("%Y-%m-%d %H:%M"),
    )
    (DATA / "metrics.json").write_text(json.dumps(metrics, indent=2))
    log("Saved data/model.json and data/metrics.json")

    log("Scoring best-spot candidates (cached for the app)")
    from app.engine import Engine
    t0 = time.time()
    eng = Engine()
    spots = eng.best_spots()
    log(f"Best spots ready: {spots['candidates_checked']} candidate sites ({time.time() - t0:.0f} s)")
    for s in spots["spots"]:
        log(f"  {s['lat']}, {s['lon']}: {s['dT_inside']} °C inside, "
            f"{s['residents']:,} residents cooled")


if __name__ == "__main__":
    main()

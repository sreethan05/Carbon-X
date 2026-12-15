"""Honest biodiversity + SOC model training with spatial block CV + quantile regression.

Key improvements over v2:
1. **Spatial Block Cross-Validation** — leaves out entire spatial blocks (50km × 50km)
   to prevent spatial autocorrelation leakage that inflates R².
2. **Quantile Regression** — predicts P10/P50/P90 for uncertainty intervals
   that feed directly into credit_engine.ci90.
3. **Dual targets** — biodiversity (log1p species richness) + SOC (tCO2e/ha from SoilGrids).
4. **Model card** — honest metrics including spatial CV scores and quantile coverage.
"""
import json
import math
import os
import time
import warnings
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import GradientBoostingRegressor, RandomForestRegressor
from sklearn.linear_model import QuantileRegressor
from sklearn.metrics import mean_absolute_error, r2_score
from sklearn.model_selection import train_test_split
from sklearn.preprocessing import StandardScaler, MinMaxScaler

# ─── Config ───
DATA_DIR = Path(__file__).resolve().parent / "data"
if not DATA_DIR.exists():
    DATA_DIR = Path(__file__).resolve().parents[1] / "data"
ARTIFACTS_DIR = Path(__file__).resolve().parents[1] / "backend" / "ml" / "models"
ARTIFACTS_DIR.mkdir(parents=True, exist_ok=True)

# Feature columns (must match extract_features.py output)
FEATURE_COLS = [
    # Core S2 (8)
    "NDVI", "NDWI", "SAVI", "B4", "B8", "B11", "NDVI_STD", "B8_VAR",
    # Red-edge (3)
    "NDRE", "IRECI", "CIre",
    # Seasonal (3)
    "KHARIF_NDVI", "RABI_NDVI", "SEASONAL_CONTRAST",
    # Heterogeneity (1)
    "NDVI_RANGE",
    # Phenology (4)
    "NDVI_AMPLITUDE", "NDVI_INTEGRAL", "SOS_DOY", "EOS_DOY",
    # Terrain (3)
    "ELEVATION", "SLOPE", "ASPECT",
    # SAR (4)
    "S1_VV", "S1_VH", "S1_VV_VH_RATIO", "S1_VV_STD",
    # GEDI (2)
    "GEDI_RH98", "GEDI_AGBD",
    # SoilGrids prior (5)
    "SOILGRIDS_SOC_MEAN", "SOILGRIDS_SOC_STOCK",
    "SOILGRIDS_SOC_Q05", "SOILGRIDS_SOC_Q50", "SOILGRIDS_SOC_Q95",
]

# Always-available spaceborne predictors (19 S2 + 3 Terrain + 4 SAR = 26)
# GEDI is sparse orbital LiDAR and SOILGRIDS_* must NEVER enter SOC features.
CORE_RS_FEATURES = FEATURE_COLS[:26]
BIO_FEATURE_COLS = list(CORE_RS_FEATURES)
SOC_FEATURE_COLS = list(CORE_RS_FEATURES)

BLOCK_SIZE_DEG = 0.5
NDVI_MIN, NDVI_MAX = 0.02, 0.95
FEATURE_CONFIG_PATH = Path(__file__).resolve().parents[1] / "backend" / "ml" / "config" / "feature_config.json"

# Feature columns that were backfilled (with stand-in values) because the
# extraction CSV did not contain them. Recorded in the model card; the serving
# quality gate refuses models trained on backfilled inputs.
BACKFILLED: dict = {}


def _sanitize_json(value):
    """Replace non-finite floats (NaN/Inf) with None for strict RFC-8259 JSON."""
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, (np.floating,)):
        v = float(value)
        return v if math.isfinite(v) else None
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.bool_,)):
        return bool(value)
    if isinstance(value, dict):
        return {k: _sanitize_json(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_sanitize_json(v) for v in value]
    return value


def spatial_block_split(df, block_size=BLOCK_SIZE_DEG, test_frac=0.2, val_frac=0.15, seed=42):
    """Split data deterministically by ~50km spatial blocks to prevent leakage."""
    df = df.copy()
    df["block_lat"] = np.floor(df["latitude"] / block_size).astype(int)
    df["block_lon"] = np.floor(df["longitude"] / block_size).astype(int)
    df["block_id"] = df["block_lat"].astype(str) + "_" + df["block_lon"].astype(str)

    unique_blocks = np.sort(df["block_id"].unique())
    n_blocks = len(unique_blocks)
    rng = np.random.default_rng(seed)
    shuffled = rng.permutation(unique_blocks)

    n_test = max(1, int(n_blocks * test_frac))
    n_val = max(1, int(n_blocks * val_frac))

    test_blocks = set(shuffled[:n_test])
    val_blocks = set(shuffled[n_test:n_test + n_val])
    train_blocks = set(shuffled[n_test + n_val:])

    print(f"Spatial CV: {len(train_blocks)} train blocks, {len(val_blocks)} val blocks, {len(test_blocks)} test blocks")
    print(f"  Total blocks: {n_blocks}, block size: {block_size}° (~{block_size * 111:.0f} km)")

    train_mask = df["block_id"].isin(train_blocks).values
    val_mask = df["block_id"].isin(val_blocks).values
    test_mask = df["block_id"].isin(test_blocks).values
    return train_mask, val_mask, test_mask


def prepare_data():
    """Load and prepare strictly extracted, leakage-free splits for bio and SOC."""
    features_path = DATA_DIR / "satellite_features_v3.csv"
    if not features_path.exists():
        features_path = DATA_DIR / "features_v3_checkpoint.csv"
    if not features_path.exists():
        features_path = DATA_DIR / "satellite_features_v2.csv"
    if not features_path.exists():
        raise FileNotFoundError(f"Features file not found in {DATA_DIR}.")

    df = pd.read_csv(features_path)
    print(f"Loaded {len(df)} rows from {features_path}")

    BACKFILLED.clear()
    missing_core = [c for c in CORE_RS_FEATURES if c not in df.columns]
    if missing_core:
        raise ValueError(f"Missing required extracted remote-sensing columns: {missing_core}")

    df = df.dropna(subset=CORE_RS_FEATURES).copy()
    df = df[(df["NDVI"] >= NDVI_MIN) & (df["NDVI"] <= NDVI_MAX)].reset_index(drop=True)
    print(f"After valid NDVI & 26-band RS filter: {len(df)}")

    train_mask, val_mask, test_mask = spatial_block_split(df)
    results = {
        "train_mask": train_mask, "val_mask": val_mask, "test_mask": test_mask,
        "df_train": df[train_mask], "df_val": df[val_mask], "df_test": df[test_mask],
        "bio_feature_cols": BIO_FEATURE_COLS,
        "soc_feature_cols": SOC_FEATURE_COLS,
    }

    # Target 1: Biodiversity (log1p species richness from GBIF)
    bio_mask = (
        df["species_count"].notna().values & (df["species_count"].fillna(0).values > 1)
        if "species_count" in df.columns else np.zeros(len(df), dtype=bool)
    )
    if bio_mask[train_mask].any() and bio_mask[val_mask].any() and bio_mask[test_mask].any():
        X_bio = df[BIO_FEATURE_COLS].values
        y_bio = np.log1p(df["species_count"].fillna(0).values)
        obs = df["observation_count"].fillna(1).values if "observation_count" in df.columns else np.ones(len(df))
        w_bio = 1.0 + 9.0 * (obs - obs.min()) / (obs.max() - obs.min() + 1e-8)

        b_tr, b_va, b_te = train_mask & bio_mask, val_mask & bio_mask, test_mask & bio_mask
        bio_scaler = StandardScaler().fit(X_bio[b_tr])
        joblib.dump(bio_scaler, ARTIFACTS_DIR / "feature_scaler.pkl")
        results.update({
            "X_bio_train": bio_scaler.transform(X_bio[b_tr]),
            "X_bio_val": bio_scaler.transform(X_bio[b_va]),
            "X_bio_test": bio_scaler.transform(X_bio[b_te]),
            "y_bio_train": y_bio[b_tr], "y_bio_val": y_bio[b_va], "y_bio_test": y_bio[b_te],
            "w_bio_train": w_bio[b_tr], "w_bio_val": w_bio[b_va], "w_bio_test": w_bio[b_te],
        })
        print(f"Biodiversity target: train={b_tr.sum()}, val={b_va.sum()}, test={b_te.sum()}")

    # Target 2: SOC (tCO2e/ha) — strictly non-circular RS-only predictors (NO SOILGRIDS_* inputs)
    soc_col = "soc_stock_rest_tha" if "soc_stock_rest_tha" in df.columns else "SOILGRIDS_SOC_STOCK"
    soc_mask = (
        df[soc_col].notna().values & (df[soc_col].fillna(-1).values > 0)
        if soc_col in df.columns else np.zeros(len(df), dtype=bool)
    )
    if soc_mask[train_mask].any() and soc_mask[val_mask].any() and soc_mask[test_mask].any():
        X_soc = df[SOC_FEATURE_COLS].values
        y_soc = df[soc_col].fillna(0).values * 3.67
        w_soc = np.ones(len(df), dtype=float)

        s_tr, s_va, s_te = train_mask & soc_mask, val_mask & soc_mask, test_mask & soc_mask
        soc_scaler = StandardScaler().fit(X_soc[s_tr])
        joblib.dump(soc_scaler, ARTIFACTS_DIR / "soc_feature_scaler.pkl")
        results.update({
            "X_soc_train": soc_scaler.transform(X_soc[s_tr]),
            "X_soc_val": soc_scaler.transform(X_soc[s_va]),
            "X_soc_test": soc_scaler.transform(X_soc[s_te]),
            "y_soc_train": y_soc[s_tr], "y_soc_val": y_soc[s_va], "y_soc_test": y_soc[s_te],
            "w_soc_train": w_soc[s_tr], "w_soc_val": w_soc[s_va], "w_soc_test": w_soc[s_te],
        })
        print(f"SOC target ({soc_col} * 3.67): train={s_tr.sum()}, val={s_va.sum()}, test={s_te.sum()} "
              f"(range [{y_soc[soc_mask].min():.1f}, {y_soc[soc_mask].max():.1f}] tCO2e/ha)")
    else:
        print("SOC target SKIPPED: real SoilGrids SOC stock column absent")

    return results


def _fit_quantile_family(family, X_train, y_train, quantile, sample_weight=None):
    """Fit one candidate quantile family."""
    if family == "linear_quantile":
        model = QuantileRegressor(quantile=quantile, alpha=0.1, solver="highs")
    elif family == "gbr_quantile":
        model = GradientBoostingRegressor(
            loss="quantile", alpha=quantile,
            n_estimators=220, max_depth=3, learning_rate=0.04,
            subsample=0.85, min_samples_leaf=5, random_state=42,
        )
    else:
        raise ValueError(f"Unknown quantile family: {family}")
    model.fit(X_train, y_train, sample_weight=sample_weight)
    return model


def evaluate_quantiles(models, X, y_true, prefix=""):
    """Evaluate quantile models: coverage, MAE, interval width."""
    preds = {q: model.predict(X) for q, model in models.items()}
    lower = np.minimum(preds[0.1], np.minimum(preds[0.5], preds[0.9]))
    upper = np.maximum(preds[0.9], np.maximum(preds[0.5], preds[0.1]))
    coverage = float(np.mean((y_true >= lower) & (y_true <= upper)))
    mae = float(mean_absolute_error(y_true, preds[0.5]))
    width = float(np.mean(upper - lower))
    r2 = float(r2_score(y_true, preds[0.5]))
    print(f"  {prefix}Quantile eval: R²={r2:.3f}, MAE={mae:.3f}, "
          f"Coverage={coverage:.2%}, Mean width={width:.3f}")
    return {"r2": r2, "mae": mae, "coverage": coverage, "width": width}


def train_target(name, feature_cols, X_train, y_train, w_train, X_val, y_val, X_test, y_test):
    """Select best quantile family strictly by spatial Val R², then eval once on Test."""
    print(f"\n{'='*60}")
    print(f"Training {name} quantile models ({len(feature_cols)} non-circular features)")
    print(f"{'='*60}")
    print(f"Train: {len(y_train)}, Val: {len(y_val)}, Test: {len(y_test)}")

    quantiles = [0.1, 0.5, 0.9]
    candidates = {}
    for family in ("linear_quantile", "gbr_quantile"):
        models = {
            q: _fit_quantile_family(family, X_train, y_train, q, sample_weight=w_train)
            for q in quantiles
        }
        val_m = evaluate_quantiles(models, X_val, y_val, f"[{family}] Val ")
        candidates[family] = (models, val_m)

    best_family, (models, val_metrics) = max(
        candidates.items(), key=lambda kv: kv[1][1]["r2"]
    )
    print(f"  Selected {best_family} by Val R²={val_metrics['r2']:.3f}")
    test_metrics = evaluate_quantiles(models, X_test, y_test, "Test ")

    for q in quantiles:
        joblib.dump(models[q], ARTIFACTS_DIR / f"{name}_quantile_{q:.1f}.pkl")

    if name == "biodiversity":
        median_preds = models[0.5].predict(X_train)
        ss = MinMaxScaler(feature_range=(0, 100)).fit(median_preds.reshape(-1, 1))
        joblib.dump(ss, ARTIFACTS_DIR / "biodiversity_score_scaler.pkl")

    return models, {
        "model_family": best_family,
        "feature_cols": list(feature_cols),
        "val": val_metrics,
        "test": test_metrics,
        "n_train": int(len(y_train)),
        "n_val": int(len(y_val)),
        "n_test": int(len(y_test)),
    }


def train_comparison_models(X_train, y_train, w_train, X_val, y_val, name):
    """Train standard models for comparison (RandomForest, GradientBoosting)."""
    print(f"\nTraining comparison models for {name}...")
    
    models = {
        "rf": RandomForestRegressor(n_estimators=300, max_depth=10, min_samples_leaf=3, 
                                     random_state=42, n_jobs=-1),
        "gb": GradientBoostingRegressor(n_estimators=300, max_depth=4, learning_rate=0.03,
                                         subsample=0.9, random_state=42),
    }
    
    results = {}
    for mname, model in models.items():
        model.fit(X_train, y_train, sample_weight=w_train)
        val_pred = model.predict(X_val)
        val_r2 = r2_score(y_val, val_pred)
        val_mae = mean_absolute_error(y_val, val_pred)
        print(f"  {mname}: Val R²={val_r2:.3f}, MAE={val_mae:.3f}")
        joblib.dump(model, ARTIFACTS_DIR / f"{name}_{mname}.pkl")
        results[mname] = {"val_r2": val_r2, "val_mae": val_mae}
    
    return results


def main():
    print("=" * 70)
    print("CARBONX MODEL TRAINING — SPATIAL CV + QUANTILE REGRESSION")
    print("=" * 70)

    # Remove legacy v1 artifacts that the current pipeline never writes and no
    # serving code loads (pre-quantile single-model files). Leaving them in
    # the models dir misleads anyone inspecting what is actually served.
    for legacy in ("biodiversity_model.pkl", "score_scaler.pkl"):
        legacy_path = ARTIFACTS_DIR / legacy
        if legacy_path.exists():
            legacy_path.unlink()
            print(f"Removed legacy artifact: {legacy}")

    # Prepare data
    data = prepare_data()
    
    all_metrics = {
        "trained_at": time.strftime("%Y-%m-%d"),
        "feature_cols": BIO_FEATURE_COLS,
        "features_source": "extracted" if not BACKFILLED else "backfilled",
        "backfilled_features": BACKFILLED,
        "gate": {
            "min_spatial_cv_r2": 0.2,
            "requires_features_source": "extracted",
        },
    }
    if BACKFILLED:
        print(f"\nWARNING: {len(BACKFILLED)} feature(s) backfilled with stand-ins — "
              "models trained from this run will be recorded as 'backfilled' and "
              "the serving quality gate will refuse them until a real v3 "
              "extraction is used.")

    # Train biodiversity model (if target available)
    if "y_bio_train" in data:
        bio_models, bio_metrics = train_target(
            "biodiversity",
            data["bio_feature_cols"],
            data["X_bio_train"], data["y_bio_train"], data["w_bio_train"],
            data["X_bio_val"], data["y_bio_val"],
            data["X_bio_test"], data["y_bio_test"],
        )
        bio_comparison = train_comparison_models(
            data["X_bio_train"], data["y_bio_train"], data["w_bio_train"],
            data["X_bio_val"], data["y_bio_val"], "biodiversity",
        )
        all_metrics["biodiversity"] = {
            **bio_metrics,
            "quantile": {"val": bio_metrics["val"], "test": bio_metrics["test"],
                         "n_train": bio_metrics["n_train"], "n_val": bio_metrics["n_val"], "n_test": bio_metrics["n_test"]},
            "comparison": bio_comparison,
        }
    else:
        all_metrics["biodiversity"] = {
            "status": "not_trained",
            "reason": "species_count absent from the features CSV (run download_gbif.py + aggregate_richness.py first)",
        }

    # Train SOC model (if target available) strictly from RS features (no SOILGRIDS_* leakage)
    if "y_soc_train" in data:
        soc_models, soc_metrics = train_target(
            "soc",
            data["soc_feature_cols"],
            data["X_soc_train"], data["y_soc_train"], data["w_soc_train"],
            data["X_soc_val"], data["y_soc_val"],
            data["X_soc_test"], data["y_soc_test"],
        )
        soc_comparison = train_comparison_models(
            data["X_soc_train"], data["y_soc_train"], data["w_soc_train"],
            data["X_soc_val"], data["y_soc_val"], "soc",
        )
        all_metrics["soc"] = {
            **soc_metrics,
            "quantile": {"val": soc_metrics["val"], "test": soc_metrics["test"],
                         "n_train": soc_metrics["n_train"], "n_val": soc_metrics["n_val"], "n_test": soc_metrics["n_test"]},
            "comparison": soc_comparison,
        }
    else:
        removed = []
        for pattern in ("soc_quantile_*.pkl", "soc_rf.pkl", "soc_gb.pkl", "soc_feature_scaler.pkl"):
            for path in ARTIFACTS_DIR.glob(pattern):
                path.unlink()
                removed.append(path.name)
        all_metrics["soc"] = {
            "status": "not_trained",
            "reason": ("real SoilGrids SOC stock absent from the features CSV; "
                       "rebuilding the target from NDVI would be circular."),
            "removed_stale_artifacts": removed,
        }

    # Write strict RFC-8259 model card + aligned feature_config.json
    clean_card = _sanitize_json(all_metrics)
    with open(ARTIFACTS_DIR / "model_card.json", "w", encoding="utf-8") as f:
        json.dump(clean_card, f, indent=2, allow_nan=False)

    FEATURE_CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    bio_q = clean_card.get("biodiversity", {}).get("quantile", {})
    soc_q = clean_card.get("soc", {}).get("quantile", {})
    soc_test_r2 = (soc_q.get("test") or {}).get("r2")
    bio_test_r2 = (bio_q.get("test") or {}).get("r2")
    fc_out = {
        "features": CORE_RS_FEATURES,
        "biodiversity_serving": bool(bio_test_r2 is not None and bio_test_r2 >= 0.2 and not BACKFILLED),
        "soc_serving": bool(soc_test_r2 is not None and soc_test_r2 >= 0.2 and not BACKFILLED),
        "biodiversity_test_r2": bio_test_r2,
        "soc_test_r2": soc_test_r2,
        "trained_at": clean_card["trained_at"],
    }
    with open(FEATURE_CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(_sanitize_json(fc_out), f, indent=2, allow_nan=False)

    print("\n" + "=" * 70)
    print("TRAINING COMPLETE")
    print("=" * 70)
    print(f"Artifacts saved to: {ARTIFACTS_DIR}")
    print("  - feature_scaler.pkl")
    if "quantile" in all_metrics.get("biodiversity", {}):
        print("  - biodiversity_quantile_{0.1,0.5,0.9}.pkl + biodiversity_score_scaler.pkl")
    if "quantile" in all_metrics.get("soc", {}):
        print("  - soc_feature_scaler.pkl + soc_quantile_{0.1,0.5,0.9}.pkl")
    else:
        print(f"  - soc models NOT trained: {all_metrics['soc']['reason']}")
    print("  - model_card.json (honest metrics with spatial CV)")
    print("\nKey metrics:")
    for target in ["biodiversity", "soc"]:
        m = all_metrics.get(target, {})
        if "quantile" in m:
            t = m["quantile"]["test"]
            print(f"  {target}: Test R²={t['r2']:.3f}, MAE={t['mae']:.3f}, "
                  f"Coverage={t['coverage']:.1%}, Width={t['width']:.3f}")
        else:
            print(f"  {target}: NOT TRAINED ({m.get('reason', 'target unavailable')})")


if __name__ == "__main__":
    main()
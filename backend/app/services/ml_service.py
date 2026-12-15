"""ML serving with quantile predictions and honest fallbacks.

Loads quantile regression models (P10/P50/P90) for biodiversity and SOC.
Quality gate: spatial block CV test R² must exceed threshold.
Always returns ml_source labelling what was actually used.
"""
import logging
import warnings
import os
import numpy as np
import json

warnings.filterwarnings("ignore", category=UserWarning)
logger = logging.getLogger("carbonx.ml")

BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(__file__)))

# Model artifacts
_bio_quantiles = {}      # {0.1: model, 0.5: model, 0.9: model}
_soc_quantiles = {}
_comparison_models = {}  # {"rf": model, "gb": model, "xgb": model, "lgb": model}
_feature_scaler = None
_soc_feature_scaler = None
_bio_score_scaler = None
_models_loaded = False
_serving_enabled = {"biodiversity": False, "soc": False}
_card_features_source = None

# Feature order must match training (extract_features.py)
FEATURE_ORDER = [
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

_bio_feature_cols = list(FEATURE_ORDER)
_soc_feature_cols = list(FEATURE_ORDER)

_MIN_SPATIAL_CV_R2 = 0.2  # Quality gate threshold


def _load_models():
    """Load quantile models and scalers. Returns dict of what loaded successfully."""
    global _bio_quantiles, _soc_quantiles, _comparison_models, _feature_scaler, _soc_feature_scaler, _bio_score_scaler
    global _models_loaded, _serving_enabled, _card_features_source
    global _bio_feature_cols, _soc_feature_cols
    
    if _models_loaded:
        return _serving_enabled
    
    try:
        import joblib
        
        # Load feature scaler
        scaler_path = os.path.join(BASE_DIR, "ml/models/feature_scaler.pkl")
        if not os.path.exists(scaler_path):
            logger.warning("Feature scaler not found at %s", scaler_path)
            _models_loaded = True
            return _serving_enabled
        
        _feature_scaler = joblib.load(scaler_path)
        _soc_feature_scaler = None
        soc_scaler_path = os.path.join(BASE_DIR, "ml/models/soc_feature_scaler.pkl")
        if os.path.exists(soc_scaler_path):
            try:
                _soc_feature_scaler = joblib.load(soc_scaler_path)
            except Exception:
                _soc_feature_scaler = None
                logger.warning("SOC feature scaler could not be loaded; SOC serving disabled")
        
        # Load biodiversity quantile models
        bio_loaded = True
        for q in [0.1, 0.5, 0.9]:
            path = os.path.join(BASE_DIR, f"ml/models/biodiversity_quantile_{q:.1f}.pkl")
            if os.path.exists(path):
                _bio_quantiles[q] = joblib.load(path)
            else:
                bio_loaded = False
                logger.warning("Biodiversity quantile %.1f model not found: %s", q, path)
        
        # Load SOC quantile models
        soc_loaded = True
        for q in [0.1, 0.5, 0.9]:
            path = os.path.join(BASE_DIR, f"ml/models/soc_quantile_{q:.1f}.pkl")
            if os.path.exists(path):
                _soc_quantiles[q] = joblib.load(path)
            else:
                soc_loaded = False
                logger.warning("SOC quantile %.1f model not found: %s", q, path)
        
        # Load biodiversity score scaler
        score_scaler_path = os.path.join(BASE_DIR, "ml/models/biodiversity_score_scaler.pkl")
        if os.path.exists(score_scaler_path):
            _bio_score_scaler = joblib.load(score_scaler_path)
        
        # Load comparison models if present (RandomForest, GradientBoosting, XGBoost, LightGBM)
        for mname, mfile in [
            ("rf", "biodiversity_rf.pkl"),
            ("gb", "biodiversity_gb.pkl"),
            ("xgb", "biodiversity_xgb.pkl"),
            ("lgb", "biodiversity_lgb.pkl"),
        ]:
            mpath = os.path.join(BASE_DIR, f"ml/models/{mfile}")
            if os.path.exists(mpath):
                try:
                    with warnings.catch_warnings():
                        warnings.simplefilter("ignore")
                        _comparison_models[mname] = joblib.load(mpath)
                except Exception:
                    # Legacy comparison pickles are optional and may not load
                    # across sklearn versions. They are not serving artifacts.
                    pass
        
        # Quality gate: check model card for spatial CV test R², training
        # feature provenance and feature-order compatibility.
        card_path = os.path.join(BASE_DIR, "ml/models/model_card.json")
        if os.path.exists(card_path):
            try:
                with open(card_path, "r", encoding="utf-8") as fh:
                    card = json.load(fh)

                # Use the trained column order from the model card. Invalid or
                # absent values fall back to the canonical order and fail the
                # quality gate instead of being silently padded.
                bio_card = card.get("biodiversity", {})
                card_features = bio_card.get("feature_cols") or card.get("feature_cols")
                bio_features_ok = (
                    isinstance(card_features, list) and bool(card_features)
                    and all(isinstance(col, str) and col in FEATURE_ORDER for col in card_features)
                    and len(set(card_features)) == len(card_features)
                )
                _bio_feature_cols = list(card_features) if bio_features_ok else list(FEATURE_ORDER)
                if not bio_features_ok:
                    logger.warning(
                        "Model card feature order missing/mismatched vs supported features — refusing to serve")

                # Models trained on backfilled stand-in features are never
                # served (provenance honesty).
                features_source = card.get("features_source", "unknown")
                _card_features_source = features_source
                provenance_ok = features_source == "extracted"
                if not provenance_ok:
                    logger.warning(
                        "Model card features_source=%r (gate requires 'extracted') — refusing to serve",
                        features_source)

                # Check biodiversity
                bio_test_r2 = card.get("biodiversity", {}).get("quantile", {}).get("test", {}).get("r2", -9)
                _serving_enabled["biodiversity"] = (
                    bio_loaded and bio_features_ok and provenance_ok
                    and bio_test_r2 is not None
                    and float(bio_test_r2) >= _MIN_SPATIAL_CV_R2
                )

                # A valid SOC model must declare an exact, unmodified
                # remote-sensing column contract (26 always-available S2+Terrain+SAR
                # features or 28 RS+GEDI features). Malformed, duplicate, reordered,
                # or SoilGrids-containing declarations are rejected verbatim.
                soc_card = card.get("soc", {})
                declared_soc = soc_card.get("feature_cols")
                if (
                    declared_soc is None
                    and "feature_cols" not in soc_card
                    and "feature_cols" not in bio_card
                ):
                    declared_soc = card.get("feature_cols")
                soc_features_ok = (
                    isinstance(declared_soc, list)
                    and all(isinstance(col, str) and not col.startswith("SOILGRIDS_") for col in declared_soc)
                    and (declared_soc == FEATURE_ORDER[:26] or declared_soc == FEATURE_ORDER[:28])
                )
                soc_scaler_n = getattr(_soc_feature_scaler, "n_features_in_", None)
                soc_scaler_names = getattr(_soc_feature_scaler, "feature_names_in_", None)
                soc_scaler_n_ok = (
                    soc_scaler_n is None
                    or not isinstance(soc_scaler_n, (int, np.integer))
                    or (soc_features_ok and int(soc_scaler_n) == len(declared_soc))
                )
                soc_scaler_names_ok = (
                    soc_scaler_names is None
                    or not isinstance(soc_scaler_names, (list, tuple, np.ndarray))
                    or (soc_features_ok and list(soc_scaler_names) == declared_soc)
                )
                soc_scaler_ok = _soc_feature_scaler is not None and soc_scaler_n_ok and soc_scaler_names_ok
                _soc_feature_cols = list(declared_soc) if soc_features_ok else list(FEATURE_ORDER)
                soc_test_r2 = soc_card.get("quantile", {}).get("test", {}).get("r2", -9)
                _serving_enabled["soc"] = (
                    soc_loaded and soc_scaler_ok
                    and soc_features_ok and provenance_ok
                    and soc_test_r2 is not None
                    and float(soc_test_r2) >= _MIN_SPATIAL_CV_R2
                )

                if not _serving_enabled["biodiversity"]:
                    logger.warning("Biodiversity model below quality gate (spatial CV test R²=%.3f < %.1f)",
                                   float(bio_test_r2 if bio_test_r2 is not None else -9.0), _MIN_SPATIAL_CV_R2)
                if not _serving_enabled["soc"]:
                    logger.warning("SOC model not serving (spatial CV test R²=%.3f, gate=%.1f)",
                                   float(soc_test_r2 if soc_test_r2 is not None else -9.0), _MIN_SPATIAL_CV_R2)
                    
            except Exception as e:
                logger.warning("Could not read model card for quality gate: %s", e)
        
        _models_loaded = True
        logger.info("ML models loaded: bio=%s, soc=%s", 
                    _serving_enabled["biodiversity"], _serving_enabled["soc"])
        return _serving_enabled
        
    except Exception as e:
        logger.error("ML model load error: %s", e)
        _models_loaded = True
        return _serving_enabled


def predict_biodiversity(ndvi: float, evi: float = None, area_ha: float = 1.0, features: dict = None) -> dict:
    """Predict biodiversity score with quantile-based uncertainty.
    
    Args:
        ndvi: NDVI value
        evi: EVI value (optional)
        area_ha: Plot area in hectares
        features: Optional dict of real Sentinel-2 features (must match FEATURE_ORDER)
    
    Returns:
        Dict with biodiversity_score, status, confidence, source, ml_source,
        and quantile predictions (p10, p50, p90) if model served.
    """
    nd = float(ndvi if ndvi is not None else 0.45)
    
    # Try to use real model with real features
    model_ready = _load_models() and _serving_enabled.get("biodiversity", False)
    real_features = features is not None and all(k in features and features[k] is not None for k in _bio_feature_cols)
    
    if model_ready and real_features:
        try:
            # Build feature vector in correct order
            vector = [float(features[k]) for k in _bio_feature_cols]
            scaled = _feature_scaler.transform(np.array([vector]))
            
            # Predict quantiles
            preds = {}
            for q in [0.1, 0.5, 0.9]:
                preds[q] = float(_bio_quantiles[q].predict(scaled)[0])
            
            p10 = min(preds[0.1], preds[0.5])
            p50 = preds[0.5]
            p90 = max(preds[0.9], preds[0.5])
            
            # Convert median log-richness to 0-100 score
            median_log = p50
            if _bio_score_scaler is not None:
                bio_score = round(float(_bio_score_scaler.transform([[median_log]])[0][0]), 1)
            else:
                bio_score = round(min(max(np.expm1(np.clip(median_log, -1.0, 10.0)) * 10, 0), 100), 1)
            
            bio_score = min(max(bio_score, 5.0), 98.0)
            
            return _package(
                bio_score, nd, 
                source="QuantileRegressor (real Sentinel-2 + SAR + GEDI + SoilGrids features)",
                ml_source="quantile_regressor_v1",
                p10=p10, p50=p50, p90=p90
            )
        except KeyError as e:
            logger.warning("ML predict: missing feature %s — falling back to heuristic", e)
        except Exception as e:
            logger.error("ML predict error: %s", e)
    
    # Fallback to heuristic
    if model_ready:
        source = "Heuristic (real features unavailable)"
    elif _bio_quantiles:
        source = "Heuristic (model below quality gate — see model card)"
    else:
        source = "Heuristic (NDVI-only, no model)"
    
    return _package(_heuristic_score(nd), nd, source=source, ml_source="heuristic_ndvi")


def predict_soc(features: dict = None) -> dict:
    """Predict SOC (tCO2e/ha) with quantile-based uncertainty.
    
    Args:
        features: Optional dict of real features (must match FEATURE_ORDER)
    
    Returns:
        Dict with soc_tco2e_ha, p10, p50, p90, ml_source
    """
    model_ready = _load_models() and _serving_enabled.get("soc", False) and _soc_feature_scaler is not None
    real_features = features is not None and all(k in features and features[k] is not None for k in _soc_feature_cols)

    if model_ready and real_features:
        try:
            vector = [float(features[k]) for k in _soc_feature_cols]
            scaled = _soc_feature_scaler.transform(np.array([vector]))
            
            preds = {}
            for q in [0.1, 0.5, 0.9]:
                preds[q] = float(_soc_quantiles[q].predict(scaled)[0])
            
            p10 = min(preds[0.1], preds[0.5])
            p50 = preds[0.5]
            p90 = max(preds[0.9], preds[0.5])
            
            return {
                "soc_tco2e_ha": round(p50, 2),
                "p10": round(p10, 2),
                "p50": round(p50, 2),
                "p90": round(p90, 2),
                "ml_source": "quantile_regressor_v1_soc",
            }
        except Exception as e:
            logger.error("SOC predict error: %s", e)
    
    # Fallback: SoilGrids prior from the real features vector. The stock is
    # the tCO2e/ha point estimate; Q05/Q50/Q95 are concentration quantiles
    # (g/kg) and are applied as RELATIVE multipliers of the stock so the band
    # is on the same scale as the median. (The old code multiplied the g/kg
    # quantiles by 3.67 as if they were stocks, producing a P50 that did not
    # even bracket the point estimate.)
    if features and features.get("SOILGRIDS_SOC_STOCK"):
        stock_tco2e = float(features.get("SOILGRIDS_SOC_STOCK") or 0) * 3.67
        q05 = float(features.get("SOILGRIDS_SOC_Q05") or 0)
        q50 = float(features.get("SOILGRIDS_SOC_Q50") or 0)
        q95 = float(features.get("SOILGRIDS_SOC_Q95") or 0)
        if q50 > 0 and q05 > 0 and q95 > 0:
            p10 = min(stock_tco2e, stock_tco2e * (q05 / q50))
            p90 = max(stock_tco2e, stock_tco2e * (q95 / q50))
        else:
            # No usable quantiles — state a ±30% stock uncertainty instead of
            # inventing one.
            p10, p90 = stock_tco2e * 0.7, stock_tco2e * 1.3
        return {
            "soc_tco2e_ha": round(stock_tco2e, 2),
            "p10": round(max(0.0, p10), 2),
            "p50": round(stock_tco2e, 2),
            "p90": round(max(0.0, p90), 2),
            "ml_source": "soilgrids_prior",
        }
    
    return {
        "soc_tco2e_ha": 0,
        "p10": 0,
        "p50": 0,
        "p90": 0,
        "ml_source": "unavailable",
    }


def _package(bio_score: float, ndvi: float, source: str, ml_source: str, 
             p10=None, p50=None, p90=None) -> dict:
    status = (
        "Excellent" if bio_score >= 80
        else "Good" if bio_score >= 60
        else "Moderate" if bio_score >= 40
        else "Low"
    )
    result = {
        "biodiversity_score": round(float(bio_score), 1),
        "status": status,
        "confidence": round(min(75 + ndvi * 30, 99.5), 1),
        "source": source,
        "ml_source": ml_source,
    }
    if p10 is not None and p50 is not None and p90 is not None:
        result["quantiles"] = {
            "log_richness_p10": round(p10, 3),
            "log_richness_p50": round(p50, 3),
            "log_richness_p90": round(p90, 3),
        }
    return result


def _heuristic_score(ndvi: float) -> float:
    """Simple NDVI-based heuristic when model is unavailable."""
    return round(min(max(ndvi * 95 + 10, 20), 96), 1)


def get_model_status() -> dict:
    """Return model loading status for health checks."""
    _load_models()
    return {
        "models_loaded": _models_loaded,
        "biodiversity_serving": _serving_enabled.get("biodiversity", False),
        "soc_serving": _serving_enabled.get("soc", False),
        "bio_quantiles_loaded": list(_bio_quantiles.keys()),
        "soc_quantiles_loaded": list(_soc_quantiles.keys()),
        "comparison_models_loaded": list(_comparison_models.keys()),
        "features_count": len(FEATURE_ORDER),
        "quality_gate_threshold": _MIN_SPATIAL_CV_R2,
        "card_features_source": _card_features_source,
    }

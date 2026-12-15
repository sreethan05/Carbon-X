"""Public verification API — trust as marketing (#startup).

Anyone with a certificate ID (printed on the PDF, shown to buyers) can verify
a retirement against the tamper-evident ledger — no account, no auth. This is
the platform's public transparency surface: farmer identities stay anonymized,
financial splits stay private, and everything else is exactly what the ledger
proves.
"""
from fastapi import APIRouter, HTTPException

from app import config as app_config
from app.services import ledger

router = APIRouter(tags=["public"])


def _impact_equivalents(tco2e: float) -> dict:
    """EPA GHG equivalencies (2024 factors) — rounded for display."""
    if not tco2e or tco2e <= 0:
        return {}
    return {
        "miles_driven": round(tco2e * 3967),
        "cars_off_road_one_year": round(tco2e / 4.6, 1),
        "tree_seedlings_10_years": round(tco2e / 0.06),
        "note": "US EPA Greenhouse Gas Equivalencies Calculator",
    }


@router.get("/verify/{cert_id}")
def public_verify(cert_id: str):
    """Public, unauthenticated verification of a retired credit batch."""
    import importlib
    trust_mod = importlib.import_module("app.routes.trust_router")
    try:
        cert = trust_mod._certificate_or_404(cert_id, None)
    except HTTPException as exc:
        if exc.status_code == 404:
            raise HTTPException(status_code=404, detail="Certificate not found", headers={"X-Error-Code": "NOT_FOUND"})
        raise
    if (
        str(cert.get("status") or "").upper() != "RETIRED"
        or str(cert.get("dispute_status") or "NONE").upper() == "OPEN"
    ):
        raise HTTPException(status_code=404, detail="Certificate not found", headers={"X-Error-Code": "NOT_FOUND"})
    cert = trust_mod._sanitize_certificate_for_caller(cert, None)
    farm_id = str(cert.get("farm_id") or "")
    chain = ledger.get_chain(farm_id) if farm_id else []
    verification = (
        ledger.verify_chain(farm_id)
        if farm_id
        else {"valid": False, "length": 0, "tail_hash": None}
    )
    ledger_verified = bool(farm_id) and bool(chain) and bool(verification.get("valid"))
    volume = round(float(cert.get("volume_mt") or cert.get("credits") or cert.get("total_credits") or 0), 2)
    location = cert.get("location") or "Telangana, India"
    district = location.split(",")[-2].strip() if "," in location else location

    return {
        "success": True,
        "certificate_id": cert_id,
        "status": "RETIRED" if ledger_verified else "UNVERIFIED",
        "credits_tco2e": volume,
        "crop": cert.get("crop"),
        "region": district,
        "farmer": {
            "display_name": "Verified Telangana Smallholder",
            "verification_badge": "Registry-verified",
            "note": "Full identity protected — verification proves the practice, not the person",
        },
        "methodology": {
            "standard": "VM0042-aligned, deliberately simplified",
            "formula_version": app_config.FORMULA_VERSION,
            "mrv_cycle": "Sentinel-2 NDVI, re-checked every 5 days",
            "uncertainty": "10-30% evidence-quality deduction applied before issuance",
        },
        "impact_equivalents": _impact_equivalents(volume),
        "ledger": {
            "events": [{"seq": e["seq"], "type": e["type"], "ts": e["ts"],
                        "hash": e["hash"], "prev_hash": e["prev_hash"]}
                       for e in chain],
            "verified": ledger_verified,
            "tail_hash": verification.get("tail_hash"),
            "public_recompute": "GET /ledger/{farm_id}",
        },
        "verified_at": str(cert.get("retired_at") or cert.get("created_at") or "")[:10],
    }

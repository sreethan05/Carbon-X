"""Hermetic regression coverage for Slice 1 security and API repairs."""
from __future__ import annotations

import hashlib
import json
import os
import sys
import tarfile
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
for _key in ("SUPABASE_URL", "SUPABASE_SERVICE_ROLE_KEY", "VITE_SUPABASE_URL", "VITE_SUPABASE_ANON_KEY"):
    os.environ.pop(_key, None)
os.environ["SUPABASE_URL"] = ""
os.environ["SUPABASE_SERVICE_ROLE_KEY"] = ""
os.environ["CARBONX_ALLOW_DEV_OTP"] = "1"

from fastapi.testclient import TestClient  # noqa: E402

from app import sample_data, security, supabase_db  # noqa: E402
from app.main import app  # noqa: E402
from app.services import ledger, market_store, support_tickets  # noqa: E402
from app.services import ml_service  # noqa: E402

for _key in ("SUPABASE_URL", "SUPABASE_SERVICE_ROLE_KEY", "VITE_SUPABASE_URL", "VITE_SUPABASE_ANON_KEY"):
    os.environ.pop(_key, None)
os.environ["SUPABASE_URL"] = ""
os.environ["SUPABASE_SERVICE_ROLE_KEY"] = ""
supabase_db._supabase = None
supabase_db._ready = False
ledger._PATH = os.path.join(tempfile.mkdtemp(prefix="carbonx_slice1_"), "ledger.json")
ledger._CHAINS = {}
ledger._MIGRATED = True
client = TestClient(app)


def _auth(claims: dict) -> dict:
    return {"Authorization": f"Bearer {security.create_access_token(claims)}"}


def _listing() -> dict:
    row = {
        "id": f"slice1-{uuid.uuid4()}", "farm_id": f"farm-{uuid.uuid4()}",
        "farmer_phone": "9111111111", "farmer_name": "Private Name",
        "crop": "Rice", "location": "Bonakal, Khammam, Telangana",
        "size_label": "10 ha", "listing_model": "Fixed Price", "price_per_credit": 100,
        "current_bid": 0, "bids_count": 0, "total_credits": 10,
        "carbon_credits": 10, "biodiversity_credits": 0, "status": "Active",
        "expires_at": None, "image_url": None, "token_id": None, "tx_hash": None,
        "created_at": "2026-10-22T00:00:00+00:00", "updated_at": "2026-10-22T00:00:00+00:00",
    }
    return market_store.insert(row)


class JwtAndOtpRepairTests(unittest.TestCase):
    def test_pyjwt_dependencies_claims_and_revocation(self):
        from pathlib import Path
        root = Path(__file__).resolve().parents[1]
        self.assertIn("PyJWT[crypto]>=2.9.0", (root / "requirements.txt").read_text())
        self.assertIn("PyJWT[crypto]>=2.9.0", (root / "pyproject.toml").read_text())
        self.assertNotIn("python-jose", (root / "requirements.txt").read_text())
        token = security.create_access_token({"phone": "9000000001", "role": "farmer"})
        decoded = security.decode_token(token)
        self.assertTrue(all(key in decoded for key in ("iat", "jti", "exp")))
        security.revoke_token(token)
        self.assertIsNone(security.decode_token(token))

    def test_otp_uses_cryptographic_bounded_randomness(self):
        from app import phone_service
        with patch.object(phone_service.secrets, "randbelow", return_value=899999) as randbelow:
            self.assertEqual(phone_service.generate_otp(), "999999")
        randbelow.assert_called_once_with(900000)


class CorporateScopeAndRegistrationTests(unittest.TestCase):
    def setUp(self):
        support_tickets.reset_memory()

    def test_corporate_support_key_is_private_and_cannot_attach_a_farm(self):
        c1, c2 = _auth({"c_id": 12, "role": "buyer"}), _auth({"c_id": 13, "role": "buyer"})
        created = client.post("/support/tickets", json={
            "category": "other", "title": "Buyer request", "detail": "Please update our buyer statement."
        }, headers=c1)
        self.assertEqual(created.status_code, 200, created.text)
        self.assertEqual(created.json()["ticket"]["reporter_phone"], "corp:12")
        self.assertEqual(client.get("/support/tickets", headers=c1).json()["tickets"][0]["id"], created.json()["ticket"]["id"])
        self.assertEqual(client.get("/support/tickets", headers=c2).json()["tickets"], [])
        attached = client.post("/support/tickets", json={
            "category": "other", "title": "Farm request", "detail": "Attach a farmer parcel for review.",
            "farm_id": sample_data._fallback_farm_id(sample_data.FARMS[0]["key"]),
        }, headers=c1)
        self.assertEqual(attached.status_code, 403)

    def test_corporate_privacy_returns_forbidden_and_register_extras_validate(self):
        response = client.get("/privacy/consent", headers=_auth({"c_id": 1, "role": "buyer"}))
        self.assertEqual(response.status_code, 403)
        from app.routes.auth_router import RegisterModel
        parsed = RegisterModel(
            phone="9000000001", name="Farmer", aadhaar="123", state="Telangana",
            district="Khammam", village="Bonakal", mandal="Bonakal", id_type="Govt Aadhaar ID",
        )
        self.assertEqual(parsed.mandal, "Bonakal")
        self.assertEqual(parsed.id_type, "Govt Aadhaar ID")

    def test_demo_fpo_login_uses_declared_demo_mapping(self):
        with patch("app.routes.auth_router.db._client", return_value=None), patch(
            "app.routes.auth_router._send_otp_flow", return_value={"success": True, "dev_otp": "123456"}
        ) as send:
            result = client.post("/fpo/login", json={"registration_no": "FPO-TG-001"})
        self.assertTrue(result.json()["success"])
        self.assertEqual(result.json()["fpo_name"], sample_data.FPOS["fpo-tg-001"]["name"])
        send.assert_called_once_with(sample_data.FPOS["fpo-tg-001"]["officer_phone"])


class PublicCertificateRepairTests(unittest.TestCase):
    def setUp(self):
        market_store.reset()
        ledger._CHAINS = {}

    def test_public_verify_resolves_partial_sale_and_hides_held(self):
        row = _listing()
        bought = client.post("/marketplace/buy", json={"listing_id": row["id"], "credits": 2, "buyer_name": "Private Buyer"})
        self.assertEqual(bought.status_code, 200, bought.text)
        cert_id = bought.json()["certificate_id"]
        public = client.get(f"/verify/{cert_id}")
        self.assertEqual(public.status_code, 200, public.text)
        self.assertEqual(public.json()["status"], "RETIRED")
        self.assertEqual(public.json()["credits_tco2e"], 2.0)
        self.assertEqual(public.json()["farmer"]["display_name"], "Verified Telangana Smallholder")
        self.assertNotIn("Private Name", public.text)
        self.assertNotIn("Private Buyer", public.text)
        second_sale = client.post("/marketplace/buy", json={
            "listing_id": row["id"], "credits": 3, "buyer_name": "Private Buyer"
        })
        second_cert_id = second_sale.json()["certificate_id"]
        self.assertTrue(second_cert_id.endswith("-02"))
        self.assertEqual(client.get(f"/verify/{second_cert_id}").status_code, 200)
        self.assertEqual(client.get("/verify/unknown-certificate").status_code, 404)

        from app.services.credit_lifecycle import certificate_id_for_sale
        legacy = _listing()
        legacy["status"] = "Sold"
        market_store.insert(legacy)
        legacy_id = legacy["id"]
        # Legacy Sold rows have no RETIRE ledger event and must stay private.
        legacy_cert = certificate_id_for_sale(legacy_id, 1)
        self.assertEqual(client.get(f"/verify/{legacy_cert}").status_code, 404)

    def test_held_refunded_and_disputed_certificates_are_not_public(self):
        import importlib
        from fastapi import HTTPException
        from app.routes import public_router
        trust_mod = importlib.import_module("app.routes.trust_router")
        for state in (
            {"status": "HELD_IN_ESCROW", "dispute_status": "NONE"},
            {"status": "REFUNDED", "dispute_status": "NONE"},
            {"status": "RETIRED", "dispute_status": "OPEN"},
        ):
            with self.subTest(state=state), patch.object(
                trust_mod, "_certificate_or_404", return_value={**state, "id": "CX-test"}
            ):
                with self.assertRaises(HTTPException) as raised:
                    public_router.public_verify("CX-test")
                self.assertEqual(raised.exception.status_code, 404)

    def test_unverified_or_tampered_ledger_does_not_claim_retired(self):
        import importlib
        trust_mod = importlib.import_module("app.routes.trust_router")
        cert = {"id": "CX-tamper-01", "farm_id": "farm-tamper", "status": "RETIRED", "dispute_status": "NONE", "volume_mt": 4.0}
        with patch.object(trust_mod, "_certificate_or_404", return_value=cert):
            res_empty = client.get("/verify/CX-tamper-01")
            self.assertEqual(res_empty.status_code, 200)
            self.assertEqual(res_empty.json()["status"], "UNVERIFIED")
            self.assertFalse(res_empty.json()["ledger"]["verified"])
            with patch("app.services.ledger.get_chain", return_value=[{"seq": 0, "type": "RETIRE", "ts": "", "hash": "bad", "prev_hash": "0"}]), \
                 patch("app.services.ledger.verify_chain", return_value={"valid": False, "length": 1, "tail_hash": "bad"}):
                res_bad = client.get("/verify/CX-tamper-01")
                self.assertEqual(res_bad.status_code, 200)
                self.assertEqual(res_bad.json()["status"], "UNVERIFIED")
                self.assertFalse(res_bad.json()["ledger"]["verified"])


class BackupIntegrityTests(unittest.TestCase):
    def test_backup_table_list_checksums_and_readability(self):
        repo_root = str(Path(__file__).resolve().parents[2])
        if repo_root not in sys.path:
            sys.path.insert(0, repo_root)
        from scripts import backup_data
        required = {"consent_records", "privacy_requests", "corporate_settings", "support_tickets", "fpo_members", "land_registry"}
        self.assertTrue(required.issubset(set(backup_data.TABLES_TO_BACKUP)))
        with tempfile.TemporaryDirectory() as tmp:
            payload = b'{"ok":true}'
            manifest = {"timestamp": "test", "tables": {}, "files": [], "checksums": {
                "sample.json": hashlib.sha256(payload).hexdigest()
            }}
            archive = Path(tmp) / "valid.tar.gz"
            with tarfile.open(archive, "w:gz") as tar:
                data = Path(tmp) / "sample.json"
                data.write_bytes(payload)
                mf = Path(tmp) / "manifest.json"
                mf.write_text(json.dumps(manifest), encoding="utf-8")
                tar.add(data, arcname="sample.json")
                tar.add(mf, arcname="manifest.json")
            self.assertTrue(backup_data.verify_backup(str(archive)))
            manifest["checksums"]["sample.json"] = "0" * 64
            with tarfile.open(archive, "w:gz") as tar:
                tar.add(data, arcname="sample.json")
                mf.write_text(json.dumps(manifest), encoding="utf-8")
                tar.add(mf, arcname="manifest.json")
            self.assertFalse(backup_data.verify_backup(str(archive)))


class MLFeatureContractTests(unittest.TestCase):
    def setUp(self):
        self.originals = {
            name: getattr(ml_service, name) for name in (
                "_models_loaded", "_serving_enabled", "_bio_feature_cols",
                "_soc_feature_cols", "_feature_scaler", "_bio_quantiles", "_soc_quantiles",
                "_soc_feature_scaler",
            )
        }

    def tearDown(self):
        for name, value in self.originals.items():
            setattr(ml_service, name, value)

    def test_models_require_every_declared_feature_and_soc_supports_s2_subset(self):
        ml_service._models_loaded = True
        ml_service._serving_enabled = {"biodiversity": True, "soc": True}
        ml_service._bio_feature_cols = ["NDVI", "NDWI"]
        ml_service._soc_feature_cols = ml_service.FEATURE_ORDER[:28]

        scaler = MagicMock()
        scaler.transform.side_effect = lambda data: data
        ml_service._feature_scaler = scaler
        ml_service._soc_feature_scaler = scaler
        model = MagicMock()
        model.predict.return_value = [1.0]
        ml_service._bio_quantiles = {0.1: model, 0.5: model, 0.9: model}
        ml_service._soc_quantiles = {0.1: model, 0.5: model, 0.9: model}
        with patch.object(ml_service, "_load_models", return_value=ml_service._serving_enabled):
            partial = ml_service.predict_biodiversity(0.5, features={"NDVI": 0.5})
            self.assertEqual(partial["ml_source"], "heuristic_ndvi")
            feats = {name: 1.0 for name in ml_service.FEATURE_ORDER[:28]}
            soc = ml_service.predict_soc(feats)
            self.assertEqual(soc["ml_source"], "quantile_regressor_v1_soc")
            ml_service._soc_feature_scaler = None
            no_soc_scaler = ml_service.predict_soc(feats)
            self.assertEqual(no_soc_scaler["ml_source"], "unavailable")
            ml_service._soc_feature_scaler = scaler
        self.assertEqual(scaler.transform.call_args_list[-1].args[0].shape[1], 28)

    def test_soc_gate_rejects_malformed_or_soilgrids_feature_declarations(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            models_dir = root / "ml" / "models"
            models_dir.mkdir(parents=True)
            (models_dir / "feature_scaler.pkl").write_bytes(b"stub")
            (models_dir / "soc_feature_scaler.pkl").write_bytes(b"stub")
            for name in (
                "biodiversity_quantile_0.1.pkl", "biodiversity_quantile_0.5.pkl", "biodiversity_quantile_0.9.pkl",
                "soc_quantile_0.1.pkl", "soc_quantile_0.5.pkl", "soc_quantile_0.9.pkl",
            ):
                (models_dir / name).write_bytes(b"stub")
            bad_card = {
                "features_source": "extracted",
                "feature_cols": ml_service.FEATURE_ORDER[:26],
                "biodiversity": {"quantile": {"test": {"r2": -0.1}}},
                "soc": {
                    "feature_cols": ["BAD_EXTRA", *ml_service.FEATURE_ORDER[:26], "SOILGRIDS_SOC_STOCK"],
                    "quantile": {"test": {"r2": 0.8}},
                },
            }
            (models_dir / "model_card.json").write_text(json.dumps(bad_card), encoding="utf-8")
            with patch.object(ml_service, "BASE_DIR", str(root)), \
                 patch.object(ml_service, "_models_loaded", False), \
                 patch.object(ml_service, "_serving_enabled", {"biodiversity": False, "soc": False}), \
                 patch("joblib.load", return_value=MagicMock()):
                status = ml_service._load_models()
                self.assertFalse(status["soc"])

            bio_only_card = {
                "features_source": "extracted",
                "biodiversity": {
                    "feature_cols": ml_service.FEATURE_ORDER[:26],
                    "quantile": {"test": {"r2": 0.4}},
                },
                "soc": {"quantile": {"test": {"r2": 0.8}}},
            }
            (models_dir / "model_card.json").write_text(json.dumps(bio_only_card), encoding="utf-8")
            with patch.object(ml_service, "BASE_DIR", str(root)), \
                 patch.object(ml_service, "_models_loaded", False), \
                 patch.object(ml_service, "_serving_enabled", {"biodiversity": False, "soc": False}), \
                 patch("joblib.load", return_value=MagicMock()):
                status = ml_service._load_models()
                self.assertTrue(status["biodiversity"])
                self.assertFalse(status["soc"])

            import numpy as np
            from sklearn.preprocessing import StandardScaler
            wrong_scaler = StandardScaler().fit(np.zeros((2, 33)))
            good_card = {
                "features_source": "extracted",
                "feature_cols": ml_service.FEATURE_ORDER[:26],
                "biodiversity": {"quantile": {"test": {"r2": -0.1}}},
                "soc": {"feature_cols": ml_service.FEATURE_ORDER[:26], "quantile": {"test": {"r2": 0.8}}},
            }
            (models_dir / "model_card.json").write_text(json.dumps(good_card), encoding="utf-8")

            def _load_mismatched_scaler(path):
                return wrong_scaler if str(path).endswith("soc_feature_scaler.pkl") else MagicMock()

            with patch.object(ml_service, "BASE_DIR", str(root)), \
                 patch.object(ml_service, "_models_loaded", False), \
                 patch.object(ml_service, "_serving_enabled", {"biodiversity": False, "soc": False}), \
                 patch("joblib.load", side_effect=_load_mismatched_scaler):
                status = ml_service._load_models()
                self.assertFalse(status["soc"])

    def test_blockchain_write_auth_and_cors_contract_is_explicit(self):
        root = Path(__file__).resolve().parents[2]
        index = (root / "backend/src/index.js").read_text(encoding="utf-8")
        credits = (root / "backend/src/routes/credits.js").read_text(encoding="utf-8")
        self.assertIn("CORS_ORIGINS", index)
        self.assertIn("allowedOrigins.length === 0", index)
        self.assertIn("allowedOrigins.includes(origin)", index)
        self.assertIn("BLOCKCHAIN_API_SECRET", credits)
        self.assertNotIn("process.env.RPC_URL", credits)
        self.assertIn("crypto.timingSafeEqual", credits)
        self.assertIn("x-internal-key", credits)
        self.assertIn("Bearer", credits)
        for route in ("/mint", "/list", "/buy", "/retire"):
            self.assertIn(route, credits)


if __name__ == "__main__":
    unittest.main()

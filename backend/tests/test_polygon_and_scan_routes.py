"""Tests for polygon_service, analyze_router concurrency, and farms_router polygon/area validation."""
import math
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

for _k in ("SUPABASE_URL", "SUPABASE_SERVICE_ROLE_KEY", "VITE_SUPABASE_URL", "VITE_SUPABASE_ANON_KEY"):
    os.environ.pop(_k, None)
os.environ["SUPABASE_URL"] = ""
os.environ["SUPABASE_SERVICE_ROLE_KEY"] = ""

from fastapi.testclient import TestClient  # noqa: E402
from app.main import app  # noqa: E402
from app import supabase_db as _db  # noqa: E402
from app.services import polygon_service as poly  # noqa: E402
from app.security import create_access_token  # noqa: E402

# hermetic db reset
_db._supabase = None
_db._ready = False

client = TestClient(app)


class PolygonServiceTests(unittest.TestCase):
    def test_polygon_area_hectares_standard(self):
        # 0.01 deg x 0.01 deg near lat 0 -> ~111320 * 110540 * 1e-4 m^2 / 10000 ha
        geojson = {
            "type": "Polygon",
            "coordinates": [[[0.0, 0.0], [0.01, 0.0], [0.01, 0.01], [0.0, 0.01], [0.0, 0.0]]],
        }
        area = poly.polygon_area_hectares(geojson)
        self.assertGreater(area, 100)
        self.assertLess(area, 150)

    def test_polygon_area_with_3d_coordinates(self):
        # Coordinates with altitude [lon, lat, elevation] must not crash unpack
        geojson = {
            "type": "Feature",
            "geometry": {
                "type": "Polygon",
                "coordinates": [
                    [[78.48, 17.38, 500.0], [78.49, 17.38, 505.0], [78.49, 17.39, 510.0], [78.48, 17.39, 502.0], [78.48, 17.38, 500.0]]
                ],
            },
        }
        area = poly.polygon_area_hectares(geojson)
        self.assertGreater(area, 0.0)

    def test_polygon_area_degenerate(self):
        self.assertEqual(poly.polygon_area_hectares({}), 0.0)
        self.assertEqual(poly.polygon_area_hectares({"type": "Polygon", "coordinates": []}), 0.0)
        self.assertEqual(poly.polygon_area_hectares({"type": "Polygon", "coordinates": [[[0, 0], [1, 1]]]}), 0.0)

    def test_validate_polygon_geojson_checks(self):
        # Non-dict
        ok, msg = poly.validate_polygon_geojson("not a dict")
        self.assertFalse(ok)
        self.assertIn("object", msg)

        # Invalid geometry type
        ok, msg = poly.validate_polygon_geojson({"type": "Point", "coordinates": [0, 0]})
        self.assertFalse(ok)
        self.assertIn("Polygon", msg)

        # Too few positions (<4)
        ok, msg = poly.validate_polygon_geojson({"type": "Polygon", "coordinates": [[[0, 0], [1, 1], [0, 0]]]})
        self.assertFalse(ok)
        self.assertIn("at least 4", msg)

        # Non-finite coordinates
        ok, msg = poly.validate_polygon_geojson({
            "type": "Polygon",
            "coordinates": [[[0, 0], [float("nan"), 1], [1, 0], [0, 0]]],
        })
        self.assertFalse(ok)
        self.assertIn("Invalid coordinate", msg)

        # Out of WGS84 range
        ok, msg = poly.validate_polygon_geojson({
            "type": "Polygon",
            "coordinates": [[[0, 0], [200, 10], [1, 0], [0, 0]]],
        })
        self.assertFalse(ok)
        self.assertIn("WGS84", msg)

        # Unclosed ring
        ok, msg = poly.validate_polygon_geojson({
            "type": "Polygon",
            "coordinates": [[[0, 0], [1, 0], [1, 1], [0, 1]]],
        })
        self.assertFalse(ok)
        self.assertIn("closed", msg)

        # Span >= 60 degrees
        ok, msg = poly.validate_polygon_geojson({
            "type": "Polygon",
            "coordinates": [[[0, 0], [61, 0], [61, 1], [0, 1], [0, 0]]],
        })
        self.assertFalse(ok)
        self.assertIn("scan limit", msg)

        # Valid polygon (Feature)
        ok, msg = poly.validate_polygon_geojson({
            "type": "Feature",
            "geometry": {
                "type": "Polygon",
                "coordinates": [[[78.48, 17.38], [78.49, 17.38], [78.49, 17.39], [78.48, 17.39], [78.48, 17.38]]],
            },
        })
        self.assertTrue(ok)
        self.assertEqual(msg, "")

    def test_ray_casting_containment(self):
        # Square with a hole in the center
        # Outer ring: [0, 0] to [10, 10]
        # Hole: [3, 3] to [7, 7]
        poly_with_hole = {
            "type": "Feature",
            "geometry": {
                "type": "Polygon",
                "coordinates": [
                    [[0, 0], [10, 0], [10, 10], [0, 10], [0, 0]],
                    [[3, 3], [7, 3], [7, 7], [3, 7], [3, 3]],
                ],
            },
        }

        # Point inside outer ring but outside hole: (1, 1) -> inside
        self.assertTrue(poly.point_in_polygon(latitude=1.0, longitude=1.0, geojson=poly_with_hole))

        # Point inside hole: (5, 5) -> outside
        self.assertFalse(poly.point_in_polygon(latitude=5.0, longitude=5.0, geojson=poly_with_hole))

        # Point outside outer ring: (15, 15) -> outside
        self.assertFalse(poly.point_in_polygon(latitude=15.0, longitude=15.0, geojson=poly_with_hole))

        # Point on boundary: (5, 0) -> inside
        self.assertTrue(poly.point_in_polygon(latitude=0.0, longitude=5.0, geojson=poly_with_hole))

        # verify_inside_boundary
        inside, reason = poly.verify_inside_boundary(1.0, 1.0, poly_with_hole)
        self.assertTrue(inside)
        self.assertIn("verified inside", reason)

        inside_hole, reason_hole = poly.verify_inside_boundary(5.0, 5.0, poly_with_hole)
        self.assertFalse(inside_hole)
        self.assertIn("outside", reason_hole)


class FarmEnrollmentValidationTests(unittest.TestCase):
    def setUp(self):
        self.token = create_access_token({"phone": "9999999999", "role": "farmer", "name": "Farmer Test"})
        self.headers = {"Authorization": f"Bearer {self.token}"}

    def test_save_farm_rejects_unclosed_polygon(self):
        unclosed = {
            "name": "Bad Farm",
            "crop_type": "Rice",
            "geojson": {
                "type": "Feature",
                "geometry": {
                    "type": "Polygon",
                    "coordinates": [[[78.48, 17.38], [78.49, 17.38], [78.49, 17.39], [78.48, 17.39]]],
                },
            },
        }
        res = client.post("/save-farm", json={"farm": unclosed}, headers=self.headers)
        body = res.json()
        self.assertFalse(body["success"])
        self.assertIn("closed", body["message"])

    def test_save_farm_rejects_oversized_area(self):
        # 12,000 ha area
        oversized = {
            "name": "Giant Farm",
            "crop_type": "Rice",
            "area_hectares": 12000.0,
            "geojson": {
                "type": "Feature",
                "geometry": {
                    "type": "Polygon",
                    "coordinates": [[[78.48, 17.38], [78.49, 17.38], [78.49, 17.39], [78.48, 17.39], [78.48, 17.38]]],
                },
            },
        }
        res = client.post("/save-farm", json={"farm": oversized}, headers=self.headers)
        body = res.json()
        self.assertFalse(body["success"])
        self.assertIn("exceeds the 10,000 ha limit", body["message"])

    def test_save_farm_rejects_zero_or_negative_area(self):
        zero_area = {
            "name": "Zero Farm",
            "crop_type": "Rice",
            "area_hectares": -5.0,
            "geojson": {
                "type": "Feature",
                "geometry": {
                    "type": "Polygon",
                    "coordinates": [[[78.48, 17.38], [78.49, 17.38], [78.49, 17.39], [78.48, 17.39], [78.48, 17.38]]],
                },
            },
        }
        res = client.post("/save-farm", json={"farm": zero_area}, headers=self.headers)
        body = res.json()
        self.assertFalse(body["success"])
        self.assertIn("greater than zero", body["message"])


class AnalyzeRouteConcurrencyAndFallbackTests(unittest.TestCase):
    def test_analyze_rejects_unclosed_polygon(self):
        bad_poly = {
            "type": "Feature",
            "geometry": {
                "type": "Polygon",
                "coordinates": [[[78.48, 17.38], [78.49, 17.38], [78.49, 17.39], [78.48, 17.39]]],
            },
        }
        res = client.post("/analyze", json={"geojson": bad_poly, "crop_type": "Rice"})
        body = res.json()
        self.assertFalse(body["success"])
        self.assertIn("closed", body["message"])

    def test_analyze_handles_fallback_when_satellite_unavailable(self):
        good_poly = {
            "type": "Feature",
            "geometry": {
                "type": "Polygon",
                "coordinates": [[[78.48, 17.38], [78.49, 17.38], [78.49, 17.39], [78.48, 17.39], [78.48, 17.38]]],
            },
        }
        res = client.post("/analyze", json={"geojson": good_poly, "crop_type": "Rice"})
        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertTrue(body["success"])
        # Either live satellite values or honest fallback empty fields
        self.assertIn("ndvi", body)
        self.assertIn("area_hectares", body)
        self.assertIn("total_credits", body)

    def test_analyze_live_ee_mock_preserves_partial_features_and_completed_cycle(self):
        from unittest.mock import MagicMock, patch
        from app import gee_runtime

        def _make_chain(payload):
            class _ScalarMock:
                def __init__(self, val):
                    self._val = val

                def getInfo(self):
                    return self._val

                def get(self, _idx):
                    return self

            class _ChainMock:
                def __call__(self, *args, **kwargs):
                    return self

                def __getitem__(self, _key):
                    return self

                def __getattr__(self, name):
                    if name.startswith("__") and name.endswith("__"):
                        raise AttributeError(name)
                    if name == "getInfo":
                        return lambda: payload
                    if name == "get":
                        return lambda k: _ScalarMock(0.58) if k == "NDVI" else (
                            _ScalarMock("S2A_TEST") if k == "system:index" else self
                        )
                    if name == "values":
                        return lambda: _ScalarMock(0.42)
                    if name == "area":
                        return lambda: _ScalarMock(10000.0)
                    return self

            return _ChainMock()

        payload = {
            "s2": {"NDVI": 0.58, "NDWI": -0.2, "SAVI": 0.45, "B4": 900.0, "B8": 2800.0, "B11": 2100.0,
                   "NDVI_STD": 0.08, "B8_VAR": 500000.0, "NDRE": 0.35, "IRECI": 0.4, "CIre": 1.1,
                   "NDVI_RANGE": 0.4, "NDVI_AMPLITUDE": 0.4, "NDVI_INTEGRAL": 150.0, "SOS_DOY": 60.0, "EOS_DOY": 290.0},
            "kharif": {"KHARIF_NDVI": 0.62},
            "rabi": {},
            "terrain": {"ELEVATION": 120.0, "SLOPE": 2.0, "ASPECT": 180.0},
            "sar": {},
            "soilgrids_prior": {"SOILGRIDS_SOC_MEAN": 12.0, "SOILGRIDS_SOC_STOCK": 46.8},
        }
        chain = _make_chain(payload)
        fake_ee = MagicMock()
        fake_ee.Geometry.Polygon.return_value = chain
        fake_ee.ImageCollection.return_value = chain
        fake_ee.Image.return_value = chain
        fake_ee.Image.cat.return_value = chain
        fake_ee.Image.constant.return_value = chain
        fake_ee.Terrain.slope.return_value = chain
        fake_ee.Terrain.aspect.return_value = chain
        fake_ee.Dictionary.return_value = chain

        good_poly = {
            "type": "Feature",
            "geometry": {
                "type": "Polygon",
                "coordinates": [[[80.38, 17.01], [80.39, 17.01], [80.39, 17.02], [80.38, 17.02], [80.38, 17.01]]],
            },
        }
        with patch.object(gee_runtime, "earth_engine_ready", True), \
             patch.dict("sys.modules", {"ee": fake_ee}), \
             patch("app.routes.analyze_router._with_ee_backoff", side_effect=lambda fn: fn()):
            res = client.post("/analyze", json={"geojson": good_poly, "crop_type": "Rice"})
        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertTrue(body["success"], body)
        self.assertAlmostEqual(body["ndvi"], 0.58, places=2)
        self.assertIn("ci90", body["scan_estimate"])
        self.assertGreater(body["carbon_tonnes"], 0)

    def test_analyze_live_ee_guards_empty_s1_and_denied_soilgrids(self):
        from unittest.mock import MagicMock, patch
        from app import gee_runtime

        payload = {
            "s2": {"NDVI": 0.58, "NDWI": -0.2, "SAVI": 0.45, "B4": 900.0, "B8": 2800.0, "B11": 2100.0,
                   "NDVI_STD": 0.08, "B8_VAR": 500000.0, "NDRE": 0.35, "IRECI": 0.4, "CIre": 1.1,
                   "NDVI_RANGE": 0.4, "NDVI_AMPLITUDE": 0.4, "NDVI_INTEGRAL": 150.0, "SOS_DOY": 60.0, "EOS_DOY": 290.0},
            "kharif": {"KHARIF_NDVI": 0.62},
            "rabi": {},
            "terrain": {"ELEVATION": 120.0, "SLOPE": 2.0, "ASPECT": 180.0},
        }

        class _ScalarMock:
            def __init__(self, val):
                self._val = val

            def getInfo(self):
                return self._val

            def get(self, _idx):
                return self

        class _ChainMock:
            def __call__(self, *args, **kwargs):
                return self

            def __getitem__(self, _key):
                return self

            def __getattr__(self, name):
                if name.startswith("__") and name.endswith("__"):
                    raise AttributeError(name)
                if name == "getInfo":
                    return lambda: payload
                if name == "get":
                    return lambda k: _ScalarMock(0.58) if k == "NDVI" else (
                        _ScalarMock("S2A_TEST") if k == "system:index" else self
                    )
                if name == "values":
                    return lambda: _ScalarMock(0.42)
                if name == "area":
                    return lambda: _ScalarMock(10000.0)
                return self

        chain = _ChainMock()
        s1_chain = MagicMock()
        s1_chain.filterBounds.return_value = s1_chain
        s1_chain.filterDate.return_value = s1_chain
        s1_chain.filter.return_value = s1_chain
        s1_chain.size.return_value.getInfo.return_value = 0

        def _image_collection(asset_id):
            if asset_id == "COPERNICUS/S1_GRD":
                return s1_chain
            return chain

        def _image(asset_id=None):
            if isinstance(asset_id, str) and asset_id.startswith("projects/soilgrids-isric/"):
                raise RuntimeError("EE asset access denied")
            return chain

        fake_ee = MagicMock()
        fake_ee.Geometry.Polygon.return_value = chain
        fake_ee.ImageCollection.side_effect = _image_collection
        fake_ee.Image.side_effect = _image
        fake_ee.Image.cat.return_value = chain
        fake_ee.Image.constant.return_value = chain
        fake_ee.Terrain.slope.return_value = chain
        fake_ee.Terrain.aspect.return_value = chain

        good_poly = {
            "type": "Feature",
            "geometry": {
                "type": "Polygon",
                "coordinates": [[[80.38, 17.01], [80.39, 17.01], [80.39, 17.02], [80.38, 17.02], [80.38, 17.01]]],
            },
        }
        captured = {}

        def _capture_predict(**kwargs):
            captured["features"] = kwargs.get("features")
            return {
                "biodiversity_score": 55.0,
                "ml_source": "heuristic_ndvi",
                "confidence": 0.4,
                "ci90": [40.0, 70.0],
                "confidence_basis": "test",
            }

        with patch.object(gee_runtime, "earth_engine_ready", True), \
             patch.dict("sys.modules", {"ee": fake_ee}), \
             patch("app.routes.analyze_router._with_ee_backoff", side_effect=lambda fn: fn()), \
             patch("app.services.ml_service.predict_biodiversity", side_effect=_capture_predict):
            res = client.post("/analyze", json={"geojson": good_poly, "crop_type": "Rice"})
        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertTrue(body["success"], body)
        self.assertIsNotNone(captured.get("features"))
        self.assertEqual(captured["features"].get("NDVI"), 0.58)
        self.assertEqual(captured["features"].get("ELEVATION"), 120.0)
        self.assertEqual(captured["features"].get("KHARIF_NDVI"), 0.62)
        s1_chain.median.assert_not_called()


if __name__ == "__main__":
    unittest.main()

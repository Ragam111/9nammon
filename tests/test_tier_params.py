"""app/tier_params.validate_params: Layer 4 parameter checks per tier."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.tier_params import TIER_LIMITS, validate_params  # noqa: E402


class TierParamsTests(unittest.TestCase):
    def test_defaults_fill_to_tier_caps(self):
        ok, p = validate_params("free", None)
        self.assertTrue(ok)
        self.assertEqual(p["max_tokens"], TIER_LIMITS["free"]["max_tokens"])
        self.assertEqual(p["num_ctx"], TIER_LIMITS["free"]["num_ctx"])

    def test_free_cap_lower_than_paid(self):
        self.assertLess(TIER_LIMITS["free"]["max_tokens"], TIER_LIMITS["paid"]["max_tokens"])
        ok, err = validate_params("free", {"max_tokens": 4096})
        self.assertFalse(ok)
        self.assertIn("free plan", err)
        ok, p = validate_params("paid", {"max_tokens": 4096})
        self.assertTrue(ok)
        self.assertEqual(p["max_tokens"], 4096)

    def test_unknown_param_and_tier(self):
        self.assertEqual(validate_params("free", {"temprature": 1})[0], False)
        self.assertIn("temprature", validate_params("free", {"temprature": 1})[1])
        self.assertFalse(validate_params("gold", {})[0])
        self.assertFalse(validate_params("free", ["x"])[0])

    def test_ranges_and_types(self):
        self.assertFalse(validate_params("paid", {"temperature": 2.5})[0])
        self.assertFalse(validate_params("paid", {"temperature": True})[0])
        self.assertFalse(validate_params("paid", {"top_p": -0.1})[0])
        self.assertFalse(validate_params("paid", {"max_tokens": 10.5})[0])
        self.assertFalse(validate_params("paid", {"num_ctx": 100})[0])
        ok, p = validate_params("paid", {"temperature": 0, "top_p": 0.9, "num_ctx": 4096.0})
        self.assertTrue(ok)
        self.assertEqual((p["temperature"], p["num_ctx"]), (0.0, 4096))

    def test_stop(self):
        self.assertEqual(validate_params("free", {"stop": "END"})[1]["stop"], ["END"])
        self.assertFalse(validate_params("free", {"stop": ["a"] * 5})[0])
        self.assertFalse(validate_params("free", {"stop": [""]})[0])


if __name__ == "__main__":
    unittest.main()

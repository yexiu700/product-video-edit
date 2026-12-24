"""来源路径识别的通用边界回归。"""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "footage-ingest/scripts"))

from market import provenance


class ProvenanceTest(unittest.TestCase):
    def test_market_codes_require_token_boundaries(self):
        self.assertEqual(provenance("DSCN0001.mp4")["source_market"], "UNKNOWN")
        self.assertEqual(provenance("CN/素材/clip.mp4")["source_market"], "CN")
        self.assertEqual(provenance("OVERSEAS/素材/clip.mp4")["source_market"], "OVERSEAS")

    def test_chinese_market_markers_remain_supported(self):
        self.assertEqual(provenance("国内素材/clip.mp4")["source_market"], "CN")
        self.assertEqual(provenance("海外素材/clip.mp4")["source_market"], "OVERSEAS")


if __name__ == "__main__":
    unittest.main()

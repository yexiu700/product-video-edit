"""Synthetic FFmpeg tests for the reusable silent plate renderer."""

from __future__ import annotations

import copy
import hashlib
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import mkdtemp

ROOT = Path(__file__).resolve().parents[1]
SCRIPT_DIR = ROOT / "product-video-edit" / "scripts"
sys.path.insert(0, str(SCRIPT_DIR))
from render_cuts import render_plate  # noqa: E402


class RenderPlateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.work = Path(mkdtemp(prefix="render-plate-test-"))
        cls.source = cls.work / "blocks.mp4"
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-nostdin",
                "-f",
                "lavfi",
                "-i",
                "color=c=red:s=64x48:r=10:d=2",
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                str(cls.source),
            ],
            check=True,
        )
        cls.source_hash = hashlib.sha256(cls.source.read_bytes()).hexdigest()

    def board(self, frames: int = 20) -> dict:
        return {
            "id": "variant-a",
            "project": {"width": 64, "height": 48, "fps": 10},
            "shots": [
                {
                    "id": "first",
                    "start_frame": 0,
                    "end_frame": frames // 2,
                    "selected": {
                        "path": str(self.source),
                        "sha256": self.source_hash,
                        "clip_id": "clip-a",
                        "version_id": "v1",
                        "start_ms": 0,
                        "end_ms": 1000,
                        "speed": 1.0,
                    },
                },
                {
                    "id": "second",
                    "start_frame": frames // 2,
                    "end_frame": frames,
                    "selected": {
                        "path": str(self.source),
                        "sha256": self.source_hash,
                        "clip_id": "clip-b",
                        "version_id": "v1",
                        "start_ms": 1000,
                        "end_ms": 2000,
                        "speed": 1.0,
                    },
                },
            ],
        }

    def test_cross_variant_and_partial_rework_hit_cache(self) -> None:
        cache = self.work / "cache"
        first = render_plate(self.board(), self.work / "a.mp4", cache)
        self.assertEqual(
            (first["frames"], first["rendered_shots"], first["cache_hits"]), (20, 2, 0)
        )
        variant = copy.deepcopy(self.board())
        variant["id"] = "variant-b"
        variant["shots"][1]["selected"]["speed"] = 0.5
        second = render_plate(variant, self.work / "b.mp4", cache)
        self.assertEqual(second["frames"], 20)
        self.assertEqual(second["cache_hits"], 1)
        self.assertEqual(second["rendered_shots"], 1)

    def test_corrupt_cache_is_rendered_again(self) -> None:
        cache = self.work / "corrupt-cache"
        board = self.board(frames=10)
        first = render_plate(board, self.work / "c1.mp4", cache)
        self.assertEqual(first["rendered_shots"], 2)
        media = next(cache.glob("*.mp4"))
        media.write_bytes(b"corrupted")
        second = render_plate(board, self.work / "c2.mp4", cache)
        self.assertEqual(second["cache_hits"], 1)
        self.assertEqual(second["rendered_shots"], 1)

    def test_source_hash_and_short_source_are_rejected(self) -> None:
        board = self.board()
        board["shots"][0]["selected"]["sha256"] = "0" * 64
        with self.assertRaises(ValueError):
            render_plate(board, self.work / "bad-hash.mp4", self.work / "bad-cache")
        short = self.board(frames=22)
        with self.assertRaises(ValueError):
            render_plate(short, self.work / "short.mp4", self.work / "short-cache")

    def test_ntsc_millisecond_boundary_keeps_covering_frame(self) -> None:
        source = self.work / "ntsc.mp4"
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-nostdin",
                "-f",
                "lavfi",
                "-i",
                "color=c=blue:s=64x48:r=30000/1001:d=4.8",
                "-frames:v",
                "143",
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                str(source),
            ],
            check=True,
        )
        selected_hash = hashlib.sha256(source.read_bytes()).hexdigest()
        board = {
            "project": {"width": 64, "height": 48, "fps": 30},
            "shots": [
                {
                    "id": "ntsc",
                    "start_frame": 0,
                    "end_frame": 90,
                    "selected": {
                        "path": str(source),
                        "sha256": selected_hash,
                        "start_ms": 735,
                        "end_ms": 3735,
                        "speed": 1.0,
                    },
                }
            ],
        }
        result = render_plate(board, self.work / "ntsc-out.mp4", self.work / "ntsc-cache")
        self.assertEqual(result["frames"], 90)


if __name__ == "__main__":
    unittest.main()

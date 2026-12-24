"""屏区 QC 的离线标准库测试；合成视频只写入仓库外 screens-lab。"""

from __future__ import annotations

import json
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import gettempdir, mkdtemp

REPO = Path(__file__).resolve().parent.parent
SCRIPT = REPO / "footage-ingest" / "scripts" / "screen_qc.py"
LAB = Path(gettempdir()) / "screens-lab"


def make_video(path: Path, source: str) -> None:
    command = [
        "ffmpeg",
        "-nostdin",
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-f",
        "lavfi",
        "-i",
        source,
        "-t",
        "2",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        str(path),
    ]
    subprocess.run(command, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)


class ScreenQCTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        LAB.mkdir(parents=True, exist_ok=True)

    def setUp(self) -> None:
        # 合成样本留在仓库外 screens-lab，避免测试脚本执行批量删除。
        self.root = Path(mkdtemp(prefix="case-", dir=LAB))

    def qc(self, name: str, source: str) -> dict:
        path = self.root / f"{name}.mp4"
        make_video(path, source)
        proc = subprocess.run(
            [sys.executable, "-X", "utf8", str(SCRIPT), "--media", str(path), "--roi", "0,0,1,1"],
            check=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        return json.loads(proc.stdout)

    def test_normal_is_low_but_still_manual(self) -> None:
        report = self.qc("normal", "color=c=gray:size=160x90:rate=8:duration=2")
        self.assertEqual(report["status"], "needs_manual_review")
        self.assertEqual(report["risk"]["level"], "low")
        self.assertFalse(report["risk"]["automatic_release"])
        self.assertTrue(report["risk"]["manual_review_required"])
        self.assertEqual(report["range"]["frames_decoded"], 16)

    def test_flicker_is_reported(self) -> None:
        report = self.qc(
            "flicker",
            "nullsrc=size=160x90:rate=8,geq=lum='if(eq(mod(N,2),0),40,210)'",
        )
        ids = {rule["id"] for rule in report["rules"] if rule["triggered"]}
        self.assertIn("brightness_flicker", ids)
        self.assertGreaterEqual(report["metrics"]["brightness"]["large_jump_fraction"], 0.9)

    def test_horizontal_bands_are_reported(self) -> None:
        report = self.qc(
            "bands",
            "nullsrc=size=160x90:rate=8,geq=lum='if(lt(mod(Y,8),4),30,220)'",
        )
        ids = {rule["id"] for rule in report["rules"] if rule["triggered"]}
        self.assertIn("horizontal_bands", ids)

    def test_overexposure_is_reported(self) -> None:
        report = self.qc("white", "color=c=white:size=160x90:rate=8:duration=2")
        rule = next(rule for rule in report["rules"] if rule["id"] == "highlight_clipping")
        self.assertTrue(rule["triggered"])
        self.assertEqual(rule["severity"], "high")
        self.assertGreaterEqual(report["metrics"]["highlight_clipping"]["max_clip_fraction"], 0.99)

    def test_invalid_roi_does_not_fallback_to_full_frame(self) -> None:
        path = self.root / "normal.mp4"
        make_video(path, "color=c=gray:size=160x90:rate=8:duration=1")
        proc = subprocess.run(
            [sys.executable, str(SCRIPT), "--media", str(path), "--roi", "0.8,0,0.4,1"],
            text=True,
            encoding="utf-8",
            errors="replace",
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        self.assertEqual(proc.returncode, 2)
        self.assertIn("--roi", proc.stderr)


if __name__ == "__main__":
    unittest.main()

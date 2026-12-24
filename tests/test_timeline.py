"""真实 CLI 验证。合成单镜时间线，临时快照不引用任何公司素材。"""

import json
import os
import sqlite3
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import mkdtemp

ROOT = Path(__file__).resolve().parents[1]
SEARCH = ROOT / "footage-search/scripts"
sys.path.insert(0, str(SEARCH))
from catalogue import SCHEMA, digest


class Timeline(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.work = Path(mkdtemp(prefix="cut-audit-"))
        cls.db = cls.work / "synthetic.sqlite3"
        cls.video = cls.work / "sample.mp4"
        cls.csv = cls.work / "timeline.csv"
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-nostdin",
                "-f",
                "lavfi",
                "-i",
                "color=gray:s=160x90:d=2:r=10",
                "-c:v",
                "libx264",
                str(cls.video),
            ],
            check=True,
        )
        cls.csv.write_text(
            "入帧,出帧不含,源片ID,素材入秒,素材出秒,速度,市场,版本ID,原文\n"
            "0,20,clip,0,2,1,CN,v1,出差\n",
            "utf-8-sig",
        )
        r = dict(
            clip_id="clip",
            source_sha256="fake-source",
            source_in_ms=0,
            version_id="v1",
            state="ready",
            market_scope=["CN"],
            purpose="通用画面",
            claim_markets={},
            verified_model=None,
            relative_path=cls.video.name,
            duration_ms=2000,
            visual="纯色测试画面",
            tag="单镜",
            action="展示",
            category="通用产品",
            review={"core_ms": [200, 1200], "safe_ms": [0, 2000]},
            sha256=digest(cls.video),
        )
        con = sqlite3.connect(cls.db)
        con.executescript(SCHEMA)
        con.execute(
            "insert into meta values('rulebook',?)",
            ((ROOT / "footage-ingest/assets/product_facts.json").read_text("utf8"),),
        )
        con.execute(
            "insert into shots(clip_id,state,data) values('clip','ready',?)", (json.dumps(r),)
        )
        con.commit()
        con.close()

    def run_check(self, *options):
        cmd = [
            sys.executable,
            "-X",
            "utf8",
            str(ROOT / "product-video-edit/scripts/clips.py"),
            "--db",
            self.db,
            "--media",
            self.work,
            "check",
            self.csv,
            "--market",
            "CN",
            "--fps",
            "10",
            "--strict",
            *options,
        ]
        return subprocess.run(
            cmd,
            capture_output=True,
            encoding="utf8",
            env=dict(os.environ, FOOTAGE_SEARCH_DIR=str(SEARCH.parent)),
        )

    def test_unsigned_then_signed(self):
        template = self.work / "blank.json"
        output = self.run_check("--review-template", template)
        self.assertEqual(output.returncode, 2, output.stderr)
        self.assertEqual(json.loads(output.stdout)["p0"]["status"], "待审")
        form = json.loads(template.read_text("utf8"))
        form["reviewer"] = "synthetic"
        for row in form["checks"]:
            row.update(decision="pass", frame=1, evidence="合成色卡无产品承诺")
        signed = self.work / "signed.json"
        signed.write_text(json.dumps(form), "utf8")
        approved = self.run_check("--review", signed)
        self.assertEqual(approved.returncode, 0, approved.stderr)
        self.assertTrue(json.loads(approved.stdout)["verified_media"])
        form["checks"][0]["frame"] = 20
        signed.write_text(json.dumps(form), "utf8")
        self.assertNotEqual(self.run_check("--review", signed).returncode, 0)

    def test_mute_plate_not_final(self):
        output = self.run_check("--video", self.video)
        self.assertEqual(output.returncode, 1, output.stderr)
        self.assertIn("成片缺音轨", json.loads(output.stdout)["errors"])

    def test_screen_interval_is_counted(self):
        proc = subprocess.run(
            [
                sys.executable,
                "-X",
                "utf8",
                str(ROOT / "footage-ingest/scripts/screen_qc.py"),
                "--media",
                self.video,
                "--roi",
                "0.1,0.1,0.5,0.5",
                "--start",
                "0.2",
                "--end",
                "1.7",
            ],
            capture_output=True,
            encoding="utf8",
            check=True,
        )
        span = json.loads(proc.stdout)["range"]
        self.assertEqual(span["frames_decoded"], 15)
        self.assertEqual(span["frames_expected"], 15)

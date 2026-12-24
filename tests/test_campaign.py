"""以合成素材跑真实 CLI。无需公司数据库、账号、模型或音频。"""

import copy
import csv
import json
import os
import sqlite3
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import mkdtemp

ROOT = Path(__file__).resolve().parents[1]
EDITOR = ROOT / "product-video-edit/scripts"
sys.path.insert(0, str(EDITOR))
sys.path.insert(0, str(ROOT / "footage-search/scripts"))
from campaign import decision, summarize
from catalogue import SCHEMA, digest, load
from storyboard_io import expand, prepare, save


def example():
    return dict(
        schema="campaign/v1",
        id="demo",
        brief="实拍，两个不同开场，共用主体",
        target_count=2,
        project=dict(
            market="CN",
            category="通用产品",
            language="zh",
            orientation="竖屏",
            fps=20,
            width=180,
            height=320,
        ),
        hooks=[
            dict(
                id="carry",
                angle="出行场景",
                kind="场景代入",
                idea="赶车时屏幕也跟着走",
                first_frame="用户拿着产品走过门口",
                shots=[
                    dict(
                        id="intro",
                        text="赶车，还带着它？",
                        query="用户携带",
                        clip_id="walk",
                        duration_ms=3000,
                    )
                ],
            ),
            dict(
                id="pain",
                angle="多窗口工作",
                kind="痛点提问",
                idea="对照资料时反复切换的困扰",
                first_frame="桌边的人俯身揉眉",
                shots=[
                    dict(
                        id="intro",
                        text="又要重复操作？",
                        query="操作困扰",
                        clip_id="desk",
                        duration_ms=3000,
                    )
                ],
            ),
        ],
        bodies=[
            dict(
                id="common",
                shots=[
                    dict(
                        id="end",
                        query="产品细节",
                        text="看看这个细节。",
                        overlay="慢一点",
                        link="montage",
                        duration_ms=1500,
                    )
                ],
            )
        ],
    )


class Contract(unittest.TestCase):
    def test_delivery_binds_the_current_cut_and_scene(self):
        base = Path(mkdtemp(prefix="report-"))
        timeline = base / "timeline.csv"
        timeline.write_text("v1", "utf8")
        save(base / "scene.json", {"version": 1})
        context = dict(
            video_sha256="synthetic", timeline_sha256=digest(timeline), evidence_sha256="one"
        )
        save(base / "precheck.json", dict(p0=dict(context=context)))
        record = dict(final=dict(path=str(base / "final.mp4"), sha256="synthetic"))
        decision(record, base, base, base)
        self.assertEqual(record["status"], "待审")
        save(
            base / "edit.json",
            dict(
                verified_media=True, p0=dict(status="通过", context=context, review_sha256="check")
            ),
        )
        save(
            base / "verdict.json",
            dict(
                status="通过",
                score=90,
                videoSHA256="synthetic",
                sceneSHA256=digest(base / "scene.json"),
                veto={str(i): False for i in range(6)},
                scores={
                    str(i): dict(points=n, evidence="合成案例")
                    for i, n in enumerate([18, 14, 14, 13, 13, 9, 9])
                },
            ),
        )
        save(
            base / "blind.json",
            dict(
                status="通过",
                source_sha256="synthetic",
                independence=True,
                issues=[],
                response_sha256="a",
                producer_review_sha256="b",
                package_binding_sha256="c",
                completeness=dict(answers=True, viewing=True, producer_review=True),
            ),
        )
        decision(record, base, base, base)
        self.assertEqual(record["status"], "通过")
        timeline.write_text("v2", "utf8")
        decision(record, base, base, base)
        self.assertEqual(record["status"], "返工")
        timeline.write_text("v1", "utf8")
        save(base / "scene.json", {"version": 2})
        decision(record, base, base, base)
        self.assertEqual(record["status"], "返工")

    def test_local_ids_and_project_constraints(self):
        spec = example()
        self.assertEqual(len(expand(spec)), 2)
        for invalid in ("../escape", "CON", "x.y", "", None):
            spec["hooks"][0]["id"] = invalid
            with self.assertRaises(ValueError):
                expand(spec)
        spec = example()
        spec["variants"] = [dict(id="a", hook_id="gone", body_id="common")]
        with self.assertRaises(ValueError):
            expand(spec)
        spec = example()
        spec["hooks"][0]["shots"][0]["market"] = "NA"
        with self.assertRaises(ValueError):
            prepare(spec["hooks"][0], spec["bodies"][0])
        spec["hooks"][0]["id"] = "PAIN"
        with self.assertRaises(ValueError):
            expand(spec)

    def test_report_keeps_delivery_separate(self):
        records = {"a": dict(status="待审", final={}), "b": dict(status="失败", reasons=["缺帧"])}
        counts = summarize(example(), records, dict(selected=["a", "b"]), "finish")["counts"]
        self.assertEqual((counts["rendered"], counts["approved"], counts["shortfall"]), (1, 0, 1))
        records["a"]["status"] = "通过"
        self.assertEqual(
            summarize(example(), records, dict(selected=["a", "b"]), "finish")["counts"][
                "approved"
            ],
            1,
        )


class Batch(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base = Path(mkdtemp(prefix="variants-"))
        cls.db = cls.base / "demo.db"
        con = sqlite3.connect(cls.db)
        con.executescript(SCHEMA)
        con.execute(
            "insert into meta values('rulebook',?)",
            ((ROOT / "footage-ingest/assets/product_facts.json").read_text("utf8"),),
        )
        for key, color, tag, act in (
            ("walk", "red", "用户携带产品", "携带"),
            ("desk", "blue", "操作产品", "操作"),
            ("drop", "yellow", "产品细节", "展示"),
        ):
            path = cls.base / (key + ".mp4")
            subprocess.run(
                [
                    "ffmpeg",
                    "-nostdin",
                    "-v",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    f"color={color}:s=180x320:r=20:d=4",
                    "-c:v",
                    "libx264",
                    str(path),
                ],
                check=True,
            )
            r = dict(
                clip_id=key,
                source_id=key,
                version_id="v-" + key,
                category="通用产品",
                orientation="竖屏",
                tag=tag,
                visual=tag,
                action=act,
                person="NONE",
                screen_people=False,
                language="NONE",
                verified_model=None,
                purpose="通用画面",
                duration_ms=4000,
                relative_path=path.name,
                key_ms=900,
                visual_group=key,
                exposure="设备或界面",
                source_sha256=digest(path),
                source_in_ms=500,
                sha256=digest(path),
                state="ready",
                kind="空镜",
                market_scope=["CN"],
                direction="",
                claim_markets={},
                claims_supported=[],
                review=dict(
                    core_ms=[600, 1400],
                    safe_ms=[0, 4000],
                    nodes_ms=dict(show=900),
                    scene=tag,
                    level="闭环",
                    avoid=[],
                    screen_qc=dict(decision="approved"),
                ),
            )
            con.execute(
                "insert into shots(clip_id,state,category,orientation,data) values(?,'ready','通用产品','竖屏',?)",
                (key, json.dumps(r)),
            )
            con.execute("insert into markets values('CN',?)", (key,))
        con.commit()
        con.close()

    def command(self, spec, work, command, *extra, status=0):
        save(work / "campaign.json", spec)
        cmd = [
            sys.executable,
            "-B",
            str(EDITOR / "campaign.py"),
            command,
            str(work / "campaign.json"),
            "--work",
            str(work),
            "--db",
            str(self.db),
            "--media",
            str(self.base),
            *extra,
        ]
        proc = subprocess.run(
            cmd, capture_output=True, encoding="utf8", env=dict(os.environ, PYTHONUTF8="1")
        )
        self.assertEqual(proc.returncode, status, proc.stderr + proc.stdout)
        return load(Path(json.loads(proc.stdout)["report"]))

    def test_snapshot_reuse_interruption_and_rework(self):
        spec = example()
        work = self.base / "多版本"
        plan = self.command(spec, work, "plan")
        self.assertEqual(plan["counts"]["selected"], 2, plan["variants"])
        pack = Path(plan["variants"]["carry"]["pack"])
        board = load(pack / "storyboard.json")
        self.assertEqual(board["schema"], "storyboard/v1")
        self.assertEqual(board["shots"][0]["selected"]["sha256"], digest(self.base / "walk.mp4"))
        self.assertEqual(load(pack / "director.json")["beats"][1]["start"], 60)
        self.assertIn(
            board["shots"][0]["selected"]["visual"],
            load(pack / "director.json")["beats"][0]["proof"],
        )
        with (pack / "timeline.csv").open(encoding="utf-8-sig") as f:
            self.assertEqual([x["出帧不含"] for x in csv.DictReader(f)], ["60", "90"])
        self.assertIn("00:00:04,500", (pack / "captions.srt").read_text("utf8"))
        partial = self.command(spec, work, "run", "--only", "carry", status=2)
        self.assertEqual(partial["counts"]["preview"], 1)
        first = self.command(spec, work, "run")
        self.assertEqual(first["counts"]["preview"], 2)
        self.assertEqual(first["counts"]["approved"], 0)
        self.assertEqual(first["variants"]["pain"]["cuts"]["cache_hits"], 1)
        old = first["variants"]["carry"]["preview"]
        spec["hooks"][0]["shots"][0]["overlay"] = "这一程"
        new = self.command(spec, work, "run", "--only", "carry")
        self.assertEqual(new["variants"]["pain"]["reused"], ["plate", "preview"])
        self.assertEqual(new["variants"]["carry"]["reused"], ["plate"])
        self.assertNotEqual(old["sha256"], new["variants"]["carry"]["preview"]["sha256"])
        self.assertEqual(digest(Path(old["path"])), old["sha256"])
        Path(new["variants"]["carry"]["preview"]["path"]).write_bytes(b"broken")
        audit = self.command(spec, work, "report", status=2)
        self.assertEqual(audit["counts"]["preview"], 1)
        self.assertEqual(self.command(spec, work, "run")["counts"]["preview"], 2)
        lack = self.command(spec, work, "run", "--stage", "finish", status=2)
        self.assertEqual(lack["counts"]["preview"], 2)
        self.assertEqual(lack["counts"]["rendered"], 0)
        self.assertEqual(lack["variants"]["pain"]["status"], "缺配音")

    def test_media_failure_is_limited_to_one_variant(self):
        spec = example()
        work = self.base / "one-failure"
        work.mkdir()
        for name in ("walk", "desk", "drop"):
            path = work / (name + ".mp4")
            path.write_bytes((self.base / path.name).read_bytes() if name != "walk" else b"changed")
        result = self.command(spec, work, "run", "--media", str(work), status=1)
        self.assertEqual(result["counts"]["preview"], 1)
        self.assertEqual(result["variants"]["carry"]["status"], "失败")
        self.assertEqual(result["variants"]["pain"]["status"], "静音预览")

    def test_gap_and_duplicate_dont_inflate_count(self):
        spec = example()
        duplicate = copy.deepcopy(spec["hooks"][0])
        duplicate["id"] = "copy"
        spec["hooks"].append(duplicate)
        spec["hooks"][1]["shots"][0]["overlay"] = "一根线，所有设备都能完成"
        plan = self.command(spec, self.base / "negative", "plan", status=2)
        self.assertEqual(plan["counts"]["selected"], 1)
        self.assertTrue(plan["variants"]["pain"]["reasons"])
        self.assertEqual(plan["counts"]["shortfall"], 1)
        self.assertTrue(plan["selection"]["comparisons"][0]["duplicate"])


if __name__ == "__main__":
    unittest.main()

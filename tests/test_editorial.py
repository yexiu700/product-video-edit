"""合成分镜和审查表，完全离线。"""

import json
import sys
import unittest
from argparse import Namespace
from pathlib import Path
from tempfile import mkdtemp
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
for skill in ("footage-ingest", "footage-search", "product-video-edit"):
    sys.path.insert(0, str(ROOT / skill / "scripts"))

import edit_audit
from continuity import examine
from p0_rules import check_physical, check_screen, physical_jump, qualify_claims

FACTS = json.loads((ROOT / "footage-ingest/assets/product_facts.json").read_text("utf8"))


def segment(pose="", claims=(), **extra):
    state = {"pose": pose} if pose else {}
    shot = dict(
        physical=dict(entry=state, exit=state),
        action="展示",
        claims=list(claims),
        category="通用产品",
        clip_id="test",
        screen_quality="approved",
    )
    return dict(selected=shot, market="CN", **extra)


class Editorial(unittest.TestCase):
    def test_wildcard_claims_support_user_defined_categories(self):
        row = dict(sha256="a", category="自建品类", eligible_markets=["CN"])
        event = dict(
            claims=["result"],
            level="闭环",
            action="操作",
            observations=["操作动作", "结果状态"],
        )
        self.assertEqual(qualify_claims(event, None, row, FACTS)[0], ["result"])

    def test_link_intent(self):
        a, b = segment("横放"), segment("竖放", link="continuous")
        self.assertTrue(physical_jump(a["selected"], b["selected"]))
        self.assertTrue(examine([a, b], FACTS)["blocked"])
        b["link"] = "montage"
        montage = examine([a, b], FACTS)
        self.assertFalse(montage["blocked"])
        self.assertIn("rotation", [x["code"] for x in montage["issues"]])
        self.assertEqual(examine([a, segment()], FACTS)["issues"][0]["code"], "unknown")
        with self.assertRaises(ValueError):
            check_physical({"physical": {"entry": {"pose": "未知"}, "exit": {}}})

    def test_promise_is_not_proof(self):
        a = segment(claims=["connection"])
        b = segment(
            claims=["screen_result", "result"],
            link="montage",
            overlay="一根线，所有设备都能完成",
            sound="连接成功提示音",
        )
        result = examine([a, b], FACTS)
        self.assertTrue(result["blocked"])
        self.assertTrue(
            {"connection", "sound", "power", "compatibility", "proof"}
            <= {i["code"] for i in result["issues"]}
        )
        self.assertTrue(examine([segment(overlay="所有设备都能完成")], FACTS)["blocked"])
        self.assertFalse(examine([segment(claims=["result"], text="操作结果")], FACTS)["blocked"])

    def test_transfer_and_hidden_change(self):
        a, b = segment(), segment()
        a["selected"].update(action="发送", verified_model="M1")
        b["selected"].update(visual="产品显示结果", verified_model="M2")
        codes = {x["code"] for x in examine([a, b], FACTS)["issues"]}
        self.assertTrue({"mixed_models", "transfer", "jump"} <= codes)

    def test_screen_version_range_and_scope(self):
        report = dict(
            schema="screen-qc/v1",
            status="needs_manual_review",
            sha256="a",
            roi=dict(valid=True, normalized=[0.1, 0.1, 0.8, 0.8]),
            range=dict(
                decoded_all_frames=True, frames_decoded=55, frames_expected=55, start_s=0, end_s=2
            ),
        )
        row = dict(sha256="a", category="通用产品", eligible_markets=["CN"])
        qc = dict(report=report, note="实看完成", decision="approved")
        ev = dict(
            screen_qc=qc,
            safe_ms=[50, 2000],
            claims=["screen_result"],
            level="状态",
            action="展示",
            observations=FACTS["claims"]["screen_result"]["observations"],
        )
        check_screen(ev, row)
        self.assertIn("screen_result", qualify_claims(ev, None, row, FACTS)[0])
        with self.assertRaises(ValueError):
            check_screen(ev, dict(row, sha256="b"))
        with self.assertRaises(ValueError):
            check_screen(dict(ev, safe_ms=[0, 2001]), row)
        for decision in ("context", "hold"):
            qc["decision"] = decision
            self.assertNotIn("screen_result", qualify_claims(ev, None, row, FACTS)[0])

    def test_no_pass_without_review_and_no_reuse(self):
        root = Path(mkdtemp(prefix="p0-check-"))
        args = Namespace(
            csv=root / "cuts.csv",
            review_template=root / "form.json",
            market="CN",
            review=None,
            fps="30",
            video=None,
        )
        args.csv.write_text("synthetic", encoding="utf8")
        lib = Namespace(meta={"rulebook": FACTS})
        with patch.object(
            edit_audit, "describe", return_value=[segment(start_frame=0, end_frame=30)]
        ):
            self.assertEqual(edit_audit.audit(lib, args)["status"], "待审")
            args.review, args.review_template = args.review_template, None
            form = json.loads(args.review.read_text("utf8"))
            with self.assertRaises(ValueError):
                edit_audit.audit(lib, args)
            form["reviewer"] = "fixture"
            for item in form["checks"]:
                item.update(decision="pass", frame=0, evidence="F0 合成测试")
            args.review.write_text(json.dumps(form), "utf8")
            self.assertEqual(edit_audit.audit(lib, args)["status"], "通过")
            args.csv.write_text("different", encoding="utf8")
            with self.assertRaises(ValueError):
                edit_audit.audit(lib, args)


if __name__ == "__main__":
    unittest.main()

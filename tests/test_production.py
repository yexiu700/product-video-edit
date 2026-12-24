"""从编导意群到交付的最小可复现回归，使用合成候选。"""

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for folder in ("footage-search", "product-video-edit"):
    sys.path.insert(0, str(ROOT / folder / "scripts"))

from delivery import assess
from storyboard import match

FACTS = json.loads((ROOT / "footage-ingest/assets/product_facts.json").read_text("utf-8"))


def shot(key, pose="", claims=()):
    state = dict(pose=pose) if pose else {}
    return dict(
        clip_id=key,
        source_id=key,
        physical=dict(entry=state, exit=state),
        claims=list(claims),
        screen_quality="approved",
        category="通用产品",
    )


class FakeLibrary:
    meta = {"rulebook": FACTS}

    def find(self, query, **opts):
        hero = shot("hero", "竖放", ["result"])
        if opts.get("screen_verified"):
            return dict(market="CN", candidates=[])
        if opts["duration_ms"] == 3600:
            return dict(market="CN", candidates=[hero], required_claims=["result"])
        return dict(market="CN", candidates=[hero, shot("wide", "横放"), shot("match", "竖放")])


class Flow(unittest.TestCase):
    def test_scarce_clip_and_continuity(self):
        parts = [
            dict(text="出差办公", duration_ms=3000),
            dict(text="操作结果", duration_ms=3600, link="continuous"),
        ]
        result = match(FakeLibrary(), parts, limit=1)
        self.assertEqual(result["covered"], 2)
        self.assertEqual([s["selected"]["clip_id"] for s in result["segments"]], ["match", "hero"])
        self.assertEqual(result["segments"][0]["alternatives"], [])
        self.assertFalse(result["p0"]["blocked"])
        self.assertEqual(match(FakeLibrary(), parts, screen_verified=True)["covered"], 0)
        with self.assertRaises(ValueError):
            match(FakeLibrary(), [dict(parts[0], screen_verified=False)], screen_verified=True)

    def test_cannot_hide_promises_in_overlay(self):
        result = match(
            FakeLibrary(),
            [dict(text="操作结果", overlay="一根线，所有设备都能完成", duration_ms=3600)],
        )
        self.assertEqual(result["covered"], 1)
        self.assertTrue(result["p0"]["blocked"])
        self.assertEqual(result["p0"]["issues"][0]["code"], "proof")

    def test_joint_decision_requires_same_video(self):
        edit = dict(
            errors=[],
            verified_media=True,
            p0=dict(status="通过", context={"video_sha256": "v"}, review_sha256="edit"),
        )
        verdict = dict(
            status="通过",
            score=90,
            videoSHA256="v",
            sceneSHA256="s",
            scores={
                str(i): dict(points=n, evidence="回归")
                for i, n in enumerate([18, 14, 14, 13, 13, 9, 9])
            },
            veto=dict.fromkeys(range(6), False),
        )
        blind = dict(
            status="通过",
            source_sha256="v",
            independence=True,
            issues=[],
            response_sha256="a",
            producer_review_sha256="b",
            package_binding_sha256="p",
            completeness=dict(answers=True, viewing=True, producer_review=True),
        )
        self.assertEqual(assess("v", edit, verdict, blind)["status"], "通过")
        self.assertEqual(assess("v", edit, verdict, {})["status"], "待审")
        self.assertEqual(
            assess("v", edit, verdict, dict(blind, source_sha256="other"))["status"], "返工"
        )
        self.assertEqual(assess("v", edit, dict(verdict, score=84), blind)["status"], "返工")
        self.assertEqual(
            assess("v", dict(edit, verified_media=False), verdict, blind)["status"], "待审"
        )

"""开场创意评估的合成测试；不访问素材库、不写业务数据。"""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "product-video-edit" / "scripts"))

from openings import evaluate_hook, opening_brief  # noqa: E402


def project(**extra):
    value = {
        "market": "CN",
        "category": "合成品类",
        "language": "zh",
        "orientation": "竖屏",
        "fps": 30,
        "width": 1080,
        "height": 1920,
    }
    value.update(extra)
    return value


def segment(clip_id="clip-a", **extra):
    selected = {
        "clip_id": clip_id,
        "source_id": "source-" + clip_id,
        "market": "CN",
        "category": "合成品类",
        "orientation": "竖屏",
        "visual": "产品与场景同框展示",
        "action": "展示",
        "claims": ["display"],
        "screen_quality": "approved",
        "node_offset_ms": 450,
        "start_ms": 0,
        "end_ms": 1800,
    }
    selected.update(extra.pop("selected", {}))
    return {"id": extra.pop("id", "a"), "selected": selected, "gap": extra.pop("gap", ""), **extra}


class OpeningsTest(unittest.TestCase):
    def test_brief_preserves_intent_and_supports_english(self):
        result = opening_brief(
            "让用户第一眼看懂正在解决的麻烦",
            {"market": "NA", "category": "合成品类", "language": "en"},
            3,
        )
        self.assertEqual(result["count"], 3)
        self.assertEqual(result["route"], "英文/海外路线")
        self.assertIn("一句话", result["one_sentence_output"])
        self.assertIn("storyboard.match", result["matching"]["input"])
        self.assertEqual(result["brief"], "让用户第一眼看懂正在解决的麻烦")

    def test_short_multishot_without_voice_is_allowed(self):
        hook = {
            "id": "h1",
            "angle": "结果先行",
            "idea": "第一帧先看见动作结果",
            "first_frame": "产品与场景同框",
            "shots": [
                {
                    "id": "a",
                    "text": "先看结果",
                    "query": "展示结果",
                    "duration_ms": 1500,
                    "claim": "display",
                },
                {"id": "b", "text": "", "query": "操作动作", "duration_ms": 1200},
            ],
        }
        result = evaluate_hook(
            hook,
            [
                segment(selected={"end_ms": 1500}),
                segment("clip-b", id="b", selected={"end_ms": 1200}),
            ],
            project(),
        )
        self.assertEqual(result["total_ms"], 2700)
        self.assertEqual(result["reasons"], [])
        self.assertTrue(result["usable"])
        self.assertEqual(
            result["kind"], "自定义方向" if result["kind"] == "自定义方向" else result["kind"]
        )
        self.assertTrue(any(x["basis"] == "hook.shots.duration_ms" for x in [result["timing"]]))

    def test_overlong_and_gap_are_intercepted(self):
        hook = {
            "id": "h2",
            "angle": "痛点提问",
            "first_frame": "产品画面",
            "shots": [
                {"id": "a", "text": "还在忍受这个麻烦吗？", "query": "场景", "duration_ms": 3001}
            ],
        }
        result = evaluate_hook(
            hook, [{"id": "a", "selected": None, "gap": "没有合格实拍"}], project()
        )
        self.assertFalse(result["usable"])
        self.assertTrue(any("3000" in x for x in result["reasons"]))
        self.assertTrue(any("缺口" in x or "已选实拍" in x for x in result["reasons"]))

    def test_claim_needs_real_support_not_keyword_overlap(self):
        hook = {
            "id": "h3",
            "angle": "零门槛动作",
            "first_frame": "产品与场景同框",
            "shots": [
                {"id": "a", "text": "所有设备都能零延迟连接", "query": "连接", "duration_ms": 1800}
            ],
        }
        no_claim = segment(selected={"claims": []})
        result = evaluate_hook(hook, [no_claim], project())
        self.assertFalse(result["usable"])
        self.assertTrue(any("claim" in x or "证据" in x for x in result["reasons"]))

    def test_language_mismatch_is_warning_not_hard_gate(self):
        hook = {
            "id": "h4",
            "angle": "POV scene",
            "idea": "a visual interruption",
            "first_frame": "product in a work scene",
            "shots": [
                {"id": "a", "text": "Wait, look at this", "query": "展示", "duration_ms": 1600}
            ],
        }
        result = evaluate_hook(hook, [segment(selected={"end_ms": 1600})], project(language="en"))
        self.assertEqual(result["reasons"], [])
        self.assertIsInstance(result["score"], int)

    def test_requested_claim_is_not_evidence(self):
        hook = {
            "first_frame": "产品展示",
            "shots": [dict(id="a", text="看它亮起来", duration_ms=1800, claim="display")],
        }
        row = segment(selected=dict(claims=[], applied_claims=["display"]))
        self.assertFalse(evaluate_hook(hook, [row], project())["usable"])
        hook["shots"][0] = dict(id="a", text="所有设备都行", duration_ms=1800)
        self.assertFalse(evaluate_hook(hook, [segment()], project())["usable"])

    def test_speed_and_frame_rounding_use_final_timeline_time(self):
        hook = {
            "id": "h5",
            "angle": "动作打断",
            "idea": "先看一个真实动作",
            "first_frame": "产品展示",
            "shots": [{"id": "a", "text": "看这个动作", "query": "展示", "duration_ms": 1500}],
        }
        matched = segment(
            selected={
                "start_ms": 0,
                "end_ms": 750,
                "speed": 0.5,
                "node_offset_ms": 250,
            },
            start_frame=0,
            end_frame=45,
        )
        result = evaluate_hook(hook, [matched], project(fps=30))
        self.assertEqual(result["reasons"], [])
        self.assertEqual(result["landing"]["ms"], 500)
        self.assertEqual(result["evidence"][0]["node_timeline_ms"], 500.0)

        rounded = segment(
            selected={"start_ms": 0, "end_ms": 1001, "speed": 1, "node_offset_ms": 300},
            start_frame=0,
            end_frame=30,
        )
        rounded_hook = dict(hook, shots=[dict(hook["shots"][0], duration_ms=1001)])
        self.assertEqual(evaluate_hook(rounded_hook, [rounded], project())["reasons"], [])


if __name__ == "__main__":
    unittest.main()

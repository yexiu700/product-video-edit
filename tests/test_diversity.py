"""候选批次差异门槛；只使用合成 storyboard，不接触素材库。"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "product-video-edit" / "scripts"))

from diversity import select_variants  # noqa: E402


def shot(
    text: str,
    source: str,
    group: str,
    start: int,
    end: int,
    *,
    query: str | None = None,
    role: str = "hook",
) -> dict:
    return {
        "id": f"s-{start}",
        "role": role,
        "text": text,
        "query": query or text,
        "duration_ms": (end - start) * 1000 // 30,
        "start_frame": start,
        "end_frame": end,
        "selected": {
            "clip_id": f"clip-{group}-{start}",
            "source_id": source,
            "version_id": f"version-{group}",
            "visual_group": group,
            "action": "打开",
            "scene": "桌面",
            "tag": "产品",
            "start_ms": 0,
            "end_ms": 1000,
        },
    }


def board(
    variant_id: str,
    angle: str,
    idea: str,
    shots: list[dict],
    *,
    body: str = "body-1",
    score: int = 80,
    first_frame: str = "产品出现",
) -> dict:
    return {
        "id": variant_id,
        "schema": "storyboard/v1",
        "project": {"fps": 30},
        "body_id": body,
        "hook": {
            "id": f"hook-{variant_id}",
            "kind": "direct",
            "angle": angle,
            "idea": idea,
            "first_frame": first_frame,
            "score": score,
        },
        "shots": shots,
    }


class DiversityTest(unittest.TestCase):
    def test_score_order_and_id_order_can_differ(self):
        first = board("z", "通勤", "上班前", [shot("出门", "s1", "g1", 0, 90)], score=94)
        again = board("a", "其他角度", "周末", [shot("随行", "s1", "g2", 0, 90)], score=92)
        last = board("b", "静物", "光影", [shot("看看", "s2", "g3", 0, 90)], score=88)
        result = select_variants([first, again, last], target=3)
        self.assertEqual(result["selected"], ["z", "b"])
        again["hook"]["score"] = 94
        self.assertEqual(select_variants([first, again], 2)["selected"], ["z"])
        last["hook"]["angle"] = "通勤"
        self.assertEqual(select_variants([first, last], 2)["selected"], ["z"])

    def test_same_source_in_first_three_seconds_is_rejected_even_if_tail_differs(self):
        common = shot("开机就能用", "source-A", "group-A", 0, 90)
        left = board(
            "v1",
            "直接展示",
            "马上开始",
            [common, shot("继续使用", "source-tail-1", "tail-1", 90, 150, role="body")],
            score=95,
        )
        right = board(
            "v2",
            "快速上手",
            "省去等待",
            [
                shot("换一套文案", "source-A", "group-B", 0, 90),
                shot("另一种收尾", "source-tail-2", "tail-2", 90, 150, role="body"),
            ],
            score=90,
        )
        result = select_variants([left, right], target=2)
        self.assertEqual(result["selected"], ["v1"])
        self.assertTrue(any("实拍源" in reason for reason in result["rejected"]["v2"]))
        pair = result["comparisons"][0]
        self.assertEqual(pair["similarities"]["first3_asset_overlap"], 1.0)

    def test_same_opening_copy_and_creative_is_rejected_when_picture_changes(self):
        left = board(
            "v1",
            "痛点直击",
            "一步完成",
            [shot("打开马上开始", "source-A", "group-A", 0, 90)],
            score=90,
        )
        right = board(
            "v2",
            "痛点直击",
            "一步完成",
            [shot("打开马上开始", "source-B", "group-B", 0, 90)],
            score=89,
        )
        result = select_variants([left, right], target=2)
        self.assertEqual(result["selected"], ["v1"])
        self.assertTrue(any("开场文案" in reason for reason in result["rejected"]["v2"]))
        self.assertEqual(result["comparisons"][0]["similarities"]["first3_script"], 1.0)

    def test_same_body_is_legal_when_opening_and_direction_change(self):
        left = board(
            "v1",
            "痛点直击",
            "一步完成",
            [shot("打开马上开始", "source-A", "group-A", 0, 90)],
            score=90,
        )
        right = board(
            "v2",
            "场景证明",
            "先展示结果",
            [shot("先看完成效果", "source-B", "group-B", 0, 90)],
            score=88,
        )
        result = select_variants([left, right], target=2)
        self.assertEqual(result["selected"], ["v1", "v2"])
        self.assertTrue(result["comparisons"][0]["same_body"])

    def test_only_one_frame_change_does_not_evade_duration_weighted_gate(self):
        left = board(
            "v1",
            "直接展示",
            "马上开始",
            [shot("开机", "source-A", "group-A", 0, 90)],
        )
        right = board(
            "v2",
            "换个角度",
            "更快开始",
            [
                shot("开机", "source-A", "group-B", 0, 89),
                shot("不同一帧", "source-B", "group-C", 89, 90),
            ],
        )
        result = select_variants([left, right], target=2)
        self.assertEqual(result["selected"], ["v1"])
        self.assertGreater(result["comparisons"][0]["similarities"]["first3_asset_overlap"], 0.9)

    def test_ab_mode_keeps_single_variable_experiment(self):
        left = board(
            "v1",
            "直接展示",
            "马上开始",
            [shot("先看结果", "source-A", "group-A", 0, 90)],
            score=90,
        )
        right = board(
            "v2",
            "直接展示",
            "马上开始",
            [shot("先做动作", "source-A", "group-A", 0, 90)],
            score=89,
        )
        default = select_variants([left, right], target=2)
        ab = select_variants([left, right], target=2, policy={"mode": "ab"})
        self.assertEqual(default["selected"], ["v1"])
        self.assertEqual(ab["selected"], ["v1", "v2"])

    def test_same_ids_or_query_changes_do_not_create_a_new_variant(self):
        left = board(
            "v1",
            "直接展示",
            "马上开始",
            [shot("开机", "source-A", "group-A", 0, 90, query="原查询")],
        )
        changed_ids = board(
            "v2",
            "换个词",
            "另一个说法",
            [shot("开机", "source-A", "group-B", 0, 90, query="完全不同的查询")],
        )
        result = select_variants([left, changed_ids], target=2)
        self.assertEqual(result["selected"], ["v1"])
        self.assertTrue(any("实拍源" in reason for reason in result["rejected"]["v2"]))


if __name__ == "__main__":
    unittest.main()

"""全片选镜分配的标准库单测；不写入素材库或业务数据。"""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "footage-search" / "scripts"))

from allocation import allocate  # noqa: E402
from selection import Library  # noqa: E402
from storyboard import match  # noqa: E402


def candidate(clip_id: str, rank: int | None = None, **extra) -> dict:
    row = {
        "clip_id": clip_id,
        "source_id": extra.pop("source_id", clip_id),
        "visual_group": extra.pop("visual_group", "vg-" + clip_id),
        "uses": extra.pop("uses", 0),
    }
    if rank is not None:
        row["rank"] = rank
    row.update(extra)
    return row


class AllocationTest(unittest.TestCase):
    def test_long_backtracking_maximizes_coverage(self) -> None:
        # 任意逐段贪心都会先占掉 A/B，完整匹配需要沿残量图回溯多层。
        reports = [
            {"candidates": [candidate("A"), candidate("B")]},
            {"candidates": [candidate("B"), candidate("C")]},
            {"candidates": [candidate("C"), candidate("D")]},
            {"candidates": [candidate("D")]},
            {"candidates": [candidate("A"), candidate("E")]},
        ]
        result = allocate(reports)
        self.assertEqual(result["covered"], 5)
        self.assertEqual(len(set(result["assignment"].values())), 5)
        self.assertEqual(set(result["assignment"]), set(range(5)))

    def test_script_order_is_kept_and_clip_id_is_unique(self) -> None:
        reports = [
            {"id": "last", "candidates": [candidate("same"), candidate("late")]},
            {"id": "first", "candidates": [candidate("same")]},
        ]
        result = allocate(reports)
        self.assertEqual(set(result["assignment"]), {0, 1})
        self.assertNotEqual(result["assignment"][0], result["assignment"][1])
        self.assertEqual(result["covered"], 2)

    def test_shuffled_candidates_honor_original_rank(self) -> None:
        # 数组顺序被传输层打乱时，显式 rank 仍代表 Library.find 的原始排序。
        reports = [
            {"candidates": [candidate("preferred", 0), candidate("shared", 1)]},
            {"candidates": [candidate("shared", 0)]},
        ]
        result = allocate(reports)
        self.assertEqual(result["assignment"], {0: "preferred", 1: "shared"})

    def test_malformed_and_duplicate_entries_are_ignored_or_deduped(self) -> None:
        reports = [
            {
                "candidates": [
                    None,
                    {"tag": "missing clip id"},
                    candidate("A", 2),
                    candidate("A", 0, source_id=None, visual_group=None),
                ]
            },
            {"candidates": (candidate("B"),)},
        ]
        result = allocate(reports)
        self.assertEqual(result["covered"], 2)
        self.assertEqual(result["pool_sizes"], [1, 1])
        self.assertEqual(result["assignment"][0], "A")

    def test_combination_occupancy_explains_gap(self) -> None:
        result = allocate(
            [
                {"candidates": [candidate("only")]},
                {"candidates": [candidate("only")]},
            ]
        )
        self.assertEqual(result["covered"], 1)
        blocked = result["blocked"]
        self.assertEqual(len(blocked), 1)
        item = next(iter(blocked.values()))
        self.assertIn("组合占用", item["reason"])
        self.assertEqual(item["occupied"][0]["clip_id"], "only")

    def test_same_source_is_soft_preference_not_hard_filter(self) -> None:
        result = allocate(
            [
                {
                    "candidates": [
                        candidate("a", 0, source_id="s", visual_group="g"),
                        candidate("b", 0, source_id="s2", visual_group="g2"),
                    ]
                },
                {
                    "candidates": [
                        candidate("c", 0, source_id="s", visual_group="g"),
                        candidate("d", 0, source_id="s3", visual_group="g3"),
                    ]
                },
            ]
        )
        self.assertEqual(result["covered"], 2)
        chosen = result["assignment"]
        chosen_rows = {
            clip: row
            for clip, row in {
                "a": {"source_id": "s", "visual_group": "g"},
                "b": {"source_id": "s2", "visual_group": "g2"},
                "c": {"source_id": "s", "visual_group": "g"},
                "d": {"source_id": "s3", "visual_group": "g3"},
            }.items()
            if clip in chosen.values()
        }
        self.assertEqual(len({row["source_id"] for row in chosen_rows.values()}), 2)
        self.assertEqual(len({row["visual_group"] for row in chosen_rows.values()}), 2)

    @unittest.skipUnless(
        os.environ.get("FOOTAGE_TRAVEL_TEST_DB"),
        "未指定可选的高铁办公测试快照 FOOTAGE_TRAVEL_TEST_DB",
    )
    def test_real_cn_portrait_portable_screen_is_two_of_two(self) -> None:
        # 该库只读打开，不写 usage 或任何业务数据；这是全局分配回溯的
        # 生产样本：两段共享一个候选，但出差段还有一条 3000ms 备选。
        db = Path(os.environ["FOOTAGE_TRAVEL_TEST_DB"])
        parts = [
            {"id": "travel", "text": "经常出差", "query": "出差办公", "duration_ms": 3000},
            {
                "id": "dual",
                "text": "双屏办公",
                "query": "双屏办公",
                "claim": "display",
                "duration_ms": 3600,
            },
        ]
        with Library(db) as lib:
            result = match(lib, parts, market="CN", category="便携屏", orientation="竖屏", limit=3)
        self.assertEqual((result["covered"], result["total"]), (2, 2))
        chosen = [segment["selected"]["clip_id"] for segment in result["segments"]]
        self.assertEqual(len(set(chosen)), 2)


if __name__ == "__main__":
    unittest.main()

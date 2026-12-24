"""独立盲审包的合成媒体封装和异常回归。

测试产物保留在系统临时目录，便于人工检查。
测试不会删除已有文件。
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
import uuid
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / "product-video-edit" / "scripts" / "blind_review.py"
LAB_ROOT = Path(tempfile.gettempdir()) / "blind-lab"
HAS_FFMPEG = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))


@unittest.skipUnless(HAS_FFMPEG, "需要 ffmpeg 和 ffprobe")
class BlindReviewCliTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        LAB_ROOT.mkdir(parents=True, exist_ok=True)
        cls.lab = LAB_ROOT / ("case-" + uuid.uuid4().hex)
        cls.lab.mkdir()
        cls.source = cls.lab / "source-with-private-name.mp4"
        command = [
            "ffmpeg",
            "-nostdin",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=160x90:rate=10",
            "-f",
            "lavfi",
            "-i",
            "anullsrc=r=48000:cl=mono",
            "-t",
            "4",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-metadata",
            "title=private-title-should-not-leak",
            "-metadata",
            "comment=C:\\private\\director\\brief.json",
            "-y",
            str(cls.source),
        ]
        subprocess.run(command, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        cls.package = cls.lab / "package"
        cls.run_cli("package", str(cls.source), str(cls.package), "--run")

    @classmethod
    def run_cli(cls, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-X", "utf8", str(SCRIPT), *args],
            cwd=REPO,
            text=True,
            encoding="utf-8",
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )

    def read_probe(self, path: Path) -> dict:
        result = subprocess.run(
            ["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
        )
        return json.loads(result.stdout)

    def test_package_has_three_modes_and_strips_private_metadata(self) -> None:
        manifest = json.loads((self.package / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual({item["id"] for item in manifest["media"]}, {"01", "02", "03"})
        package_text = "\n".join(
            path.read_text(encoding="utf-8", errors="ignore")
            for path in (
                self.package / "manifest.json",
                self.package / "README.md",
                self.package / "response-template.json",
            )
        )
        self.assertNotIn(str(self.source.resolve()), package_text)
        self.assertNotIn("private-title-should-not-leak", package_text)
        for media_id in ("01", "02", "03"):
            probe = self.read_probe(self.package / "media" / f"{media_id}.mp4")
            streams = probe["streams"]
            audio = [stream for stream in streams if stream.get("codec_type") == "audio"]
            if media_id == "02":
                self.assertFalse(audio)
            else:
                self.assertTrue(audio)
            tags = probe.get("format", {}).get("tags", {})
            self.assertNotIn("title", {str(key).lower() for key in tags})
            self.assertNotIn("comment", {str(key).lower() for key in tags})
        first_probe = self.read_probe(self.package / "media" / "03.mp4")
        video = next(
            stream for stream in first_probe["streams"] if stream.get("codec_type") == "video"
        )
        self.assertLessEqual(float(video["duration"]), 3.08)

    def test_missing_response_is_pending_and_never_auto_passes(self) -> None:
        result = self.run_cli("verify", str(self.package))
        self.assertEqual(result.returncode, 1, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["status"], "待审")
        self.assertFalse(report["automatic_pass"])
        self.assertIn("response_missing", {item["code"] for item in report["issues"]})

    def make_response(self, name: str = "response.json") -> Path:
        response_path = self.lab / name
        response = json.loads((self.package / "response-template.json").read_text(encoding="utf-8"))
        response["reviewer"] = {
            "anonymous_id": "reviewer-anon",
            "independent": True,
            "saw_prior_material": False,
        }
        response["viewing"] = {
            "first_pass_completed": True,
            "played_to_end": True,
            "modes_completed": ["03", "01", "02"],
        }
        for key, row in response["answers"].items():
            row["answer"] = f"对 {key} 的中性观察"
            row["evidence"] = "00:01 看到或听到的实际事实"
        response["reviewer_conclusion"] = "已完成首次观看，以上仅记录观察事实。"
        response_path.write_text(
            json.dumps(response, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        return response_path

    def test_complete_answer_without_creator_review_stays_pending(self) -> None:
        response = self.make_response("complete-without-producer.json")
        result = self.run_cli("verify", str(self.package), str(response))
        self.assertEqual(result.returncode, 1, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["status"], "待审")
        self.assertIn("producer_review_missing", {item["code"] for item in report["issues"]})

    def test_no_evidence_is_pending(self) -> None:
        response = self.make_response("no-evidence.json")
        data = json.loads(response.read_text(encoding="utf-8"))
        data["answers"]["main_subject"]["evidence"] = "暂无"
        response.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        result = self.run_cli("verify", str(self.package), str(response))
        self.assertEqual(result.returncode, 1, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["status"], "待审")
        self.assertIn("evidence_missing", {item["code"] for item in report["issues"]})

    def test_error_hint_or_gap_requires_rework(self) -> None:
        response = self.make_response("flagged.json")
        data = json.loads(response.read_text(encoding="utf-8"))
        data["flags"] = [{"kind": "hinting", "evidence": "00:02 的字幕暗示了画面没有证明的结论"}]
        response.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        result = self.run_cli("verify", str(self.package), str(response))
        self.assertEqual(result.returncode, 2, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["status"], "返工")
        self.assertIn("rework_required", {item["code"] for item in report["issues"]})

    def test_private_template_and_overwrite_guard(self):
        response = self.make_response("separate-response.json")
        template = self.lab / "producer-blank.json"
        run = self.run_cli(
            "verify", str(self.package), str(response), "--producer-template", str(template)
        )
        self.assertEqual(run.returncode, 1, run.stderr)
        blank = json.loads(template.read_text("utf8"))
        self.assertEqual(
            blank["response_sha256"], hashlib.sha256(response.read_bytes()).hexdigest()
        )
        self.assertFalse(blank["producer_verdict"])
        before = response.read_bytes()
        self.assertNotEqual(
            self.run_cli("verify", str(self.package), "--out", str(response)).returncode, 0
        )
        self.assertEqual(before, response.read_bytes())
        bad_output = self.package / "answers.json"
        self.assertEqual(
            self.run_cli("verify", str(self.package), "--out", str(bad_output)).returncode, 2
        )
        self.assertFalse(bad_output.exists())

    def test_package_with_producer_notes_is_rejected(self):
        duplicate = self.lab / "contaminated"
        shutil.copytree(self.package, duplicate)
        (duplicate / "brief.md").write_text("主创答案", encoding="utf8")
        self.assertEqual(self.run_cli("verify", str(duplicate)).returncode, 2)

    def test_creator_review_is_separate_and_required_for_pass(self) -> None:
        response = self.make_response("response-for-pass.json")
        response_hash = hashlib.sha256(response.read_bytes()).hexdigest()
        manifest = json.loads((self.package / "manifest.json").read_text(encoding="utf-8"))
        producer = self.lab / "producer-review.json"
        producer.write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "package_binding_sha256": manifest["binding_sha256"],
                    "response_sha256": response_hash,
                    "expected_answers": {
                        key: {"answer": "主创单独记录的预期", "evidence": "事实依据"}
                        for key in manifest["questions"]
                    },
                    "misread_resolutions": [],
                    "producer_verdict": "accept",
                    "producer_conclusion": "已独立复核，没有把审片答案预置给审片人。",
                },
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        result = self.run_cli(
            "verify",
            str(self.package),
            str(response),
            "--producer-review",
            str(producer),
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["status"], "通过")
        self.assertTrue(report["automatic_pass"])

    def test_creator_can_explicitly_reject_without_reported_misread(self) -> None:
        response = self.make_response("response-for-reject.json")
        response_hash = hashlib.sha256(response.read_bytes()).hexdigest()
        manifest = json.loads((self.package / "manifest.json").read_text(encoding="utf-8"))
        producer = self.lab / "producer-reject.json"
        producer.write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "package_binding_sha256": manifest["binding_sha256"],
                    "response_sha256": response_hash,
                    "expected_answers": {
                        key: {"answer": "主创单独记录的预期", "evidence": "事实依据"}
                        for key in manifest["questions"]
                    },
                    "misread_resolutions": [],
                    "producer_verdict": "reject",
                    "producer_conclusion": "主创发现了需要返工的错误。",
                },
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        result = self.run_cli(
            "verify",
            str(self.package),
            str(response),
            "--producer-review",
            str(producer),
        )
        self.assertEqual(result.returncode, 2, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["status"], "返工")
        self.assertIn("rework_required", {item["code"] for item in report["issues"]})


if __name__ == "__main__":
    unittest.main()

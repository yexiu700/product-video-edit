"""拍摄原片 → 分镜库。运行 python ingest.py -h 查看操作。"""

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

sys.dont_write_bytecode = True
from common import Job, require, run, save
import clips
import source
import library
import market


def doctor():
    print("Python", sys.version.split()[0])
    require(sys.version_info >= (3, 10), "需要 Python 3.10 或更高版本")
    for tool in ("ffmpeg", "ffprobe"):
        print(run(tool, "-version").decode("utf8", "replace").splitlines()[0])
    require(b"libx264" in run("ffmpeg", "-hide_banner", "-encoders"), "缺少 libx264 编码器")
    require(
        b"-fps_mode" in run("ffmpeg", "-hide_banner", "-h", "full"), "需要支持 -fps_mode 的 FFmpeg"
    )
    filters = run("ffmpeg", "-hide_banner", "-filters")
    print(
        "HDR 转 SDR",
        "可用" if b"zscale" in filters and b"tonemap" in filters else "需要 zscale 和 tonemap",
    )
    print("可选 agy", shutil.which("agy") or "未安装，可使用本地复核流程")


def main():
    p0_tools = {"p0": "p0.py", "p0-accept": "p0_accept.py", "p0-rescue": "p0_rescue.py"}
    if sys.argv[1:2] and sys.argv[1] in p0_tools:
        import runpy
        path = Path(__file__).with_name(p0_tools[sys.argv.pop(1)])
        return runpy.run_path(str(path), run_name="__main__")
    parser = argparse.ArgumentParser(description=__doc__, epilog="分镜复核、反向验收和原片挽救可分别运行 p0 -h、p0-accept -h、p0-rescue -h。")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("doctor", help="检查运行环境")
    actions = {}
    for name, desc in [
        ("init", "创建独立工作目录"),
        ("scan", "盘点和抽样"),
        ("prepare", "候选去重并生成代理"),
        ("draft", "生成待核对的时间窗"),
        ("render", "本地精切和生成索引"),
        ("publish", "发布预检，显式 --apply 后写库"),
        ("verify", "回读已发布文件"),
        ("merge", "合并可用索引并重映射路径"),
    ]:
        p = sub.add_parser(name, help=desc)
        p.add_argument("--job", required=True, help="本地批次工作目录")
        actions[name] = p
    init = actions["init"]
    for name in ("source", "library", "batch"):
        init.add_argument("--" + name, required=True)
    init.add_argument("--count", type=int, default=0, help="目标新增原片数，0 使用所选列表")
    init.add_argument("--category", default="", help="单品类默认值，混合时在 picks.jsonl 逐条指定")
    init.add_argument("--source-market", choices=market.ORIGINS, help="批次拍摄来源，仅用于溯源")
    init.add_argument("--source-channel", help="批次来源渠道，例如 short-video 或 ecommerce")
    actions["merge"].add_argument(
        "--market", choices=market.TARGETS, help="只生成指定市场的合并清单"
    )
    actions["merge"].add_argument("--reviews", type=Path, help="已复核的旧分镜市场补标 JSONL")
    for name in ("include", "exclude"):
        init.add_argument("--" + name, action="append", default=[], help="相对路径子串，可重复")
    actions["scan"].add_argument("--preview", type=int, default=0, help="九宫格预览原片数")
    actions["scan"].add_argument("--offset", type=int, default=0)
    actions["prepare"].add_argument(
        "--auto", action="store_true", help="单品类按清单顺序取用，未指定数量时处理全部"
    )
    actions["publish"].add_argument("--apply", action="store_true", help="执行发布")
    args = parser.parse_args()
    if args.cmd == "doctor":
        return doctor()
    if args.cmd == "init":
        cfg = {k: v for k, v in vars(args).items() if k not in ("job", "cmd")}
        for k in ("source", "library"):
            cfg[k] = str(Path(cfg[k]).expanduser().resolve())
        job = Job(args.job, cfg)
        require(job.source.is_dir(), "原片目录不存在")
        require(not job.root.exists() or not any(job.root.iterdir()), "工作目录非空，请续跑或新建")
        save(job.root / "config.json", json.dumps(cfg, ensure_ascii=False, indent=2))
        print("已创建", job.root)
        return
    job = Job(args.job)
    if args.cmd == "scan":
        source.scan(job, args.preview, args.offset)
    elif args.cmd == "prepare":
        source.prepare(job, args.auto)
    elif args.cmd == "draft":
        source.draft(job)
    elif args.cmd == "render":
        clips.render(job)
        library.manifest(job)
    elif args.cmd == "publish":
        library.publish(job, args.apply)
    elif args.cmd == "verify":
        library.verify(job)
    elif args.cmd == "merge":
        library.merge(job, args.market, args.reviews)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired) as exc:
        print("停止执行", exc, file=sys.stderr)
        sys.exit(1)

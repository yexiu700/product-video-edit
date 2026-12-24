"""本地 stdio MCP。配置中指定数据文件，工具参数不能改库根或任意写文件。"""

import sys

sys.dont_write_bytecode = True
import argparse
from pathlib import Path

from catalogue import default_db
from mcp.server.fastmcp import FastMCP, Image
from selection import Library
from storyboard import match

app = FastMCP("footage-search")
DB = default_db()
MEDIA = None


def library():
    return Library(DB, MEDIA)


@app.tool()
def search_clips(
    query: str = "",
    market: str = "",
    category: str = "",
    orientation: str = "",
    model: str = "",
    claim: str = "",
    action: str = "",
    role: str = "",
    scene: str = "",
    no_people: bool = False,
    no_chinese: bool = False,
    languages: list[str] | None = None,
    duration_ms: int | None = None,
    accent_ms: int | None = None,
    speed: float = 1.0,
    distinct: bool = True,
    limit: int = 5,
    discover: bool = False,
    unused_days: int | None = None,
    screen_verified: bool = False,
) -> dict:
    """按市场、文案、型号与时长选镜。只允许 candidates 进入剪辑。related 仅供补证。"""
    args = locals().copy()
    args.pop("query")
    with library() as lib:
        return lib.find(query, **args)


@app.tool()
def match_script(
    segments: list[dict],
    market: str,
    category: str,
    orientation: str = "",
    model: str = "",
    no_people: bool = False,
    no_chinese: bool = False,
    limit: int = 3,
    screen_verified: bool = False,
) -> dict:
    """按意群选镜。每段可给 text、query、duration_ms、accent_ms、claim，返回建议切点与缺口。"""
    with library() as lib:
        return match(
            lib,
            segments,
            market=market,
            category=category,
            orientation=orientation,
            model=model,
            no_people=no_people,
            no_chinese=no_chinese,
            limit=limit,
            screen_verified=screen_verified,
        )


@app.tool()
def check_coverage(
    segments: list[dict],
    market: str,
    category: str,
    orientation: str = "",
    model: str = "",
    no_people: bool = False,
    no_chinese: bool = False,
    screen_verified: bool = False,
) -> dict:
    """按实际意群逐个检查能否覆盖。仅给出简表，不创建视频。"""
    report = match_script(segments, market, category, orientation, model, no_people, no_chinese,
                          screen_verified=screen_verified)
    return dict(
        p0=report["p0"],
        covered=report["covered"],
        total=report["total"],
        details=[
            dict(
                id=s["id"],
                gap=s["gap"],
                required_claims=s["required_claims"],
                clip_id=(s["selected"] or {}).get("clip_id"),
            )
            for s in report["segments"]
        ],
    )


@app.tool()
def find_sequence(market: str, model: str = "", count: int = 5) -> list[dict]:
    """查询已核实型号、布景、场次与前后状态的连续镜头组。"""
    with library() as lib:
        return lib.sequence(market, model, count)


@app.tool()
def find_alternatives(
    clip_id: str,
    market: str,
    claim: str = "",
    duration_ms: int | None = None,
    no_people: bool = False,
    no_chinese: bool = False,
    limit: int = 5,
) -> dict:
    """查询同类替换镜头。功能演示时传入原卖点，使用前复看布景与机身。"""
    with library() as lib:
        return lib.alternatives(
            clip_id,
            market=market,
            claim=claim,
            duration_ms=duration_ms,
            no_people=no_people,
            no_chinese=no_chinese,
            distinct=True,
            limit=limit,
        )


@app.tool()
def get_source(clip_id: str) -> dict:
    """用完整分镜编号回查原片、切片版本和复核记录。不会自动放行素材。"""
    with library() as lib:
        return lib.source(clip_id)


@app.tool()
def get_preview(clip_id: str) -> Image:
    """只读取当前切片的内嵌低清预览，不能用于判断完整动作。"""
    with library() as lib:
        return Image(data=lib.preview(clip_id), format="jpeg")


@app.tool()
def record_usage(
    clip_id: str,
    project: str,
    market: str,
    start_ms: int,
    end_ms: int,
    confirm_actual_use: bool = False,
    model: str = "",
    claim: str = "",
    feedback: str = "",
) -> dict:
    """仅在已确认实际成片引用后登记片内时间，候选、预览和测试不能登记。相同引用可更新反馈。"""
    if not confirm_actual_use:
        raise ValueError("请确认真实成片已使用")
    with library() as lib:
        return lib.record(clip_id, project, market, start_ms, end_ms, model, claim, feedback)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--db", type=Path, default=DB)
    p.add_argument("--media", type=Path)
    args = p.parse_args()
    DB = args.db
    MEDIA = args.media
    with library():
        pass
    app.run(transport="stdio")

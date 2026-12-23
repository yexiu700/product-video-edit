"""只读核验当前快照的索引、时长、市场、用途、证据与候选隔离。"""

import argparse
import json
import sys
from pathlib import Path

sys.dont_write_bytecode = True
from catalogue import default_db, need
from selection import Library, timing, valid_cut, window


def verify(db):
    count = flex = links = 0
    with Library(db) as lib:
        need(lib.con.execute("pragma integrity_check").fetchone()[0] == "ok", "快照不完整")
        seen = set()
        for (data,) in lib.con.execute("select data from shots"):
            r = json.loads(data)
            k = r["clip_id"]
            status = r["state"]
            need(k not in seen, "重复编号")
            seen.add(k)
            s = lib.source(k)
            need(
                s["version"]["sha256"] == r["sha256"]
                and s["source"]["source_sha256"] == r["source_sha256"],
                "版本不匹配 " + k,
            )
            if status != "ready":
                need(not r["candidate"] and not r["claim_markets"], "未放行记录误带卖点 " + k)
                continue
            count += 1
            need(
                r["candidate"]
                and s["version"]["media_verified"]
                and r["review"]["reviewed"]
                and r["market_scope"],
                "未核验候选 " + k,
            )
            need(
                not s["source"]["conflict"] and r["facts_id"] == lib.meta["summary"]["facts_id"],
                "版本冲突 " + k,
            )
            actual = {
                m for (m,) in lib.con.execute("select market from markets where clip_id=?", (k,))
            }
            need(actual == set(r["market_scope"]), "市场不同 " + k)
            if r["purpose"] == "仅本型号":
                need(r["verified_model"], "仅本型号缺证明")
            a, b, u, _v, m = timing(r)
            flex += int(r["review"].get("cut_mode") == "flex")
            for duration in [m, b - a]:
                w = window(r, duration)
                need(
                    w
                    and valid_cut(r, w["start_ms"], w["end_ms"])
                    and w["end_ms"] - w["start_ms"] == duration,
                    "切点错误 " + k,
                )
            need(
                not window(r, b - a + 1)
                and not valid_cut(r, a, b + 1)
                and not valid_cut(r, u, u + m - 1),
                "越界 " + k,
            )
            for claim, markets in r["claim_markets"].items():
                rule = lib.meta["rulebook"]["claims"][claim]
                need(
                    set(markets) <= actual and (rule["scope"] == "VISUAL" or "CN" not in markets),
                    "卖点市场异常 " + k,
                )
                for market in markets:
                    links += 1
                    lib.validate(r, market, a, b, r["verified_model"], claim)
                    need(
                        lib.con.execute(
                            "select 1 from evidence where claim=? and market=? and clip_id=?",
                            (claim, market, k),
                        ).fetchone(),
                        "卖点缺记录",
                    )
        need(count == lib.meta["counts"]["ready"], "可用计数不一致")
        previews = lib.con.execute(
            "select count(*) from previews where hex(substr(jpeg,1,2))='FFD8'"
        ).fetchone()[0]
        need(previews == lib.meta["preview_count"], "预览缺失")
        return dict(
            versions=len(seen), ready=count, flex=flex, claim_market_pairs=links, previews=previews
        )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--db", type=Path, default=default_db())
    print(verify(p.parse_args().db))

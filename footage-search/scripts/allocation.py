"""全片意群的候选分配。

检索端已经在 ``Library.find`` 中完成市场、证据、时长和版本筛选；本模块
只处理这些合格候选之间的组合关系。它先用带容量的二分网络求最大覆盖，
再在最大流的约束下用最小代价流保留候选原始排序，并兼顾使用历史、同源和
视觉组。任何候选都不能被两个意群占用。
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import Any, Iterable, Mapping, Sequence

# 代价是整数，便于 Python 3.10 标准库里的最短路保持确定性。
RANK_WEIGHT = 100
USES_WEIGHT = 7
RESOURCE_FREQUENCY_WEIGHT = 3
SOURCE_REUSE_PENALTY = 35
GROUP_REUSE_PENALTY = 20


@dataclass(frozen=True)
class _EdgeInfo:
    segment: int
    clip_id: str
    cost: int


class _FlowEdge:
    __slots__ = ("to", "rev", "capacity", "cost")

    def __init__(self, to: int, rev: int, capacity: int, cost: int):
        self.to = to
        self.rev = rev
        self.capacity = capacity
        self.cost = cost


def _add_edge(graph: list[list[_FlowEdge]], left: int, right: int, capacity: int, cost: int):
    forward = _FlowEdge(right, len(graph[right]), capacity, cost)
    reverse = _FlowEdge(left, len(graph[left]), 0, -cost)
    graph[left].append(forward)
    graph[right].append(reverse)


def _number(value: Any, default: int = 0) -> int:
    """把库中的使用次数/排序转成非负整数，异常值不参与排序。"""

    try:
        result = int(value)
    except (TypeError, ValueError):
        return default
    return result if result >= 0 else default


def _candidate_rank(candidate: Mapping[str, Any], position: int) -> int:
    # Library.find 的返回顺序是候选原始排序；测试和下游也可以显式保留
    # rank，防止在传输 JSON 后候选数组被重新排列。
    for key in ("rank", "candidate_rank", "original_rank"):
        if key in candidate:
            return _number(candidate[key], position)
    return position


def _resource(value: Any) -> str:
    return str(value or "")


def _normalise_candidates(reports: Sequence[Mapping[str, Any]]):
    """返回每段去重后的候选及反向索引。

    同一段重复返回相同 clip_id 时只保留排序更靠前的一条，避免库或 MCP
    传输层的重复项影响分配。不同段之间的同一 clip_id 保留为同一个网络
    节点，因此不会被重复使用。
    """

    per_segment: list[list[dict[str, Any]]] = []
    by_clip: dict[str, dict[str, Any]] = {}
    for segment, report in enumerate(reports):
        best: dict[str, dict[str, Any]] = {}
        raw = report.get("candidates", ()) if isinstance(report, Mapping) else ()
        if isinstance(raw, Mapping) or isinstance(raw, (str, bytes)):
            raw = ()
        for position, candidate in enumerate(raw):
            if not isinstance(candidate, Mapping):
                continue
            clip_id = candidate.get("clip_id")
            if not isinstance(clip_id, str) or not clip_id:
                continue
            item = dict(candidate)
            item["_rank"] = _candidate_rank(candidate, position)
            item["_position"] = position
            previous = best.get(clip_id)
            if previous is None or (item["_rank"], position, clip_id) < (
                previous["_rank"],
                previous["_position"],
                clip_id,
            ):
                best[clip_id] = item
            old = by_clip.get(clip_id)
            if old is None or item["_rank"] < old["_rank"]:
                by_clip[clip_id] = item
        items = sorted(best.values(), key=lambda x: (x["_rank"], x["_position"], x["clip_id"]))
        per_segment.append(items)
    return per_segment, by_clip


def _edge_infos(per_segment: Sequence[Sequence[Mapping[str, Any]]]) -> list[_EdgeInfo]:
    """生成带资源频率的边代价。"""

    source_segments: dict[str, set[int]] = defaultdict(set)
    group_segments: dict[str, set[int]] = defaultdict(set)
    for segment, candidates in enumerate(per_segment):
        for candidate in candidates:
            source = _resource(candidate.get("source_id"))
            group = _resource(candidate.get("visual_group"))
            if source:
                source_segments[source].add(segment)
            if group:
                group_segments[group].add(segment)

    edges: list[_EdgeInfo] = []
    for segment, candidates in enumerate(per_segment):
        for candidate in candidates:
            source = _resource(candidate.get("source_id"))
            group = _resource(candidate.get("visual_group"))
            rank = _number(candidate.get("_rank"))
            uses = _number(candidate.get("uses"))
            # 候选自身的原始排序是第一优先级；历史使用、重复资源风险只作
            # 次级代价，不能以这些软偏好牺牲最大覆盖。
            cost = rank * RANK_WEIGHT + uses * USES_WEIGHT
            if source:
                cost += max(0, len(source_segments[source]) - 1) * RESOURCE_FREQUENCY_WEIGHT
            if group:
                cost += max(0, len(group_segments[group]) - 1) * RESOURCE_FREQUENCY_WEIGHT
            edges.append(
                _EdgeInfo(
                    segment=segment,
                    clip_id=str(candidate["clip_id"]),
                    cost=cost,
                )
            )
    return edges


def _shortest_path(graph: list[list[_FlowEdge]], start: int, goal: int):
    """Bellman-Ford/SPFA 风格最短路，支持残量图中的负反向边。"""

    count = len(graph)
    distance: list[int | None] = [None] * count
    previous: list[tuple[int, int] | None] = [None] * count
    queue = [start]
    queued = {start}
    distance[start] = 0
    cursor = 0
    while cursor < len(queue):
        node = queue[cursor]
        cursor += 1
        queued.discard(node)
        base = distance[node]
        if base is None:
            continue
        for edge_index, edge in enumerate(graph[node]):
            if edge.capacity <= 0:
                continue
            new = base + edge.cost
            old = distance[edge.to]
            # 残量图包含零代价反向边。等价代价时不能改前驱，否则可能
            # 形成零代价前驱环，回溯路径不再严格接近 source。
            if old is None or new < old:
                distance[edge.to] = new
                previous[edge.to] = (node, edge_index)
                if edge.to not in queued:
                    queue.append(edge.to)
                    queued.add(edge.to)
    if distance[goal] is None:
        return None
    return distance[goal], previous


def _min_cost_max_flow(
    segment_count: int, clip_ids: Sequence[str], infos: Sequence[_EdgeInfo]
) -> tuple[dict[int, str], int, int]:
    """在 segment -> clip 二分网络上发送最大流并最小化代价。"""

    source = 0
    first_segment = 1
    first_clip = first_segment + segment_count
    sink = first_clip + len(clip_ids)
    graph: list[list[_FlowEdge]] = [[] for _ in range(sink + 1)]
    clip_node = {clip_id: first_clip + i for i, clip_id in enumerate(clip_ids)}
    for segment in range(segment_count):
        _add_edge(graph, source, first_segment + segment, 1, 0)
    for clip_id in clip_ids:
        _add_edge(graph, clip_node[clip_id], sink, 1, 0)

    # 排序后加入，消除候选 JSON 和字典顺序对并列结果的影响。
    for info in sorted(infos, key=lambda x: (x.segment, x.cost, x.clip_id)):
        _add_edge(
            graph,
            first_segment + info.segment,
            clip_node[info.clip_id],
            1,
            info.cost,
        )

    assignment: dict[int, str] = {}
    total_cost = 0
    flow = 0
    while True:
        shortest = _shortest_path(graph, source, sink)
        if shortest is None:
            break
        path_cost, previous = shortest
        node = sink
        while node != source:
            prior = previous[node]
            if prior is None:  # pragma: no cover - shortest_path 已保证可达
                break
            parent, edge_index = prior
            edge = graph[parent][edge_index]
            edge.capacity -= 1
            graph[node][edge.rev].capacity += 1
            node = parent
        flow += 1
        total_cost += path_cost

    # segment -> clip 的正向边容量为 0 表示该边在最终流中被使用。
    for segment in range(segment_count):
        node = first_segment + segment
        for edge in graph[node]:
            if first_clip <= edge.to < sink and edge.capacity == 0:
                assignment[segment] = clip_ids[edge.to - first_clip]
                break
    return assignment, flow, total_cost


def _pair_penalty(
    assignment: Mapping[int, str], candidates: Mapping[str, Mapping[str, Any]]
) -> int:
    source_counts: dict[str, int] = defaultdict(int)
    group_counts: dict[str, int] = defaultdict(int)
    for clip_id in assignment.values():
        candidate = candidates.get(clip_id, {})
        source = _resource(candidate.get("source_id"))
        group = _resource(candidate.get("visual_group"))
        if source:
            source_counts[source] += 1
        if group:
            group_counts[group] += 1
    return sum((n - 1) * SOURCE_REUSE_PENALTY for n in source_counts.values() if n > 1) + sum(
        (n - 1) * GROUP_REUSE_PENALTY for n in group_counts.values() if n > 1
    )


def _diversify(
    assignment: dict[int, str],
    per_segment: Sequence[Sequence[Mapping[str, Any]]],
    by_clip: Mapping[str, Mapping[str, Any]],
    infos: Sequence[_EdgeInfo],
):
    """在不降低覆盖的情况下做确定性的资源去重局部改进。

    网络边代价保证了最大覆盖和基本排序；同源/视觉组是跨边的组合成本，
    无需把它们错误地当成硬限制。这里尝试单边替换和两段交换，只接受总
    代价严格下降，因此不会改变覆盖数量，也不会重复 clip_id。
    """

    edge_cost = {(info.segment, info.clip_id): info.cost for info in infos}

    def total():
        return sum(edge_cost[(s, c)] for s, c in assignment.items()) + _pair_penalty(
            assignment, by_clip
        )

    changed = True
    while changed:
        changed = False
        used = set(assignment.values())
        before = total()
        for segment in sorted(assignment):
            current = assignment[segment]
            for candidate in per_segment[segment]:
                replacement = str(candidate.get("clip_id", ""))
                if not replacement or replacement == current or replacement in used:
                    continue
                if (segment, replacement) not in edge_cost:
                    continue
                assignment[segment] = replacement
                after = total()
                if after < before:
                    changed = True
                    break
                assignment[segment] = current
            if changed:
                break
        if changed:
            continue
        # 交换两个已分配候选，适用于两个边代价接近但同源的情况。
        segments = sorted(assignment)
        for left, segment in enumerate(segments):
            for other in segments[left + 1 :]:
                first, second = assignment[segment], assignment[other]
                if (segment, second) not in edge_cost or (other, first) not in edge_cost:
                    continue
                assignment[segment], assignment[other] = second, first
                after = total()
                if after < before:
                    changed = True
                    break
                assignment[segment], assignment[other] = first, second
            if changed:
                break


def allocate(reports: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    """为多段意群分配不重复候选。

    ``reports`` 的顺序就是文案顺序。每个 report 至少含 ``candidates`` 数组，
    候选必须来自同一查询条件下的 ``Library.find``，本函数不会放宽或重新
    验证市场、证据、时长、型号和版本。返回的 ``assignment`` 键为输入段
    下标，``blocked`` 说明没有选中的段是被哪些已占用候选阻塞。
    """

    reports = list(reports)
    per_segment, by_clip = _normalise_candidates(reports)
    infos = _edge_infos(per_segment)
    clip_ids = sorted({info.clip_id for info in infos})
    assignment, flow, flow_cost = _min_cost_max_flow(len(reports), clip_ids, infos)
    _diversify(assignment, per_segment, by_clip, infos)
    # 局部去重可能改变边代价，但不会改变流量；对外记录最终可复算的软
    # 成本，避免把中间求解成本误称为最终选择成本。
    edge_cost = {(info.segment, info.clip_id): info.cost for info in infos}
    final_cost = sum(edge_cost[(s, c)] for s, c in assignment.items()) + _pair_penalty(
        assignment, by_clip
    )
    occupied_by: dict[str, int] = {clip_id: segment for segment, clip_id in assignment.items()}
    blocked: dict[int, dict[str, Any]] = {}
    for segment, candidates in enumerate(per_segment):
        if segment in assignment:
            continue
        occupied = []
        for candidate in candidates:
            clip_id = str(candidate["clip_id"])
            if clip_id in occupied_by:
                occupied.append(dict(clip_id=clip_id, by=occupied_by[clip_id]))
        if occupied:
            blocked[segment] = {
                "reason": "组合占用导致缺镜：候选已被其他意群占用",
                "occupied": occupied,
            }
        else:
            blocked[segment] = {
                "reason": "候选池中没有可分配的合格镜头",
                "occupied": [],
            }
    return {
        "assignment": assignment,
        "covered": len(assignment),
        "total": len(reports),
        "flow": flow,
        "cost": final_cost,
        "flow_cost": flow_cost,
        "blocked": blocked,
        "occupied_by": occupied_by,
        "pool_sizes": [len(x) for x in per_segment],
        "candidates": per_segment,
    }

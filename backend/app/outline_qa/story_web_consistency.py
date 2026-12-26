"""StoryWeb v3 的题材无关确定性门禁。

证明的是**声明模型内部的闭合性**，不是文学质量或真实读者体验：
- 叙事层真实嵌套/跨层桥接（不是只写多个标签）；
- 因果节点成网、无环、无孤岛，全部收束到终章节点；
- 每个秘密有≥2/3条逐字可查的线索，至少一条在开卷卷内，且都在揭示前；
- 读者/角色的知情有见证：读者不提前知道真相，每条线索真的被看见，
  未被授权的角色不能提前知道；真相持有者必须有“知道”授予；
- 每条 plan.thread 都有承诺对其 resolve 章兑现；所有承诺在终章前关闭；
- 关键关系弧有转折、代价与落点，且与 plan.relationships 的检查点同源对齐；
- 开卷母题在结尾获得新义并落到终章；
- 若声明机械时间循环，则必须同时存在并通过 closure v2（time profile）。

``semantic="not_run"`` 始终成立。
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field

from app.generation import story_web as sw

STORY_WEB_CHECK_KEYS = (
    "alignment", "layers", "causality", "secrets", "clues", "knowledge",
    "promises", "bonds", "motifs", "ending", "complexity", "temporal",
)

WEB_CODES = (
    "story_web_alignment_violation",
    "story_web_budget_exceeded",
    "story_web_layer_invalid",
    "story_web_layer_disconnected",
    "story_web_volume_uncovered",
    "story_web_causal_cycle",
    "story_web_causal_time_inversion",
    "story_web_node_orphan",
    "story_web_node_invalid",
    "story_web_secret_reveal_invalid",
    "story_web_clue_invalid",
    "story_web_clue_after_reveal",
    "story_web_clue_missing",
    "story_web_opening_clue_missing",
    "story_web_clue_quote_missing",
    "story_web_clue_unnoticed",
    "story_web_knowledge_boundary",
    "story_web_promise_unclosed",
    "story_web_bond_invalid",
    "story_web_motif_invalid",
    "story_web_opening_motif_missing",
    "story_web_ending_invalid",
    "story_web_complexity_unmet",
    "story_web_temporal_closure_required",
    "story_web_temporal_closure_blocked",
)

_GROUP_BY_CODE = {
    "story_web_alignment_violation": "alignment",
    "story_web_budget_exceeded": "alignment",
    "story_web_layer_invalid": "layers",
    "story_web_layer_disconnected": "layers",
    "story_web_volume_uncovered": "layers",
    "story_web_causal_cycle": "causality",
    "story_web_causal_time_inversion": "causality",
    "story_web_node_orphan": "causality",
    "story_web_node_invalid": "causality",
    "story_web_secret_reveal_invalid": "secrets",
    "story_web_clue_invalid": "clues",
    "story_web_clue_after_reveal": "clues",
    "story_web_clue_missing": "clues",
    "story_web_opening_clue_missing": "clues",
    "story_web_clue_quote_missing": "clues",
    "story_web_clue_unnoticed": "knowledge",
    "story_web_knowledge_boundary": "knowledge",
    "story_web_promise_unclosed": "promises",
    "story_web_bond_invalid": "bonds",
    "story_web_motif_invalid": "motifs",
    "story_web_opening_motif_missing": "motifs",
    "story_web_ending_invalid": "ending",
    "story_web_complexity_unmet": "complexity",
    "story_web_temporal_closure_required": "temporal",
    "story_web_temporal_closure_blocked": "temporal",
}


@dataclass(frozen=True)
class StoryWebViolation:
    """稳定 code + 可定位 paths + 可读 message。"""

    code: str
    paths: tuple[str, ...]
    message: str

    def to_dict(self) -> dict:
        return {"code": self.code, "paths": list(self.paths), "message": self.message}


@dataclass(frozen=True)
class StoryWebGateResult:
    status: str                       # "pass" | "block" | "skipped"
    violations: tuple[StoryWebViolation, ...] = ()
    checks: dict = field(default_factory=dict)
    stats: dict = field(default_factory=dict)
    plan_hash: str = ""
    semantic: str = "not_run"

    def to_dict(self) -> dict:
        return {
            "status": self.status,
            "violations": [item.to_dict() for item in self.violations],
            "checks": self.checks,
            "stats": self.stats,
            "plan_hash": self.plan_hash,
            "semantic": self.semantic,
        }


def _dicts(raw) -> list[dict]:
    return [item for item in raw if isinstance(item, dict)] if isinstance(raw, list) else []


def _int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _str(value) -> str:
    return value.strip() if isinstance(value, str) else ""


def _plan_hash(plan) -> str:
    try:
        canonical = json.dumps(plan, ensure_ascii=False, sort_keys=True,
                               separators=(",", ":"), default=str)
    except (TypeError, ValueError):
        canonical = repr(plan)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _last_chapter(plan: dict) -> int:
    volumes = _dicts(plan.get("volumes"))
    if volumes and _int(volumes[-1].get("end")):
        return volumes[-1]["end"]
    timeline = _dicts(plan.get("timeline"))
    chapters = [item.get("chapter") for item in timeline if _int(item.get("chapter"))]
    return max(chapters) if chapters else 0


def _timeline_text(plan: dict) -> dict[int, str]:
    text: dict[int, str] = {}
    for item in _dicts(plan.get("timeline")):
        chapter = item.get("chapter")
        if not _int(chapter):
            continue
        text[chapter] = (text.get(chapter, "") + " " + str(item.get("event") or "")).strip()
    return text


def _skipped(plan) -> StoryWebGateResult:
    return StoryWebGateResult(
        status="skipped", violations=(), checks={},
        stats={"story_web_present": False},
        plan_hash=_plan_hash(plan) if isinstance(plan, dict) else "",
        semantic="not_run",
    )


def story_web_gate(plan: dict | None, *, require_temporal_closure: bool = True) -> StoryWebGateResult:
    """对完整 plan 的 story_web 做题材无关的确定性闭合性判定。"""
    if not isinstance(plan, dict):
        return _skipped(plan)
    raw = plan.get("story_web")
    if raw is None:
        return _skipped(plan)
    plan_hash = _plan_hash(plan)
    violations: list[StoryWebViolation] = []

    def add(code: str, paths, message: str) -> None:
        violations.append(StoryWebViolation(
            code=code, paths=tuple(str(p) for p in paths), message=message))

    if not isinstance(raw, dict):
        add("story_web_alignment_violation", ("story_web",), "story_web 必须是 StoryWeb 对象")
        bad_checks = {key: {"ok": True, "n": 0} for key in STORY_WEB_CHECK_KEYS}
        bad_checks["alignment"]["ok"] = False
        return _finish(plan_hash, violations, bad_checks, {"story_web_present": True, "corrupt": True})

    web = raw
    version = web.get("version", sw.STORY_WEB_VERSION)
    if version != sw.STORY_WEB_VERSION or web.get("profile", "universal") != "universal":
        add("story_web_alignment_violation", ("story_web",),
            "story_web 必须是 version=3、profile=universal")
    complexity = web.get("complexity")
    if complexity not in sw.COMPLEXITY_TIERS:
        add("story_web_alignment_violation", ("story_web.complexity",),
            f"complexity 必须是 {sw.COMPLEXITY_TIERS} 之一，当前 {complexity!r}")
        complexity = "standard"
    for item in sw.story_web_limit_violations(web):
        add(item.code, (item.path,), item.message)

    last = _last_chapter(plan)
    volumes = [item for item in _dicts(plan.get("volumes"))
               if _int(item.get("start")) and _int(item.get("end"))]
    first_end = volumes[0]["end"] if volumes else max(1, last)
    timeline_text = _timeline_text(plan)
    characters = {str(c.get("name")) for c in _dicts(plan.get("characters"))
                  if isinstance(c.get("name"), str)}
    threads = _dicts(plan.get("threads"))
    relations = _dicts(plan.get("relationships"))
    rel_chapters: dict[frozenset[str], list[int]] = {}
    for relation in relations:
        left, right = relation.get("left"), relation.get("right")
        if not isinstance(left, str) or not isinstance(right, str):
            continue
        pair = frozenset((left, right))
        points = [item.get("chapter") for item in _dicts(relation.get("checkpoints"))
                  if _int(item.get("chapter"))]
        rel_chapters[pair] = points
        if not _str(relation.get("target_state")):
            add("story_web_bond_invalid", ("relationships",),
                f"关系 {left}×{right} 缺少可落地的 target_state；复杂叙事中每段关系都要有去处")
        if not points:
            add("story_web_bond_invalid", ("relationships",),
                f"关系 {left}×{right} 没有任何 checkpoints；不能只给初始关系而不安排后文变化")

    # ── 1. 叙事层：父子关系、depth 与真实包含 ───────────────────────────────
    layer_items = web.get("layers")
    layers = _dicts(layer_items)
    if not isinstance(layer_items, list):
        add("story_web_layer_invalid", ("story_web.layers",), "layers 必须是数组")
    layer_by_id: dict[str, dict] = {}
    layer_index: dict[str, int] = {}
    for index, layer in enumerate(layers):
        lid = layer.get("id")
        if not isinstance(lid, str) or not lid:
            add("story_web_layer_invalid", (f"story_web.layers[{index}].id",),
                "叙事层缺少非空 id")
            continue
        if lid in layer_by_id:
            add("story_web_layer_invalid", (f"story_web.layers[{index}].id",),
                f"叙事层 id 重复：{lid}")
            continue
        layer_by_id[lid] = layer
        layer_index[lid] = index
    if not layers:
        add("story_web_layer_invalid", ("story_web.layers",), "至少需要一层叙事层（W0 外层）")
    roots = [layer for layer in layers if not _str(layer.get("parent"))]
    if len(roots) != 1:
        add("story_web_layer_invalid", ("story_web.layers",),
            f"必须恰有一个根叙事层，当前 {len(roots)} 个")
    elif roots[0].get("kind") != "outer":
        add("story_web_layer_invalid", ("story_web.layers",),
            "根叙事层的 kind 必须是 outer")
    layer_depth: dict[str, int] = {}
    for layer in layers:
        lid = layer.get("id")
        if not isinstance(lid, str) or lid not in layer_by_id:
            continue
        start, end = layer.get("start_chapter"), layer.get("end_chapter")
        if not (_int(start) and _int(end) and 1 <= start <= end <= last):
            add("story_web_layer_invalid", (f"story_web.layers[{layer_index[lid]}]",),
                f"叙事层 {lid} 的章范围必须在 1..{last} 且 start<=end")
        parent = _str(layer.get("parent"))
        if not parent:
            if layer.get("kind") != "outer":
                add("story_web_layer_invalid", (f"story_web.layers[{layer_index[lid]}]",),
                    f"外层根 {lid} 的 kind 必须是 outer")
            layer_depth[lid] = 0
            continue
        parent_layer = layer_by_id.get(parent)
        if parent_layer is None:
            add("story_web_layer_invalid", (f"story_web.layers[{layer_index[lid]}].parent",),
                f"叙事层 {lid} 的父层 {parent!r} 不存在")
            continue
        if parent == lid:
            add("story_web_layer_invalid", (f"story_web.layers[{layer_index[lid]}].parent",),
                f"叙事层 {lid} 不能以自己为父层")
            continue
        if layer.get("kind") == "outer":
            add("story_web_layer_invalid", (f"story_web.layers[{layer_index[lid]}].kind",),
                f"嵌套层 {lid} 不能声明为 outer")
        p_start, p_end = parent_layer.get("start_chapter"), parent_layer.get("end_chapter")
        if _int(start) and _int(end) and _int(p_start) and _int(p_end) and not (
                p_start <= start and end <= p_end):
            add("story_web_layer_invalid", (f"story_web.layers[{layer_index[lid]}]",),
                f"层 {lid} 的章范围 [{start},{end}] 必须真实包含在父层 {parent} "
                f"[{p_start},{p_end}] 内")
    for layer in layers:
        lid = layer.get("id")
        if not isinstance(lid, str) or lid not in layer_by_id:
            continue
        seen: set[str] = set()
        cur: dict | None = layer
        depth = 0
        while cur is not None:
            cur_id = cur.get("id")
            if not isinstance(cur_id, str) or cur_id in seen:
                add("story_web_layer_invalid", (f"story_web.layers[{layer_index[lid]}].parent",),
                    f"叙事层 {lid} 的父链存在环或悬空引用")
                depth = -1
                break
            seen.add(cur_id)
            parent = _str(cur.get("parent"))
            cur = layer_by_id.get(parent) if parent else None
            if parent and cur is None:
                depth = -1
                break
            if cur is not None:
                depth += 1
        if depth >= 0:
            layer_depth[lid] = depth
            if depth > sw.SW_MAX_LAYER_DEPTH:
                add("story_web_budget_exceeded", (f"story_web.layers[{layer_index[lid]}]",),
                    f"叙事层嵌套深度 {depth} 超过 {sw.SW_MAX_LAYER_DEPTH}")

    # ── 2. 节点、因果 DAG、无孤岛、终章汇聚 ────────────────────────────────
    node_items = web.get("nodes")
    nodes = _dicts(node_items)
    if not isinstance(node_items, list):
        add("story_web_node_invalid", ("story_web.nodes",), "nodes 必须是数组")
    node_by_id: dict[str, dict] = {}
    node_index: dict[str, int] = {}
    for index, node in enumerate(nodes):
        nid = node.get("id")
        if not isinstance(nid, str) or not nid:
            add("story_web_node_invalid", (f"story_web.nodes[{index}].id",), "节点缺少非空 id")
            continue
        if nid in node_by_id:
            add("story_web_node_invalid", (f"story_web.nodes[{index}].id",), f"节点 id 重复：{nid}")
            continue
        node_by_id[nid] = node
        node_index[nid] = index
    if not nodes:
        add("story_web_node_invalid", ("story_web.nodes",), "至少需要一个叙事因果节点")
    layer_node_count: dict[str, int] = {lid: 0 for lid in layer_by_id}
    edges: set[tuple[str, str]] = set()
    for node in nodes:
        nid = node.get("id")
        if not isinstance(nid, str) or nid not in node_by_id:
            continue
        index = node_index[nid]
        chapter = node.get("chapter")
        if not (_int(chapter) and 1 <= chapter <= last):
            add("story_web_node_invalid", (f"story_web.nodes[{index}].chapter",),
                f"节点 {nid} 的 chapter 必须在 1..{last}")
        layer_id = node.get("layer")
        layer = layer_by_id.get(layer_id) if isinstance(layer_id, str) else None
        if layer is None:
            add("story_web_node_invalid", (f"story_web.nodes[{index}].layer",),
                f"节点 {nid} 引用了不存在的叙事层 {layer_id!r}")
        else:
            layer_node_count[str(layer_id)] += 1
            start, end = layer.get("start_chapter"), layer.get("end_chapter")
            if _int(chapter) and _int(start) and _int(end) and not (start <= chapter <= end):
                add("story_web_node_invalid", (f"story_web.nodes[{index}]",),
                    f"节点 {nid} 第{chapter}章不在所属层 {layer_id} [{start},{end}] 内")
        if node.get("kind") not in ("setup", "turn", "reveal", "payoff", "echo",
                                    "reversal", "finale"):
            add("story_web_node_invalid", (f"story_web.nodes[{index}].kind",),
                f"节点 {nid} 的 kind 非法：{node.get('kind')!r}")
        causes = node.get("causes")
        if not isinstance(causes, list):
            add("story_web_node_invalid", (f"story_web.nodes[{index}].causes",),
                f"节点 {nid} 的 causes 必须是数组")
            causes = []
        if len(causes) > 12:
            add("story_web_budget_exceeded", (f"story_web.nodes[{index}].causes",),
                f"节点 {nid} 的 causes 超过 12")
        if len(causes) != len(set(str(c) for c in causes)):
            add("story_web_node_invalid", (f"story_web.nodes[{index}].causes",),
                f"节点 {nid} 的 causes 有重复引用")
        for cause_id in causes:
            if not isinstance(cause_id, str) or cause_id not in node_by_id:
                add("story_web_node_invalid", (f"story_web.nodes[{index}].causes",),
                    f"节点 {nid} 引用了不存在的原因节点 {cause_id!r}")
                continue
            if cause_id == nid:
                add("story_web_causal_cycle", (f"story_web.nodes[{index}].causes",),
                    f"节点 {nid} 不能以自己为原因")
                continue
            cause = node_by_id[cause_id]
            if _int(chapter) and _int(cause.get("chapter")) and cause["chapter"] > chapter:
                add("story_web_causal_time_inversion", (f"story_web.nodes[{index}].causes",),
                    f"节点 {nid}（第{chapter}章）不能由更晚的第{cause['chapter']}章节点 "
                    f"{cause_id} 直接因果驱动；时间倒流必须走 closure 授权回边")
            edges.add((cause_id, nid))
    # Kahn 无环
    indeg: dict[str, int] = {nid: 0 for nid in node_by_id}
    out_adj: dict[str, list[str]] = {nid: [] for nid in node_by_id}
    for cause_id, effect_id in edges:
        if cause_id in indeg and effect_id in indeg:
            indeg[effect_id] += 1
            out_adj[cause_id].append(effect_id)
    queue = [nid for nid, deg in indeg.items() if deg == 0]
    visited: list[str] = []
    while queue:
        cur = queue.pop()
        visited.append(cur)
        for nxt in out_adj.get(cur, []):
            indeg[nxt] -= 1
            if indeg[nxt] == 0:
                queue.append(nxt)
    if len(visited) != len(node_by_id):
        residual = sorted(nid for nid, deg in indeg.items() if deg > 0)
        add("story_web_causal_cycle", ("story_web.nodes",),
            "因果节点存在未授权环，涉及：" + "、".join(residual[:8]))
    # 跨层桥接
    layer_pairs: set[frozenset[str]] = set()
    for cause_id, effect_id in edges:
        a, b = node_by_id.get(cause_id), node_by_id.get(effect_id)
        la = a.get("layer") if a else None
        lb = b.get("layer") if b else None
        if isinstance(la, str) and isinstance(lb, str) and la != lb:
            layer_pairs.add(frozenset((la, lb)))
    for lid, layer in layer_by_id.items():
        parent = _str(layer.get("parent"))
        if layer_node_count.get(lid, 0) == 0:
            add("story_web_layer_disconnected", (f"story_web.layers[{layer_index[lid]}]",),
                f"叙事层 {lid} 没有任何叙事节点，是空层")
        elif parent and frozenset((lid, parent)) not in layer_pairs:
            add("story_web_layer_disconnected", (f"story_web.layers[{layer_index[lid]}]",),
                f"叙事层 {lid} 与父层 {parent} 之间没有直接因果/桥接边，是漂浮支线")
    # 每卷至少一个承重节点
    for volume in volumes:
        start, end = volume.get("start"), volume.get("end")
        if not any(_int(n.get("chapter")) and start <= n["chapter"] <= end for n in nodes):
            add("story_web_volume_uncovered", ("story_web.nodes",),
                f"第{start}–{end}章这一卷没有任何承重节点")

    # ── 3. 秘密、线索 fairness ──────────────────────────────────────────────
    secret_items = web.get("secrets")
    secrets = _dicts(secret_items)
    if not isinstance(secret_items, list):
        add("story_web_secret_reveal_invalid", ("story_web.secrets",), "secrets 必须是数组")
    secret_by_id: dict[str, dict] = {}
    secret_index: dict[str, int] = {}
    for index, secret in enumerate(secrets):
        sid = secret.get("id")
        if not isinstance(sid, str) or not sid:
            add("story_web_secret_reveal_invalid", (f"story_web.secrets[{index}].id",),
                "秘密缺少非空 id")
            continue
        if sid in secret_by_id:
            add("story_web_secret_reveal_invalid", (f"story_web.secrets[{index}].id",),
                f"秘密 id 重复：{sid}")
            continue
        secret_by_id[sid] = secret
        secret_index[sid] = index
    clue_items = web.get("clues")
    clues = _dicts(clue_items)
    if not isinstance(clue_items, list):
        add("story_web_clue_invalid", ("story_web.clues",), "clues 必须是数组")
    clue_by_id: dict[str, dict] = {}
    clue_index: dict[str, int] = {}
    for index, clue in enumerate(clues):
        cid = clue.get("id")
        if not isinstance(cid, str) or not cid:
            add("story_web_clue_invalid", (f"story_web.clues[{index}].id",), "线索缺少非空 id")
            continue
        if cid in clue_by_id:
            add("story_web_clue_invalid", (f"story_web.clues[{index}].id",),
                f"线索 id 重复：{cid}")
            continue
        clue_by_id[cid] = clue
        clue_index[cid] = index
        sid = clue.get("secret")
        if not isinstance(sid, str) or sid not in secret_by_id:
            add("story_web_clue_invalid", (f"story_web.clues[{index}].secret",),
                f"线索 {cid} 指向不存在的秘密 {sid!r}")
            continue
        if cid not in (secret_by_id[sid].get("clue_ids") or []):
            add("story_web_clue_invalid", (f"story_web.clues[{index}]",),
                f"线索 {cid} 未被秘密 {sid}.clue_ids 登记（孤儿线索）")
    reference_clues = set()
    tier_clue_min = 3 if complexity == "maximal" else 2
    for sid, secret in secret_by_id.items():
        index = secret_index[sid]
        reveal_chapter = secret.get("reveal_chapter")
        reveal_node = secret.get("reveal_node")
        node = node_by_id.get(reveal_node) if isinstance(reveal_node, str) else None
        if not (_int(reveal_chapter) and 1 <= reveal_chapter <= last):
            add("story_web_secret_reveal_invalid", (f"story_web.secrets[{index}].reveal_chapter",),
                f"秘密 {sid} 的 reveal_chapter 必须在 1..{last}")
            reveal_chapter = last + 1
        if node is None:
            add("story_web_secret_reveal_invalid", (f"story_web.secrets[{index}].reveal_node",),
                f"秘密 {sid} 的揭示节点 {reveal_node!r} 不存在")
        else:
            # 揭示节点必须落在 reveal_chapter 的承重推进节点上；真实模型会把终章揭晓标成
            # finale、把中段揭晓标成 reversal/turn/payoff。这些都在正确章的因果主链上，
            # 再强制 kind 字面等于 reveal 只会逼模型造同章双高潮节点。仅拒绝 setup/echo。
            if node.get("kind") not in ("reveal", "finale", "reversal", "payoff", "turn"):
                add("story_web_secret_reveal_invalid", (f"story_web.secrets[{index}].reveal_node",),
                    f"秘密 {sid} 的揭示节点 {reveal_node} 的 kind 不能是 {node.get('kind')!r}；"
                    "必须是同章承重节点（推荐 reveal；终章 finale、反转/兑现/转折也可，setup/echo 不可）")
            if node.get("chapter") != reveal_chapter:
                add("story_web_secret_reveal_invalid", (f"story_web.secrets[{index}].reveal_node",),
                    f"秘密 {sid} 揭示章第{reveal_chapter}章与 reveal_node {reveal_node} "
                    f"所在第{node.get('chapter')}章不一致")
        truth, false_belief = _str(secret.get("truth")), _str(secret.get("false_belief"))
        if not truth or not false_belief or truth == false_belief:
            add("story_web_secret_reveal_invalid", (f"story_web.secrets[{index}]",),
                f"秘密 {sid} 必须区分 truth 与 false_belief，且两者非空且不同")
        holders = secret.get("truth_holders")
        if not isinstance(holders, list):
            add("story_web_secret_reveal_invalid", (f"story_web.secrets[{index}].truth_holders",),
                f"秘密 {sid}.truth_holders 必须是数组")
            holders = []
        if len(holders) != len(set(str(h) for h in holders)):
            add("story_web_secret_reveal_invalid", (f"story_web.secrets[{index}].truth_holders",),
                f"秘密 {sid}.truth_holders 有重复人物")
        for holder in holders:
            if not isinstance(holder, str) or holder not in characters:
                add("story_web_secret_reveal_invalid",
                    (f"story_web.secrets[{index}].truth_holders",),
                    f"秘密 {sid}.truth_holders 引用了不存在的角色 {holder!r}")
        clue_ids = secret.get("clue_ids")
        if not isinstance(clue_ids, list):
            add("story_web_clue_missing", (f"story_web.secrets[{index}].clue_ids",),
                f"秘密 {sid}.clue_ids 必须是数组")
            clue_ids = []
        if len(clue_ids) != len(set(str(c) for c in clue_ids)):
            add("story_web_clue_invalid", (f"story_web.secrets[{index}].clue_ids",),
                f"秘密 {sid}.clue_ids 有重复引用")
        valid_chapters: list[int] = []
        for cid in clue_ids:
            if not isinstance(cid, str) or cid not in clue_by_id:
                add("story_web_clue_missing", (f"story_web.secrets[{index}].clue_ids",),
                    f"秘密 {sid} 引用了不存在的线索 {cid!r}")
                continue
            reference_clues.add(cid)
            clue = clue_by_id[cid]
            ci = clue_index[cid]
            if clue.get("secret") != sid:
                add("story_web_clue_invalid", (f"story_web.clues[{ci}].secret",),
                    f"线索 {cid} 自称属于 {clue.get('secret')!r}，但被秘密 {sid} 引用")
                continue
            c_chapter = clue.get("chapter")
            if not (_int(c_chapter) and 1 <= c_chapter <= last):
                add("story_web_clue_invalid", (f"story_web.clues[{ci}].chapter",),
                    f"线索 {cid} 的 chapter 必须在 1..{last}")
                continue
            if c_chapter >= reveal_chapter:
                add("story_web_clue_after_reveal", (f"story_web.clues[{ci}].chapter",),
                    f"线索 {cid} 在第{c_chapter}章，必须在秘密 {sid} 第{reveal_chapter}章揭示前出现")
            else:
                valid_chapters.append(c_chapter)
            quote = _str(clue.get("quote"))
            if not quote:
                add("story_web_clue_invalid", (f"story_web.clues[{ci}].quote",),
                    f"线索 {cid} 缺少正文可查的 quote")
            elif quote not in timeline_text.get(c_chapter, ""):
                add("story_web_clue_quote_missing", (f"story_web.clues[{ci}].quote",),
                    f"线索 {cid} 的 quote「{quote[:24]}」未出现在第{c_chapter}章 timeline.event 中")
            if not _str(clue.get("surface")):
                add("story_web_clue_invalid", (f"story_web.clues[{ci}].surface",),
                    f"线索 {cid} 缺少读者可见 surface")
        if len(set(valid_chapters)) < tier_clue_min:
            add("story_web_clue_missing", (f"story_web.secrets[{index}].clue_ids",),
                f"秘密 {sid} 需要至少 {tier_clue_min} 条线索且分布在至少 {tier_clue_min} 个不同章，"
                f"当前有效章为 {sorted(set(valid_chapters))}")
        if not any(chapter <= first_end for chapter in valid_chapters):
            add("story_web_opening_clue_missing", (f"story_web.secrets[{index}].clue_ids",),
                f"秘密 {sid} 没有任何线索落在开卷（≤第{first_end}章）；开头的细节必须能在后文回答")
    for cid, clue in clue_by_id.items():
        if cid not in reference_clues:
            add("story_web_clue_invalid", (f"story_web.clues[{clue_index[cid]}]",),
                f"线索 {cid} 没有被任何秘密的 clue_ids 引用（孤儿线索）")

    # ── 4. 知情边界与线索被看见 ─────────────────────────────────────────────
    knowledge_items = web.get("knowledge")
    knowledges = _dicts(knowledge_items)
    if not isinstance(knowledge_items, list):
        add("story_web_knowledge_boundary", ("story_web.knowledge",), "knowledge 必须是数组")
    seen_g: set[str] = set()
    reader_confirms: dict[str, list[int]] = {}
    reader_surfaces: set[str] = set()
    char_grants: dict[str, list[tuple[str, str, int]]] = {}
    for index, grant in enumerate(knowledges):
        gid = grant.get("id")
        if not isinstance(gid, str) or not gid or gid in seen_g:
            add("story_web_knowledge_boundary", (f"story_web.knowledge[{index}].id",),
                f"知情授予 id 缺失或重复：{gid!r}")
        else:
            seen_g.add(gid)
        sid = grant.get("secret")
        secret = secret_by_id.get(sid) if isinstance(sid, str) else None
        if secret is None:
            add("story_web_knowledge_boundary", (f"story_web.knowledge[{index}].secret",),
                f"知情授予引用了不存在的秘密 {sid!r}")
            continue
        holder = grant.get("holder")
        if not isinstance(holder, str) or (holder != "reader" and holder not in characters):
            add("story_web_knowledge_boundary", (f"story_web.knowledge[{index}].holder",),
                f"知情授予的 holder 必须是 reader 或已登记角色，当前 {holder!r}")
            continue
        kind = grant.get("kind")
        chapter = grant.get("chapter")
        if kind not in ("suspects", "misled", "knows", "confirms"):
            add("story_web_knowledge_boundary", (f"story_web.knowledge[{index}].kind",),
                f"知情授予的 kind 非法：{kind!r}")
            continue
        if not (_int(chapter) and 1 <= chapter <= last):
            add("story_web_knowledge_boundary", (f"story_web.knowledge[{index}].chapter",),
                f"知情授予的 chapter 必须在 1..{last}")
            continue
        reveal_chapter = secret.get("reveal_chapter")
        if not _int(reveal_chapter):
            continue
        via = _str(grant.get("via_clue"))
        clue = clue_by_id.get(via) if via else None
        if via:
            if clue is None or clue.get("secret") != sid:
                add("story_web_knowledge_boundary", (f"story_web.knowledge[{index}].via_clue",),
                    f"知情授予的 via_clue {via!r} 不存在或不属于秘密 {sid}")
                continue
            if _int(clue.get("chapter")) and chapter < clue["chapter"]:
                add("story_web_knowledge_boundary", (f"story_web.knowledge[{index}].chapter",),
                    f"知情授予发生在第{chapter}章，早于所依据线索 {via} 的第{clue['chapter']}章")
                continue
        if holder == "reader":
            if kind in ("knows", "confirms"):
                if chapter < reveal_chapter:
                    add("story_web_knowledge_boundary", (f"story_web.knowledge[{index}]",),
                        f"读者在第{chapter}章提前知道/确认秘密 {sid}（应在第{reveal_chapter}章揭示）")
                else:
                    reader_confirms.setdefault(sid, []).append(chapter)
            else:
                if chapter >= reveal_chapter:
                    add("story_web_knowledge_boundary", (f"story_web.knowledge[{index}]",),
                        f"读者对秘密 {sid} 的{kind}必须在揭示前（<{reveal_chapter}章）")
                if clue is None:
                    add("story_web_knowledge_boundary", (f"story_web.knowledge[{index}].via_clue",),
                        f"读者{kind}秘密 {sid} 必须绑定具体 via_clue（不能凭空猜中）")
                else:
                    reader_surfaces.add(via)
        else:
            if kind in ("suspects", "misled") and via and clue is None:
                add("story_web_knowledge_boundary", (f"story_web.knowledge[{index}].via_clue",),
                    f"角色 {holder} 的{kind}所引用线索无效")
            if kind in ("knows", "confirms"):
                holders = secret.get("truth_holders") or []
                if holder not in holders:
                    add("story_web_knowledge_boundary", (f"story_web.knowledge[{index}].holder",),
                        f"角色 {holder} 在第{chapter}章知道秘密 {sid}，但不在 truth_holders 中"
                        f"（未授权的提前获知）")
                char_grants.setdefault(sid, []).append((holder, kind, chapter))
            elif not via:
                add("story_web_knowledge_boundary", (f"story_web.knowledge[{index}].via_clue",),
                    f"角色 {holder} 对秘密 {sid} 的{kind}应绑定 via_clue")
    for sid, secret in secret_by_id.items():
        if sid not in reader_confirms:
            add("story_web_knowledge_boundary", ("story_web.knowledge",),
                f"秘密 {sid} 缺少读者在揭示章（第{secret.get('reveal_chapter')}章）的 confirms 授予")
        else:
            if int(secret.get("reveal_chapter") or 0) not in reader_confirms[sid]:
                add("story_web_knowledge_boundary", ("story_web.knowledge",),
                    f"秘密 {sid} 的读者 confirms 不在其揭示章第{secret.get('reveal_chapter')}章")
        for holder in secret.get("truth_holders") or []:
            grants = [g for g in char_grants.get(sid, []) if g[0] == holder]
            if not grants:
                add("story_web_knowledge_boundary", ("story_web.knowledge",),
                    f"truth_holders 中的角色 {holder} 缺少 knows/confirms 授予（秘密 {sid}）")
            elif not any(g[2] <= int(secret.get("reveal_chapter") or 0) for g in grants):
                add("story_web_knowledge_boundary", ("story_web.knowledge",),
                    f"truth_holders 中的角色 {holder} 的获知晚于秘密 {sid} 的揭示章")
        for cid in secret.get("clue_ids") or []:
            if cid in clue_by_id and cid not in reader_surfaces:
                add("story_web_clue_unnoticed", ("story_web.knowledge",),
                    f"线索 {cid} 没有对应的读者 suspects/misled 授予：线索出现了但读者从未看见")

    # ── 5. 承诺/伏笔兑现（plan.threads 全覆盖）───────────────────────────────
    promise_items = web.get("promises")
    promises = _dicts(promise_items)
    if not isinstance(promise_items, list):
        add("story_web_promise_unclosed", ("story_web.promises",), "promises 必须是数组")
    promise_by_id: dict[str, dict] = {}
    promised_threads: dict[int, list[int]] = {}
    for index, promise in enumerate(promises):
        pid = promise.get("id")
        if not isinstance(pid, str) or not pid or pid in promise_by_id:
            add("story_web_promise_unclosed", (f"story_web.promises[{index}].id",),
                f"承诺 id 缺失或重复：{pid!r}")
            continue
        promise_by_id[pid] = promise
        opened, closes = promise.get("opened_chapter"), promise.get("closes_chapter")
        if not (_int(opened) and 1 <= opened <= last):
            add("story_web_promise_unclosed", (f"story_web.promises[{index}].opened_chapter",),
                f"承诺 {pid} 的 opened_chapter 不在 1..{last}")
        if not (_int(closes) and 1 <= closes <= last):
            add("story_web_promise_unclosed", (f"story_web.promises[{index}].closes_chapter",),
                f"承诺 {pid} 的 closes_chapter 不在 1..{last}")
            continues = True
        else:
            continues = False
            if _int(opened) and closes < opened:
                add("story_web_promise_unclosed", (f"story_web.promises[{index}]",),
                    f"承诺 {pid} 在第{closes}章就兑现，早于第{opened}章开启")
        node = node_by_id.get(promise.get("payoff_node"))
        if node is None:
            add("story_web_promise_unclosed", (f"story_web.promises[{index}].payoff_node",),
                f"承诺 {pid} 的 payoff_node {promise.get('payoff_node')!r} 不存在")
        else:
            # 与揭示节点同一口径：落在 closes_chapter 的承重推进节点即可，推荐 payoff；
            # 真实模型常把兑现点标成 turn/reversal/finale/reveal。仅拒绝 setup/echo。
            if node.get("kind") not in ("payoff", "finale", "reveal", "reversal", "turn"):
                add("story_web_promise_unclosed", (f"story_web.promises[{index}].payoff_node",),
                    f"承诺 {pid} 的兑现节点 {promise.get('payoff_node')} 的 kind 不能是 {node.get('kind')!r}；"
                    "必须是同章承重节点（推荐 payoff；终章 finale、反转/揭示/转折也可，setup/echo 不可）")
            if not continues and node.get("chapter") != closes:
                add("story_web_promise_unclosed", (f"story_web.promises[{index}].payoff_node",),
                    f"承诺 {pid} 的兑现节点在第{node.get('chapter')}章，与 closes_chapter={closes} 不一致")
        thread = promise.get("thread")
        if thread is not None:
            if not (isinstance(thread, int) and not isinstance(thread, bool)
                    and 1 <= thread <= len(threads)):
                add("story_web_promise_unclosed", (f"story_web.promises[{index}].thread",),
                    f"承诺 {pid} 的 thread={thread!r} 不是有效 plan.threads 序号（1..{len(threads)}）")
            else:
                promised_threads.setdefault(thread, []).append(index)
                thread_item = threads[thread - 1]
                if not continues and closes != thread_item.get("resolve"):
                    add("story_web_promise_unclosed", (f"story_web.promises[{index}]",),
                        f"承诺 {pid} 绑定第{thread}条伏笔，但其 closes_chapter={closes} "
                        f"不等于 thread.resolve={thread_item.get('resolve')}")
    for number, thread in enumerate(threads, 1):
        if number not in promised_threads:
            add("story_web_promise_unclosed", ("story_web.promises",),
                f"第{number}条伏笔（{thread.get('question', '')[:18]}）没有对应的叙事承诺；"
                "每条线程都必须在 closes_chapter=resolve 兑现")
        if _int(thread.get("resolve")) and last and thread["resolve"] > last:
            add("story_web_promise_unclosed", ("threads",),
                f"第{number}条伏笔的 resolve 超出全书末章")

    # ── 6. 关系弧：与 plan.relationships 检查点对齐，情感/关系债必须落地 ───────
    bond_items = web.get("bonds")
    bonds = _dicts(bond_items)
    if not isinstance(bond_items, list):
        add("story_web_bond_invalid", ("story_web.bonds",), "bonds 必须是数组")
    bond_by_id: dict[str, dict] = {}
    for index, bond in enumerate(bonds):
        bid = bond.get("id")
        if not isinstance(bid, str) or not bid or bid in bond_by_id:
            add("story_web_bond_invalid", (f"story_web.bonds[{index}].id",),
                f"关系弧 id 缺失或重复：{bid!r}")
            continue
        bond_by_id[bid] = bond
        pair_raw = bond.get("pair")
        pair = tuple(str(x) for x in pair_raw) if isinstance(pair_raw, list) else ()
        if len(pair) != 2 or pair[0] == pair[1] or any(name not in characters for name in pair):
            add("story_web_bond_invalid", (f"story_web.bonds[{index}].pair",),
                f"关系弧 {bid} 的 pair 必须是两位已登记的不同人物，当前 {pair_raw!r}")
            continue
        key = frozenset(pair)
        if key not in rel_chapters:
            add("story_web_bond_invalid", (f"story_web.bonds[{index}].pair",),
                f"关系弧 {bid} 的 {pair[0]}×{pair[1]} 未出现在 plan.relationships 中（两套数据不一致）")
            continue
        checkpoints = rel_chapters[key]
        turns = _dicts(bond.get("turning_points"))
        if not turns:
            add("story_web_bond_invalid", (f"story_web.bonds[{index}].turning_points",),
                f"关系弧 {bid} 没有任何 turning_points；关系必须在选择与代价中改变")
        chapters = [t.get("chapter") for t in turns]
        if any(not _int(c) for c in chapters) or chapters != sorted(set(chapters)):
            add("story_web_bond_invalid", (f"story_web.bonds[{index}].turning_points",),
                f"关系弧 {bid} 的 turning_points 章号必须严格递增且不重复")
        else:
            missing = [c for c in chapters if c not in checkpoints]
            if missing:
                add("story_web_bond_invalid", (f"story_web.bonds[{index}].turning_points",),
                    f"关系弧 {bid} 的转折章号 {missing} 不在 plan.relationships 对应检查点章号 "
                    f"{checkpoints} 中（两套数据不一致）")
        payoff_chapter = bond.get("payoff_chapter")
        floor = max([c for c in checkpoints if _int(c)] + [c for c in chapters if _int(c)] or [0])
        if not (_int(payoff_chapter) and 1 <= payoff_chapter <= last):
            add("story_web_bond_invalid", (f"story_web.bonds[{index}].payoff_chapter",),
                f"关系弧 {bid} 的 payoff_chapter 必须在 1..{last}")
        elif payoff_chapter < floor:
            add("story_web_bond_invalid", (f"story_web.bonds[{index}].payoff_chapter",),
                f"关系弧 {bid} 在第{payoff_chapter}章落点，早于关系最后转折/检查点第{floor}章")
        if not _str(bond.get("final_state")):
            add("story_web_bond_invalid", (f"story_web.bonds[{index}].final_state",),
                f"关系弧 {bid} 缺少 final_state")

    # ── 7. 母题变奏：开卷可见、结尾换义、终章回响 ──────────────────────────
    motif_items = web.get("motifs")
    motifs = _dicts(motif_items)
    if not isinstance(motif_items, list):
        add("story_web_motif_invalid", ("story_web.motifs",), "motifs 必须是数组")
    motif_by_id: dict[str, dict] = {}
    for index, motif in enumerate(motifs):
        mid = motif.get("id")
        if not isinstance(mid, str) or not mid or mid in motif_by_id:
            add("story_web_motif_invalid", (f"story_web.motifs[{index}].id",),
                f"母题 id 缺失或重复：{mid!r}")
            continue
        motif_by_id[mid] = motif
        plant = motif.get("plant_chapters")
        plants = [c for c in plant if _int(c)] if isinstance(plant, list) else []
        if not isinstance(plant, list) or len(plants) != len(plant) or not plants:
            add("story_web_motif_invalid", (f"story_web.motifs[{index}].plant_chapters",),
                f"母题 {mid} 的 plant_chapters 必须是非空整数数组")
            continue
        if plants != sorted(set(plants)):
            add("story_web_motif_invalid", (f"story_web.motifs[{index}].plant_chapters",),
                f"母题 {mid} 的 plant_chapters 必须严格递增且不重复")
        turns = _dicts(motif.get("turns"))
        if not turns:
            add("story_web_motif_invalid", (f"story_web.motifs[{index}].turns",),
                f"母题 {mid} 没有任何变奏 turns；反复出现必须产生新含义")
        turn_chapters = [t.get("chapter") for t in turns]
        if any(not _int(c) for c in turn_chapters) or turn_chapters != sorted(set(turn_chapters)):
            add("story_web_motif_invalid", (f"story_web.motifs[{index}].turns",),
                f"母题 {mid} 的 turns 章号必须严格递增且不重复")
        payoff_chapter = motif.get("payoff_chapter")
        if not (_int(payoff_chapter) and 1 <= payoff_chapter <= last):
            add("story_web_motif_invalid", (f"story_web.motifs[{index}].payoff_chapter",),
                f"母题 {mid} 的 payoff_chapter 必须在 1..{last}")
            continue
        all_chapters = plants + [c for c in turn_chapters if _int(c)]
        if any(not 1 <= c < payoff_chapter for c in all_chapters):
            add("story_web_motif_invalid", (f"story_web.motifs[{index}]",),
                f"母题 {mid} 的埋设/变奏章必须都在 payoff 第{payoff_chapter}章之前")
        if turn_chapters and any(_int(c) for c in turn_chapters) and plants and max(plants) >= min(
                [c for c in turn_chapters if _int(c)]):
            add("story_web_motif_invalid", (f"story_web.motifs[{index}]",),
                f"母题 {mid} 的 turns 应晚于全部 plant_chapters")
        if not any(c <= first_end for c in plants):
            add("story_web_opening_motif_missing", (f"story_web.motifs[{index}].plant_chapters",),
                f"母题 {mid} 没有在开卷（≤第{first_end}章）埋设；结尾回响的意象必须在开头先被看见")
        if not _str(motif.get("final_meaning")):
            add("story_web_motif_invalid", (f"story_web.motifs[{index}].final_meaning",),
                f"母题 {mid} 缺少 final_meaning（结尾被重新赋予的意义）")
        for turn in turns:
            if not _str(turn.get("meaning_shift")):
                add("story_web_motif_invalid", (f"story_web.motifs[{index}].turns",),
                    f"母题 {mid} 的每次变奏必须给出 meaning_shift")
                break

    # ── 8. 结局：终章汇聚、最后意象、母题回响、无未来义务 ─────────────────────
    ending = web.get("ending")
    ending = ending if isinstance(ending, dict) else {}
    if not isinstance(web.get("ending"), dict):
        add("story_web_ending_invalid", ("story_web.ending",), "ending 必须是对象")
    final_node_id = ending.get("final_node")
    final_node = node_by_id.get(final_node_id) if isinstance(final_node_id, str) else None
    cutoff = ending.get("cutoff_chapter")
    if last <= 0:
        add("story_web_ending_invalid", ("volumes",), "缺少有效全书末章，无法检验结局")
    if not (_int(cutoff) and cutoff == last):
        add("story_web_ending_invalid", ("story_web.ending.cutoff_chapter",),
            f"ending.cutoff_chapter={cutoff!r} 必须等于全书末章 {last}")
    if final_node is None:
        add("story_web_ending_invalid", ("story_web.ending.final_node",),
            f"ending.final_node={final_node_id!r} 不存在")
    else:
        if final_node.get("kind") != "finale":
            add("story_web_ending_invalid", ("story_web.ending.final_node",),
                f"终章节点 {final_node_id} 的 kind 必须是 finale")
        if final_node.get("chapter") != last:
            add("story_web_ending_invalid", ("story_web.ending.final_node",),
                f"终章节点 {final_node_id} 必须在全书末章第{last}章，当前第{final_node.get('chapter')}章")
    final_motif_id = ending.get("final_motif")
    final_motif = motif_by_id.get(final_motif_id) if isinstance(final_motif_id, str) else None
    if final_motif is None:
        add("story_web_ending_invalid", ("story_web.ending.final_motif",),
            f"ending.final_motif={final_motif_id!r} 不存在")
    elif final_motif.get("payoff_chapter") != last:
        add("story_web_ending_invalid", ("story_web.ending.final_motif",),
            f"结局母题 {final_motif_id} 的 payoff_chapter 必须落在终章第{last}章，"
            f"当前第{final_motif.get('payoff_chapter')}章")
    if not _str(ending.get("final_image")):
        add("story_web_ending_invalid", ("story_web.ending.final_image",),
            "ending.final_image 不能为空；结尾需要一个可被看见的最后画面")
    # 所有节点都能沿因果到达终章节点（无断头支线/无未回收节点）
    if final_node is not None and isinstance(final_node_id, str) and final_node_id in node_by_id:
        reverse_adj: dict[str, list[str]] = {nid: [] for nid in node_by_id}
        for cause_id, effect_id in edges:
            if cause_id in reverse_adj and effect_id in reverse_adj:
                reverse_adj[effect_id].append(cause_id)
        can_reach: set[str] = set()
        stack = [final_node_id]
        while stack:
            cur = stack.pop()
            if cur in can_reach:
                continue
            can_reach.add(cur)
            stack.extend(reverse_adj.get(cur, []))
        for nid in node_by_id:
            if nid not in can_reach:
                add("story_web_node_orphan", (f"story_web.nodes[{node_index[nid]}]",),
                    f"节点 {nid} 无法沿因果链到达终章节点 {final_node_id}（断头支线/未收束）")
        orphan_finale = [nid for nid, node in node_by_id.items()
                         if node.get("kind") == "finale" and nid != final_node_id]
        if orphan_finale:
            add("story_web_ending_invalid", ("story_web.nodes",),
                f"存在多个 finale 节点：{orphan_finale[:4]}；只能有一个终章汇聚点 {final_node_id}")

    # ── 9. 复杂度最低织网要求（只对显式 universal 蓝图；不是文学评分）────────
    devices = web.get("devices")
    device_list = [d for d in devices if isinstance(d, str)] if isinstance(devices, list) else []
    if not isinstance(devices, list):
        add("story_web_complexity_unmet", ("story_web.devices",), "devices 必须是数组")
    elif len(set(device_list)) != len(device_list):
        add("story_web_complexity_unmet", ("story_web.devices",), "devices 有重复装置")
    allowed_devices = set(__import__("typing").get_args(sw.StoryDevice))
    unknown = [d for d in device_list if d not in allowed_devices]
    if unknown:
        add("story_web_alignment_violation", ("story_web.devices",),
            f"未知叙事装置：{unknown[:6]}")
    nested_layers = sum(1 for layer in layers if _str(layer.get("parent")))
    bond_required = 0
    if relations:
        bond_required = min(len(relations), {
            "standard": 1, "intricate": 2, "maximal": 3,
        }[complexity])
    minimums = {
        "standard": {"devices": 1, "nested": 0, "nodes": 4, "secrets": 1,
                     "promises": 2, "motifs": 1},
        "intricate": {"devices": 2, "nested": 1, "nodes": 6, "secrets": 2,
                      "promises": 3, "motifs": 1},
        "maximal": {"devices": 3, "nested": 2, "nodes": 8, "secrets": 3,
                    "promises": 5, "motifs": 2},
    }[complexity]
    actuals = {
        "devices": len(set(device_list)), "nested": nested_layers, "nodes": len(nodes),
        "secrets": len(secrets), "promises": len(promises), "motifs": len(motifs),
    }
    for key, need in minimums.items():
        if actuals[key] < need:
            add("story_web_complexity_unmet", ("story_web",),
                f"complexity={complexity} 要求至少 {need} 个 {key}，当前 {actuals[key]}")
    if len(bonds) < bond_required:
        add("story_web_complexity_unmet", ("story_web.bonds",),
            f"complexity={complexity} 要求至少 {bond_required} 条关系弧落地，当前 {len(bonds)}")

    # ── 10. 时间循环装置：必须显式接 closure v2 time profile ─────────────────
    temporal = sw.temporal_loop_required(web)
    if require_temporal_closure and temporal:
        closure = plan.get("closure")
        if not isinstance(closure, dict):
            add("story_web_temporal_closure_required", ("closure",),
                "story_web.devices 声明了 time_loop/nested_temporal_loop，但缺少 closure v2")
        elif closure.get("profile") != "time":
            add("story_web_temporal_closure_required", ("closure.profile",),
                "声明机械时间循环时 closure.profile 必须为 time")
        else:
            from app.outline_qa import closure_consistency as cc
            closure_result = cc.closure_gate(plan)
            if closure_result.status != "pass":
                codes = [item.code for item in closure_result.violations[:5]]
                add("story_web_temporal_closure_blocked", ("closure",),
                    f"时间循环 closure 门禁未通过（{closure_result.status}）：{codes}")
    _ = edges  # 保留给统计/调试

    checks = {key: {"ok": True, "n": 0} for key in STORY_WEB_CHECK_KEYS}
    counts = {
        "alignment": len(web), "layers": len(layers), "causality": len(nodes),
        "secrets": len(secrets), "clues": len(clues), "knowledge": len(knowledges),
        "promises": len(promises), "bonds": len(bonds), "motifs": len(motifs),
        "ending": len(ending), "complexity": len(device_list), "temporal": 1 if temporal else 0,
    }
    for key in STORY_WEB_CHECK_KEYS:
        checks[key]["n"] = counts[key]
    for violation in violations:
        group = _GROUP_BY_CODE.get(violation.code, "alignment")
        checks[group]["ok"] = False
    stats = {
        "story_web_present": True, "complexity": complexity, "devices": sorted(set(device_list)),
        "layers": len(layers), "nested_layers": nested_layers, "nodes": len(nodes),
        "secrets": len(secrets), "clues": len(clues), "knowledge": len(knowledges),
        "promises": len(promises), "bonds": len(bonds), "motifs": len(motifs),
        "temporal_loop_required": temporal, "clue_min_per_secret": tier_clue_min,
        "min_bonds": bond_required,
    }
    return _finish(plan_hash, violations, checks, stats)


def _finish(plan_hash: str, violations: list[StoryWebViolation], checks: dict, stats: dict) -> StoryWebGateResult:
    if violations:
        status = "block"
    else:
        status = "pass"
    if not checks:
        checks = {key: {"ok": True, "n": 0} for key in STORY_WEB_CHECK_KEYS}
    return StoryWebGateResult(
        status=status, violations=tuple(violations), checks=checks, stats=stats,
        plan_hash=plan_hash, semantic="not_run",
    )

"""角色名归一化（保留层 `app/style/character_names.py`）：伪角色过滤 +
分词截断/过度切分的语料自证归并。

2027-01-01 旧文风蒸馏引擎彻底删除时收缩：旧引擎的索引/去重三段
（`_normalize_character_name` / `_dedup_character_voices` /
`_build_character_name_index`，原第 4–6 节）随 `app.style.narrative` 消失，
对应断言整段删除；保留的 1–3 节仍在新引擎的姓名清洗链路使用。

覆盖：
1. `_is_fake_character`：占位符（角色A/具体角色名）与高频虚词（相信/时间）被剔除
2. `_resolve_name_artifacts`：包含关系判据（短名⊂长名 / 长名⊃短名）
3. `_extend_name_candidates`：后缀扩展判据（莫泽→莫泽修）

合成语料刻意复刻真实结构：名字后有标点/「的」（不能当成交接字符）、
名字出现在另一名字内部（小落⊂安小落）、名字+言说词（夏诺柔声道）。
"""
import sys
sys.path.insert(0, ".")

from app.style.character_names import (
    _extend_name_candidates,
    _is_fake_character,
    _resolve_name_artifacts,
)

FAILS = []


def check(desc, got, want):
    ok = got == want
    if not ok:
        FAILS.append(desc)
    print(f"{'PASS' if ok else 'FAIL'}  {desc}: got={got!r} want={want!r}")


# 合成语料：名字后接标点/功能字，避免拼接产生假后继
CORPUS = (
    "安小落，" * 100 + "安小落的" * 20      # 安小落=120；后继只有「，」「的」（都在停用集）
    + "南宫爵，" * 90                       # 南宫爵=90
    + "小落道" * 6                          # 小落=6+120(在安小落内)=126，独立 4.8%
    + "冷月，" * 60 + "冷月清，" * 2         # 冷月=62；冷月清=2（仅由冷月支撑）
    + "夏诺，" * 40 + "夏诺柔声道" * 1        # 夏诺=41；夏诺柔=1（仅由夏诺支撑）
    + "莫雨道" * 30 + "莫雨蝶，" * 20         # 莫雨=50；莫雨蝶=20 → 莫雨是真简称，不归并
    + "莫泽修说" * 40 + "莫泽，" * 2          # 莫泽=42，其中 40 次是「莫泽修」→ 后缀扩展
    + "何萱萱，" * 30 + "何萱，" * 1           # 何萱=31 → 何萱萱
)

# ── 1. 伪角色判定 ──
for bad in ["角色A", "角色B", "具体角色名", "具体角色名：安小落", "相信",
            "喜欢", "冷声", "时间", "任何", "简直", "充满", "", "安"]:
    check(f"{bad!r} 是伪角色", _is_fake_character(bad), True)
for good in ["安小落", "南宫爵", "小落", "钟姨", "莫雨蝶"]:
    check(f"{good!r} 是角色", _is_fake_character(good), False)

# ── 2. 包含关系判据 ──
PAIRS = [(n, 0) for n in (
    "安小落", "小落", "南宫爵", "宫爵", "冷月", "冷月清",
    "夏诺", "夏诺柔", "莫雨", "莫雨蝶",
)]
artifacts = _resolve_name_artifacts(PAIRS, CORPUS)
check("宫爵 → 南宫爵（只在长名内出现）", artifacts.get("宫爵"), "南宫爵")
check("小落 → 安小落（独立出现 4.8%）", artifacts.get("小落"), "安小落")
check("冷月清 → 冷月（仅由短名支撑）", artifacts.get("冷月清"), "冷月")
check("夏诺柔 → 夏诺（仅由短名支撑）", artifacts.get("夏诺柔"), "夏诺")
check("莫雨 不被归并（独立出现 60%，是真简称）", "莫雨" in artifacts, False)
check("莫雨蝶 不被归并", "莫雨蝶" in artifacts, False)
check("安小落 保持规范名", "安小落" in artifacts, False)
check("无语料 → 空映射",
      _resolve_name_artifacts([("小落", 0), ("安小落", 0)], ""), {})

# ── 3. 后缀扩展判据 ──
ext = _extend_name_candidates(
    ["安小落", "南宫爵", "莫泽", "何萱", "夏诺", "冷月", "莫雨"], CORPUS
)
check("莫泽 → 莫泽修（95.2% 的后继是「修」）",
      ext.get("莫泽"), "莫泽修")
check("何萱 → 何萱萱", ext.get("何萱"), "何萱萱")
check("安小落 不被扩展（后继是「，」「的」）", "安小落" in ext, False)
check("南宫爵 不被扩展", "南宫爵" in ext, False)
check("夏诺 不被扩展", "夏诺" in ext, False)
check("冷月 不被扩展", "冷月" in ext, False)
check("莫雨 不被扩展（独立出现 60%）", "莫雨" in ext, False)

print(f"\n结果：{'全部通过' if not FAILS else f'{len(FAILS)} 项失败 -> {FAILS}'}")
sys.exit(1 if FAILS else 0)

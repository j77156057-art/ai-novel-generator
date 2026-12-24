#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把库里已有的明文 api_key 一次性回填成密文（阶段 A · 密钥静态加密）。

**离线工具，不进启动路径**：设了 `APP_SECRET_KEY` 之后，新写入的 key 会自动加密
（`app/routers/settings.py` 与 `app/routers/web_search_settings.py` 的 `_set`），
但**改造前已经存在库里**的明文 key 不会自己变密文——跑一次本脚本即可，之后
读写两侧都是 `enc:v1:` 形态，彼此透明。

安全默认：
  * 默认 `--dry-run`：只打印将要改哪些键、共多少个，**不写库**；
  * 只有显式 `--apply` 才落盘，且幂等（已有 `enc:v1:` 前缀的跳过，可反复跑）；
  * `APP_SECRET_KEY` 为空时直接退出（退出码 2）——没口令就没有「解密」这回事，
    硬加密等于把所有 key 变成谁也解不开的乱码。

用法：
  python scripts/encrypt_settings.py                 # 预演（默认）
  python scripts/encrypt_settings.py --apply         # 真写
  DATABASE_URL=sqlite:///D:/data/novel.db APP_SECRET_KEY=... python scripts/encrypt_settings.py --apply
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")


def _target_label(url: object) -> str:
    """要打印的目标库描述。只露 sqlite 路径 / 方言，绝不打印连接串里的口令。"""
    text = str(url)
    if text.startswith("sqlite"):
        return text
    return text.split("://", 1)[0] + "://…"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="把 AppSetting 里已有的明文 api_key 回填为 enc:v1 密文（默认预演）"
    )
    parser.add_argument("--apply", action="store_true", help="真的写库（默认只预演）")
    parser.add_argument("--dry-run", action="store_true", help="显式预演（默认行为）")
    args = parser.parse_args(argv)
    apply_changes = bool(args.apply) and not bool(args.dry_run)

    # 延迟导入：参数解析/--help 不该触发 engine 与 settings 的初始化。
    from sqlalchemy import select

    from app.config import settings
    from app.db import SessionLocal, engine
    from app.models import AppSetting
    from app.security.secret_box import encrypt_value, is_encrypted, is_secret_key

    if not str(getattr(settings, "app_secret_key", "") or ""):
        print("APP_SECRET_KEY 未设置：不加密（明文落库即现状），无需回填。")
        print("先设置 APP_SECRET_KEY 再重跑本脚本。")
        return 2

    print(f"目标库：{_target_label(engine.url)}")
    print(f"口令：APP_SECRET_KEY 已设置（{len(str(settings.app_secret_key))} 字符，内容不打印）")

    targets: list[tuple[str, str]] = []
    skipped_encrypted = 0
    skipped_empty = 0
    try:
        with SessionLocal() as db:
            rows = db.execute(
                select(AppSetting).order_by(AppSetting.key)
            ).scalars().all()
            for row in rows:
                key = str(row.key or "")
                if not is_secret_key(key):
                    continue
                value = str(row.value or "")
                if not value:
                    skipped_empty += 1
                    continue
                if is_encrypted(value):
                    skipped_encrypted += 1
                    continue
                targets.append((key, value))
            if apply_changes and targets:
                for key, value in targets:
                    row = db.get(AppSetting, key)
                    if row is None:
                        continue
                    row.value = encrypt_value(value)
                db.commit()
    except Exception as exc:  # noqa: BLE001 —— 库没建表/连不上时给一句人话，不甩堆栈
        print(f"读写 app_settings 失败：{type(exc).__name__}: {exc}")
        print("确认 DATABASE_URL 指向已启动过（已建表）的那份库，再重跑。")
        return 2

    for key, _value in targets:
        print(f"  {'已加密' if apply_changes else '将加密'}：{key}")
    print("-" * 52)
    print(f"待加密 {len(targets)} 个 · 已是密文跳过 {skipped_encrypted} 个 · 空值跳过 {skipped_empty} 个")
    if apply_changes:
        print(f"已写入 {len(targets)} 个键（密文形态 enc:v1:…）")
    else:
        print("预演结束，未写库。确认无误后加 --apply 执行。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

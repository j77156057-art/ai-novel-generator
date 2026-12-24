"""护栏测试：跑测试**绝不允许**修改真实开发库（第 8 步交付 3）。

背景：用户的三本网文就是被「测试清库」毁掉的 —— 测试进程共享 `app.db` 的
全局 engine，而该 engine 由 `settings.database_url`（默认相对 CWD 的
`sqlite:///./novel_dev.db`）建立，一次 `drop_all()` 就把真实库清空。

`tests/conftest.py` 已把测试库强制隔离到独立临时文件。本文件是**验证那层隔离
真的生效**的护栏：

  (a) 本会话使用的测试库 URL 必须指向临时文件，且**不是**任何一个真实库；
  (b) 会话开始前对真实库打的 mtime+size+sha256 快照，到本测试运行时**逐项不变**。
"""

from __future__ import annotations

import hashlib
import os
import sqlite3
import warnings
from pathlib import Path

# 复用 conftest 的常量与函数（pytest 会把 conftest 所在目录放进导入路径）。
from conftest import (  # noqa: E402
    REAL_DB_FILES,
    _db_logical_fingerprint,
    _fingerprint,
)


def test_test_db_is_isolated_to_temp_file(test_database_url):
    """本会话测试库必须落在临时目录，且与真实库文件无关。"""
    assert test_database_url.startswith("sqlite")
    # 不是内存库（内存库在并发/多连接下不可靠；要求独立**文件**库）
    assert ":memory:" not in test_database_url

    # 归一化成绝对路径，与真实库清单比对
    rest = test_database_url[len("sqlite:"):].lstrip("/")
    used = os.path.abspath(rest)
    for real in REAL_DB_FILES:
        assert used != os.path.abspath(real), (
            f"测试库落到了真实库 {real!r}！隔离失效。"
        )
    # 真实库文件名不应出现在测试库路径里（额外的一道粗筛）
    assert "novel_dev.db" not in test_database_url
    assert "novel_demo.db" not in test_database_url


def test_child_process_does_not_reuse_this_sessions_db(test_database_url):
    """子进程（spawn 出来的 pytest）**不得**复用本会话的库。

    ## 为什么要有这条护栏

    Linux CI 上曾抓到一批神秘失败：
    `sqlite3.OperationalError: attempt to write a readonly database`
    —— 报错从本会话第一个用到共享 engine 的用例开始，后面全红，
    而**本机 Windows 全绿**。

    根因：子进程**继承**了父进程的 `DATABASE_URL` → 子进程的 conftest 沿用了
    父进程的库 → 子进程退出时 atexit **把父进程的库文件删了**。
    Linux 上 POSIX 允许 unlink 打开中的文件（父进程后续写它就报 readonly）；
    Windows 上删不掉被打开的文件（PermissionError 被吞）⇒ 本机看不出来。

    ⇒ 现在 conftest 给**每个进程**一个专属临时目录，子进程必须自己开一份。
    这条测试直接模拟「继承环境变量」的子进程，断言它**没有**选中本会话的库。
    """
    import subprocess
    import sys

    child = (
        "import os, sys\n"
        f"sys.path.insert(0, {str(Path(__file__).resolve().parent)!r})\n"
        "import conftest  # noqa: F401  （触发它算库路径）\n"
        "print(os.environ.get('DATABASE_URL', ''))\n"
    )
    out = subprocess.run(
        [sys.executable, "-c", child],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    assert out.returncode == 0, out.stderr[-800:]
    child_url = (out.stdout or "").strip().splitlines()[-1] if out.stdout.strip() else ""
    assert child_url, f"子进程没打出它选的库：{out.stdout!r} / {out.stderr[-400:]!r}"
    assert child_url != test_database_url, (
        "子进程复用了本会话的库！它退出时会把那个文件删掉 —— "
        "本进程后续用例会炸（Linux 上报 'attempt to write a readonly database'）。"
    )


def test_real_dev_db_untouched_by_test_session(real_db_snapshot):
    """真实库的**逻辑内容**自会话开始起没有被改动（允许 KG worker 心跳）。

    为什么不比整文件 sha256：别的会话在跑生成/回填时，KG worker 每 15s 往
    `app_settings` 写一次 `kg.worker.<id>`，整库字节必然变化——那是正常活动，
    不是「测试写坏真实库」。这里比 schema + 每表行数 + 小表逐行摘要，
    且跳过 `kg.worker.%` 心跳行，口径见 conftest.`_db_logical_fingerprint`。
    """
    checked = 0
    for path, before in real_db_snapshot.items():
        if before is None:
            # 2026-12-24：区分「文件不存在」与「文件在却算不出指纹」——后者是
            # 护栏真失效，必须报错；前者是干净检出/CI 的正常状态，跳过。
            assert not os.path.isfile(path), (
                f"真实库 {path} 存在，但会话开始时算不出逻辑指纹——护栏失效"
                f"（库打不开或已损坏），无法验证它未被测试改动。"
            )
            continue
        after = _db_logical_fingerprint(path)
        assert after is not None, f"真实库 {path} 在跑测期间消失了！"
        assert after["schema"] == before["schema"], (
            f"真实库 {path} 的 schema 变了（有表/索引被建或删）——测试隔离失效！"
        )
        assert after["counts"] == before["counts"], (
            f"真实库 {path} 的行数变了（清表或灌数）——测试隔离失效！\n"
            f"  before={before['counts']}\n  after ={after['counts']}"
        )
        assert after["content"] == before["content"], (
            f"真实库 {path} 的小表内容变了（除 kg.worker.* 心跳外也动了）——测试隔离失效！"
        )
        checked += 1
    # 2026-12-24：原先是 `assert checked >= 1`（「至少校验到一个真实库，否则
    # 护栏形同虚设」），它在干净检出与 CI 上**恒红**——`*.db` 在 .gitignore:12，
    # 这些环境里本来就没有真实库，checked 必然为 0。该断言把「环境里碰巧有
    # 真实库」错当成「护栏有效」的必要条件，使护栏与 CI 结构性互斥：能让它绿
    # 的只有本机有真实库，而那 CI 就永远红。
    #
    # 现在：checked == 0 是干净检出/CI 的正常状态（无对象可守），不再断言 ≥1；
    # 上面循环里的 assert 已排除「库在却算不出指纹」这种真正的护栏失效。
    # 「护栏形同虚设」由本文件其他用例覆盖，均不依赖真实库存在：
    #   隔离机制 → test_test_db_is_isolated_to_temp_file
    #             → test_child_process_does_not_reuse_this_sessions_db
    #   指纹有效 → test_fingerprint_detects_change
    #             → test_logical_fingerprint_ignores_only_heartbeat_rows
    if checked == 0:
        warnings.warn(
            "本会话没有可校验的真实库（干净检出/CI）：护栏无对象可守；"
            "隔离机制与指纹函数的有效性由本文件其他用例覆盖。",
            RuntimeWarning, stacklevel=2,
        )


def test_fingerprint_detects_change(tmp_path):
    """自检：指纹函数对内容改动敏感（否则上面的断言可能假通过）。"""
    p = tmp_path / "x.db"
    p.write_bytes(b"hello")
    fp1 = _fingerprint(str(p))
    p.write_bytes(b"hello world")
    fp2 = _fingerprint(str(p))
    assert fp1 is not None and fp2 is not None
    assert fp1["sha256"] != fp2["sha256"]
    assert fp1["size"] != fp2["size"]


def test_hashing_is_stable():
    """sha256 口径自检（防止 fingerprint 用了不稳定的序列化）。"""
    assert hashlib.sha256(b"abc").hexdigest() == (
        "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
    )


def test_logical_fingerprint_ignores_only_heartbeat_rows(tmp_path):
    """自检：只忽略 `kg.worker.*` 心跳行，其他任何改动都必须判出来。

    否则把判法从「整文件 sha256」换成「逻辑指纹」就会变成放宽断言。
    """
    p = tmp_path / "x.db"
    conn = sqlite3.connect(str(p))
    conn.execute("CREATE TABLE app_settings (key TEXT PRIMARY KEY, value TEXT)")
    conn.execute("CREATE TABLE chapters (id INTEGER PRIMARY KEY, body TEXT)")
    conn.execute("INSERT INTO app_settings VALUES ('kg.worker.a', '{\"ts\":1}')")
    conn.execute("INSERT INTO app_settings VALUES ('writer_role', '{}')")
    conn.execute("INSERT INTO chapters (body) VALUES ('x')")
    conn.commit()

    before = _db_logical_fingerprint(str(p))
    assert before is not None

    # 心跳刷新 → 不算改动
    conn.execute("UPDATE app_settings SET value='{\"ts\":2}' WHERE key='kg.worker.a'")
    conn.commit()
    assert _db_logical_fingerprint(str(p)) == before

    # 非心跳键内容变化 → 必须判出来
    conn.execute("UPDATE app_settings SET value='{\"changed\":1}' WHERE key='writer_role'")
    conn.commit()
    assert _db_logical_fingerprint(str(p))["content"] != before["content"]

    # 业务表被清空 → 行数必须判出来
    conn.execute("DELETE FROM chapters")
    conn.commit()
    assert _db_logical_fingerprint(str(p))["counts"] != before["counts"]

    # 表被删 → schema 必须判出来
    conn.execute("DROP TABLE chapters")
    conn.commit()
    assert _db_logical_fingerprint(str(p))["schema"] != before["schema"]
    conn.close()

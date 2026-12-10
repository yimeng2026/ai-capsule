"""capsule run：包住生成命令执行一次，自动捕获可重放配方。

为什么需要这一层
----------------
v1 里最大的复现缺口是「配方靠人肉回忆 --argv」——半年后没人记得当时
敲了什么。`run` 把这件事变成机器做的：

    python -m capsule.cli run --out artifacts/zhan_v5 -- \
        python tools/compose.py --out artifacts/zhan_v5 --drafter pedal

运行前把 argv 里出现的输出目录替换成 ``{{OUT}}`` 占位符；重放时内核再把
它换成新工作目录。于是配方与路径解耦，换机器也能跑。

执行结果写进 ``<out>/recipe.json``，之后 pack 会自动读它——不用人再传一次。
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Sequence

from .core import make_recipe

PLACEHOLDER = "{{OUT}}"


def build_recipe(argv: Sequence[str], out_dir: Path) -> dict:
    """把命令里的输出目录替换为占位符，生成可跨机器重放的配方。"""
    resolved = out_dir.resolve()
    # Windows 上 resolve() 给反斜杠，命令行里常写正斜杠；两种都要认。
    variants = {str(resolved), str(resolved).replace("\\", "/")}
    normalized = []
    for a in argv:
        for v in variants:
            if v in a:
                a = a.replace(v, PLACEHOLDER)
        normalized.append(a)
    recipe = make_recipe(normalized, captured=True)
    recipe["originalArgv"] = list(argv)
    return recipe


def run(argv: Sequence[str], out_dir: Path, *, cwd: Path | None = None,
        timeout: int = 3600) -> dict:
    """执行命令并落配方；失败也如实记账（不假装成功）。"""
    out_dir = Path(out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    if not argv:
        raise ValueError("没有生成命令")

    recipe = build_recipe(argv, out_dir)
    t0 = time.time()
    try:
        r = subprocess.run(list(argv), cwd=str(cwd) if cwd else None,
                           capture_output=True, text=True, timeout=timeout)
        rc, stdout, stderr = r.returncode, r.stdout, r.stderr
    except subprocess.TimeoutExpired as e:
        rc, stdout, stderr = -1, e.stdout or "", (e.stderr or "") + "\n执行超时"
    except OSError as e:
        rc, stdout, stderr = -2, "", str(e)

    recipe["result"] = {
        "returnCode": rc,
        "elapsedSeconds": round(time.time() - t0, 2),
        "finishedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "stdoutTail": stdout[-2000:],
        "stderrTail": stderr[-2000:],
    }
    (out_dir / "recipe.json").write_text(
        json.dumps(recipe, ensure_ascii=False, indent=1), encoding="utf-8")
    return recipe


def load_recipe(out_dir: Path) -> dict | None:
    """pack 时自动读 <out>/recipe.json；没有就返回 None（不猜）。"""
    p = Path(out_dir) / "recipe.json"
    if not p.is_file():
        return None
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) and d.get("argv") else None
    except (json.JSONDecodeError, OSError):
        return None

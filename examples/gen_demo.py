"""演示用生成器：给定 --out，写出一份确定性产物 + 一份时间戳日志。

产物 ``result.json`` 是签名文件（内容只依赖参数）；``run.log`` 每次都不同，
用来验证 Capsule 只比对签名文件，不被无关日志的变化误判为复现失败。
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--title", default="demo")
    ap.add_argument("--fail", action="store_true", help="模拟生成失败")
    a = ap.parse_args()

    if a.fail:
        print("模拟失败", file=sys.stderr)
        return 3

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    payload = {"title": a.title, "items": list(range(12)), "checksum": sum(range(12))}
    (out / "result.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    (out / "run.log").write_text(
        datetime.now(timezone.utc).isoformat() + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

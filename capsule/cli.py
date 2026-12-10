"""Capsule CLI：run（捕获配方）→ pack（封存）→ verify（验真）→ replay（重放）。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import core as C
from . import run as R


def cmd_run(a: argparse.Namespace) -> int:
    if not a.argv:
        print("** run 需要生成命令：python -m capsule.cli run --out DIR -- <命令>",
              file=sys.stderr)
        return 2
    broken = [x for x in a.argv if C._broken_msys_path(x)]
    if broken:
        print("** 命令里的路径被 Git Bash 改写了：" + broken[0], file=sys.stderr)
        print("   加 MSYS_NO_PATHCONV=1 重跑，或改相对路径。", file=sys.stderr)
        return 2
    rec = R.run(a.argv, Path(a.out), cwd=Path(a.cwd) if a.cwd else None)
    rc = rec["result"]["returnCode"]
    print(json.dumps({"status": "ok" if rc == 0 else "failed",
                      "returnCode": rc, "recipe": str(Path(a.out) / "recipe.json")},
                     ensure_ascii=False))
    return 0 if rc == 0 else 1


def cmd_pack(a: argparse.Namespace) -> int:
    out = C.pack(Path(a.dir), Path(a.out), root=Path(a.root).resolve() if a.root else Path.cwd(),
                 subject=a.subject,
                 signature=tuple(a.signature) if a.signature else (),
                 anchor_globs=tuple(a.anchor) if a.anchor else (),
                 exclude=tuple(a.exclude) if a.exclude else C.DEFAULT_EXCLUDE,
                 with_source=not a.no_source,
                 dep_files=tuple(a.dep_file) if a.dep_file else (),
                 param_globs=tuple(a.param) if a.param else ())
    i = C.info(out)
    print(json.dumps({"capsule": str(out), "sizeMB": round(out.stat().st_size / 1e6, 2),
                      "files": i["summary"]["files"],
                      "recipeSource": i["recipe"]["source"],
                      "gaps": i["gaps"], "warnings": i.get("warnings", [])},
                     ensure_ascii=False, indent=1))
    return 0


def cmd_verify(a: argparse.Namespace) -> int:
    r = C.verify(Path(a.capsule), root=Path(a.root).resolve() if a.root else None,
                 check_anchors=a.anchors, check_environment=a.env,
                 dep_files=tuple(a.dep_file) if a.dep_file else ())
    print(json.dumps(r, ensure_ascii=False, indent=1))
    return 0 if r["ok"] else 1


def cmd_info(a: argparse.Namespace) -> int:
    print(json.dumps(C.info(Path(a.capsule)), ensure_ascii=False, indent=1))
    return 0


def cmd_replay(a: argparse.Namespace) -> int:
    r = C.replay(Path(a.capsule), Path(a.work_dir),
                 root=Path(a.root).resolve() if a.root else None)
    print(json.dumps(r, ensure_ascii=False, indent=1))
    return 0 if r["ok"] else 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="capsule",
        description="AI 产物复现胶囊：封存配方，验证哈希，换机器重放。")
    sub = ap.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("run", help="包住生成命令执行并自动落配方")
    r.add_argument("--out", required=True, help="产物目录（配方写进其中 recipe.json）")
    r.add_argument("--cwd", default="", help="生成命令的工作目录")
    r.add_argument("argv", nargs=argparse.REMAINDER, help="生成命令")
    r.set_defaults(fn=cmd_run)

    p = sub.add_parser("pack", help="封存产物目录")
    p.add_argument("dir")
    p.add_argument("-o", "--out", required=True, help="输出 .capsule")
    p.add_argument("--subject", default="")
    p.add_argument("--root", default="", help="源码仓库根（默认当前目录）")
    p.add_argument("--signature", action="append", default=[],
                   help="签名文件 glob，可多次；重放后逐字节比对这些（默认全部产物）")
    p.add_argument("--anchor", action="append", default=[],
                   help="判据锚点文件 glob，可多次（相对 --root）")
    p.add_argument("--exclude", action="append", default=[],
                   help="排除 glob，可多次（覆盖默认排除表）")
    p.add_argument("--param", action="append", default=[],
                   help="生成参数文件 glob（相对产物目录），可多次；自动进签名，重放时还原")
    p.add_argument("--dep-file", action="append", default=[],
                   help="依赖声明文件（相对 --root），可多次；默认自动探测 requirements 等")
    p.add_argument("--no-source", action="store_true")
    p.set_defaults(fn=cmd_pack)

    v = sub.add_parser("verify", help="校验完整性与判据漂移")
    v.add_argument("capsule")
    v.add_argument("--root", default="")
    v.add_argument("--anchors", action="store_true", help="同时查判据锚点是否漂移")
    v.add_argument("--env", action="store_true", help="同时查运行环境是否漂移")
    v.add_argument("--dep-file", action="append", default=[],
                   help="依赖声明文件（相对 --root），可多次")
    v.set_defaults(fn=cmd_verify)

    i = sub.add_parser("info", help="读 manifest 摘要")
    i.add_argument("capsule")
    i.set_defaults(fn=cmd_info)

    rp = sub.add_parser("replay", help="换机器重放并比对签名文件")
    rp.add_argument("capsule")
    rp.add_argument("--work-dir", required=True)
    rp.add_argument("--root", default="", help="没有源码快照时从哪个仓库重放")
    rp.set_defaults(fn=cmd_replay)

    a = ap.parse_args(argv)
    # argparse.REMAINDER 会把第一个参数带成 "--"，去掉它
    if a.cmd == "run" and a.argv and a.argv[0] == "--":
        a.argv = a.argv[1:]
    return a.fn(a)


if __name__ == "__main__":
    raise SystemExit(main())

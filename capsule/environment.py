"""跨机器环境锚定：记录当时的 Python / 平台 / 依赖，验证时如实报漂移。

为什么存在
----------
胶囊要回答「半年后换台机器还能不能原样再出一份」。只封产物哈希和命令，
不封运行环境，重放时 Python 小版本或依赖版本一变，结果可能悄悄不同，
而 verify 还报 ok=true——这是假复现。

设计纪律
--------
1. **关键漂移才判失败**：Python 主/次版本、实现、显式声明的依赖版本变了，
   `verify --env` 报失败。平台型号、patch 版本、无关的包差异只作 notes，
   不阻塞——跨机器重放本来就会遇到这些。
2. **不记绝对路径**：解释器的绝对路径换台机器必然不同，记了只会制造假漂移。
3. **零外部依赖**：`importlib.metadata` 是标准库；依赖声明从 requirements /
   lock 文本里正则提取，不引入 tomllib（要兼容 Python 3.10）。
"""

from __future__ import annotations

import importlib.metadata as md
import platform
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Sequence

# 自动探测的依赖声明文件（按优先级）
DEFAULT_DEP_FILES = (
    "requirements.txt", "requirements-lock.txt", "requirements.in",
    "pyproject.toml", "poetry.lock", "Pipfile.lock", "uv.lock",
)

# pkg==1.2.3 / pkg>=1.0 / pkg~=2.0 / "pkg[extra]==1.0" 都能抓到包名
_REQ = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9_.\-]*)")


def _norm(name: str) -> str:
    """PEP 503 规范化：小写，[-_.] 归一为 '-'。"""
    return re.sub(r"[-_.]+", "-", name).lower()


def _python_info() -> dict[str, Any]:
    v = sys.version_info
    return {
        "version": platform.python_version(),
        "major": v.major,
        "minor": v.minor,
        "micro": v.micro,
        "implementation": platform.python_implementation(),
    }


def _platform_info() -> dict[str, str]:
    return {
        "system": platform.system(),
        "release": platform.release(),
        "machine": platform.machine(),
    }


def parse_declared(text: str) -> dict[str, str]:
    """从依赖声明文本里提取「包名 → 版本约束」。够用即可，不做完整 PEP 508 解析。"""
    out: dict[str, str] = {}
    for line in text.splitlines():
        line = line.split("#", 1)[0].strip()
        if not line or line.startswith("-"):
            continue
        m = _REQ.match(line)
        if not m:
            continue
        name = m.group(1)
        rest = line[m.end():].strip()
        # 有约束才记；裸包名（如 pyproject 的数组元素）也记成 "*"
        out[_norm(name)] = rest.lstrip("=<>!~ ") if rest else "*"
    return out


def installed_packages() -> dict[str, str]:
    """当前解释器已安装的 distribution 名 → 版本（规范化键，稳定排序）。"""
    found: dict[str, str] = {}
    try:
        dists = md.distributions()
    except Exception:                                  # pragma: no cover - 极端环境
        return found
    for d in dists:
        name = d.metadata.get("Name")
        if not name:
            continue
        key = _norm(str(name))
        try:
            found[key] = str(d.version)
        except Exception:                              # pragma: no cover
            pass
    return dict(sorted(found.items()))


def _resolve_dep_files(root: Path | None, dep_files: Sequence[str]) -> list[Path]:
    if dep_files:
        out = []
        for s in dep_files:
            p = Path(s)
            if not p.is_absolute() and root:
                p = root / p
            if p.is_file():
                out.append(p)
        return sorted(set(out))
    if not root:
        return []
    return [p for name in DEFAULT_DEP_FILES if (p := root / name).is_file()]


def capture_environment(root: Path | None = None, *,
                        dep_files: Sequence[str] = (),
                        installed: dict[str, str] | None = None) -> dict[str, Any]:
    """抓取一次环境快照。``installed`` 可注入，便于测试与跨机器比对。"""
    root = Path(root).resolve() if root else None
    files = _resolve_dep_files(root, dep_files)
    declared: dict[str, str] = {}
    for p in files:
        try:
            declared.update(parse_declared(p.read_text(encoding="utf-8", errors="replace")))
        except OSError:
            continue
    return {
        "capturedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "python": _python_info(),
        "platform": _platform_info(),
        "declaredDependencyFiles": [p.name for p in files],
        "declaredDependencies": dict(sorted(declared.items())),
        "installedPackages": installed if installed is not None else installed_packages(),
    }


def compare_environment(baseline: dict[str, Any],
                        current: dict[str, Any]) -> dict[str, list[str]]:
    """比对两份环境快照。

    ``drift`` 是关键差异（会让 verify 判失败）；``notes`` 是信息性差异。
    """
    drift: list[str] = []
    notes: list[str] = []
    bpy = baseline.get("python", {})
    cpy = current.get("python", {})
    for key, label in (("major", "Python 主版本"), ("minor", "Python 次版本"),
                       ("implementation", "Python 实现")):
        if bpy.get(key) and cpy.get(key) and bpy[key] != cpy[key]:
            drift.append(f"{label}: {bpy[key]} → {cpy[key]}")
    if bpy.get("micro") and cpy.get("micro") and bpy["micro"] != cpy["micro"]:
        notes.append(f"Python patch 版本: {bpy['version']} → {cpy['version']}")

    bpf = baseline.get("platform", {})
    cpf = current.get("platform", {})
    for key, label in (("system", "操作系统"), ("release", "系统版本"),
                       ("machine", "CPU 架构")):
        if bpf.get(key) and cpf.get(key) and bpf[key] != cpf[key]:
            notes.append(f"{label}: {bpf[key]} → {cpf[key]}")

    # 只有显式声明的依赖才做关键判定；零声明项目不拿全量包清单制造噪声。
    declared = baseline.get("declaredDependencies", {})
    binst = baseline.get("installedPackages", {})
    cinst = current.get("installedPackages", {})
    targets = declared if declared else {}
    for name, want in sorted(targets.items()):
        got = cinst.get(name)
        if got is None:
            drift.append(f"依赖缺失: {name} (基线 {binst.get(name, want)})")
        elif binst.get(name) and binst[name] != got:
            # 以封存时的实际安装版本为基线；声明里的范围符（>=、~=）不当成精确值比。
            drift.append(f"依赖版本 {name}: {binst[name]} → {got}")

    # 基线里装了、当前没装的未声明包，只作提示
    missing_undeclared = [n for n in binst if n not in declared and n not in cinst]
    if missing_undeclared:
        notes.append(f"未声明依赖缺失 {len(missing_undeclared)} 项: "
                     + ", ".join(missing_undeclared[:6])
                     + (" …" if len(missing_undeclared) > 6 else ""))
    return {"drift": drift, "notes": notes}

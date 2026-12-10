"""AI 产物复现胶囊内核：任意产物，零外部依赖，标准库即可。

为什么存在
----------
交付 AI 产物时，人们保存结果（PDF、代码、设计稿），不保存它怎么来的。
模型下线、脚本改版、判据换档之后，客户要「再出一份一模一样的」做不到。
C2PA 证明「这是什么」，Spec Kit 证明「规格是什么」，都没回答「怎么再造一份」。

三条纪律
--------
1. **不猜配方**：没给生成命令就标 inferred，重放时明确拒绝，不拿近似生成冒充。
2. **签名文件由用户声明**：哪些文件重放后必须逐字节一致，写在 manifest 里。
   内核不假设产物叫 score.txt——代码、报告、设计稿都能用。
3. **判据锚定**：记录用户声明的敏感文件（源码/规则/配置）摘要。文件变了，
   验证时报告漂移，而不是假装产物还在同一把尺子下合格。

胶囊布局（就是一个 zip）
------------------------
    manifest.json     版本 / 配方 / 锚点 / 文件哈希清单 / 签名文件
    README.txt        人读的重放说明
    payload/          事实源与元数据
    artifacts/        可再生成的大件（可选）
    source.zip        生成时的源码快照（可选）
"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
import tempfile
import zipfile
from datetime import datetime, timezone
from fnmatch import fnmatch
from pathlib import Path
from typing import Any, Iterable, Sequence

from . import environment as E

CAPSULE_VERSION = "1.0"
MANIFEST = "manifest.json"
README = "README.txt"
_CHUNK = 1 << 20
DEFAULT_EXCLUDE = ("*.png", "*.jpg", "*.jpeg", "*.gif", "*.svg",
                   ".inkscape-profiles/**", "**/.inkscape-profiles/**",
                   "*.pyc", "__pycache__/**", "**/__pycache__/**")


# --------------------------------------------------------------------------- 哈希

def sha256_file(path: Path) -> str:
    """大文件分块摘要，避免把几百 MB 的产物一次读进内存。"""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while block := f.read(_CHUNK):
            h.update(block)
    return h.hexdigest()


def sha256_files(paths: Iterable[Path], *, root: Path | None = None) -> str:
    """稳定总摘要：先按相对路径排序，再逐条喂入（顺序不影响结果）。"""
    h = hashlib.sha256()
    ordered = sorted(paths, key=lambda p: str(p.relative_to(root)) if root else str(p))
    for p in ordered:
        name = str(p.relative_to(root)) if root else p.name
        h.update(name.encode("utf-8"))
        h.update(b"\0")
        h.update(sha256_file(p).encode("ascii"))
        h.update(b"\n")
    return h.hexdigest()


# --------------------------------------------------------------------------- 工具

def _glob_match(rel: str, patterns: Sequence[str]) -> bool:
    """fnmatch 支持 `**`，这里补一层：让 `*.py` 也能匹配子目录里的 .py。"""
    rel = rel.replace("\\", "/")
    for pat in patterns:
        pat = pat.replace("\\", "/")
        if fnmatch(rel, pat):
            return True
        if fnmatch(rel, "*/" + pat) and "/" not in pat:
            return True
    return False


def _broken_msys_path(arg: str) -> bool:
    """检测 Git Bash 把 `D:/x` 改写成 `D;C:/...` 这类会制造假配方的路径。"""
    return bool(re.match(r"^[A-Za-z];[A-Za-z]:[\\/]", arg))


# --------------------------------------------------------------------------- 配方

def make_recipe(argv: Sequence[str] | None, *, cwd: str = ".",
                captured: bool = False, notes: str = "") -> dict[str, Any]:
    """把生成命令规范化为配方。captured=True 表示由 `run` 实测捕获。"""
    argv = list(argv or [])
    return {
        "source": "captured" if captured else ("explicit" if argv else "inferred"),
        "argv": argv,
        "cwd": cwd,
        "notes": notes,
        "capturedAt": datetime.now(timezone.utc).isoformat(timespec="seconds") if captured else None,
    }


def recipe_gaps(recipe: dict[str, Any], capsule_paths: set[str]) -> list[str]:
    gaps: list[str] = []
    if not recipe.get("argv"):
        gaps.append("没有生成命令（argv 为空）")
    if recipe.get("source") == "inferred":
        gaps.append("配方由产物结构推断，不是实测捕获的命令")
    return gaps


# --------------------------------------------------------------------------- 锚点

def compute_anchors(root: Path, anchor_globs: Sequence[str] = ()) -> dict[str, Any]:
    """判据锚点：git 版本 + 用户声明的敏感文件摘要。"""
    root = Path(root).resolve()

    def git(*args: str) -> str:
        try:
            r = subprocess.run(["git", *args], cwd=root, capture_output=True,
                               text=True, timeout=20, check=False)
        except (OSError, subprocess.TimeoutExpired):
            return ""
        return r.stdout.strip() if r.returncode == 0 else ""

    files: list[Path] = []
    for pat in anchor_globs:
        files.extend(root.glob(pat))
    files = sorted(set(p for p in files if p.is_file()))
    return {
        "gitCommit": git("rev-parse", "HEAD"),
        "gitDirty": bool(git("status", "--porcelain")),
        "anchorGlobs": list(anchor_globs),
        "anchorFiles": [str(p.relative_to(root)) for p in files],
        "anchorFilesSha256": sha256_files(files, root=root) if files else "",
        "pythonVersion": sys.version.split()[0],
        "platform": sys.platform,
    }


# --------------------------------------------------------------------------- 封存

def collect(artifact_dir: Path, *, exclude: Sequence[str] = DEFAULT_EXCLUDE,
            include: Sequence[str] = ()) -> list[Path]:
    """列出要封存的文件。排除可再生的中间图片与缓存。"""
    artifact_dir = Path(artifact_dir)
    if not artifact_dir.is_dir():
        raise ValueError(f"产物目录不存在：{artifact_dir}")
    out = []
    for p in sorted(artifact_dir.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(artifact_dir).as_posix()
        if _glob_match(rel, exclude):
            continue
        if include and not _glob_match(rel, include):
            continue
        out.append(p)
    return out


def pack(artifact_dir: Path, out: Path, *, root: Path,
         subject: str = "", recipe: dict[str, Any] | None = None,
         signature: Sequence[str] | None = None,
         exclude: Sequence[str] = DEFAULT_EXCLUDE,
         anchor_globs: Sequence[str] = (),
         with_source: bool = True, with_artifacts: bool = False,
         environment: dict[str, Any] | None = None,
         dep_files: Sequence[str] = (),
         param_globs: Sequence[str] = ()) -> Path:
    """封存产物目录。

    ``signature`` 是重放后必须逐字节一致的文件 glob；不给则用全部封存文件。
    ``with_artifacts=False`` 时大件（默认排除的可再生图片）不进胶囊。
    """
    artifact_dir = Path(artifact_dir).resolve()
    out = Path(out).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    if not artifact_dir.is_dir():
        raise ValueError(f"产物目录不存在：{artifact_dir}")

    if recipe is None:
        # 优先读 run 落下的配方：这是「不用人肉回忆 argv」的关键。
        auto = artifact_dir / "recipe.json"
        if auto.is_file():
            try:
                d = json.loads(auto.read_text(encoding="utf-8"))
                if isinstance(d, dict) and d.get("argv"):
                    recipe = d
            except (json.JSONDecodeError, OSError):
                pass
    recipe = recipe or make_recipe(None)
    files = collect(artifact_dir, exclude=exclude)
    sig_patterns = tuple(signature) if signature else ()

    entries: list[dict[str, Any]] = []
    for p in files:
        rel = p.relative_to(artifact_dir).as_posix()
        entries.append({"path": "payload/" + rel, "origin": rel,
                        "sha256": sha256_file(p), "bytes": p.stat().st_size})

    # 生成参数（页面开本、导出 DPI 等）单独登记：它们决定产物长什么样，
    # 必须随胶囊走，且自动进签名——否则半年后拿仓库里改过的配置重放就不算复现。
    param_origins = sorted({e["origin"] for e in entries
                            if _glob_match(e["origin"], tuple(param_globs))})

    # 签名文件：显式指定，否则默认所有封存文件。重放时只对这些文件逐字节比对，
    # 其余（日志、缓存）允许变化——否则一次无关紧要的日志刷新就会让复现失败。
    if sig_patterns:
        signature_files = [e["path"] for e in entries
                           if _glob_match(e["origin"], sig_patterns)
                           or e["origin"] in param_origins]
    else:
        signature_files = [e["path"] for e in entries]

    gaps = recipe_gaps(recipe, set(signature_files) | {e["path"] for e in entries})
    anchors = compute_anchors(root, anchor_globs)
    warnings: list[str] = []
    if anchors["gitDirty"]:
        warnings.append("封存时工作区有未提交改动；源码快照取 HEAD，可能与生成时实际代码不同")

    manifest: dict[str, Any] = {
        "capsuleVersion": CAPSULE_VERSION,
        "createdAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "subject": subject or artifact_dir.name,
        "artifactDir": str(artifact_dir),
        "recipe": recipe,
        "recipeGaps": gaps,
        "warnings": warnings,
        "anchors": anchors,
        "anchorGlobs": list(anchor_globs),
        "parameters": param_origins,
        "environment": environment if environment is not None else E.capture_environment(
            root, dep_files=dep_files),
        "signature": signature_files,
        "summary": {"files": len(entries), "bytes": sum(e["bytes"] for e in entries)},
        "files": entries,
    }

    out = Path(out).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        z.writestr(MANIFEST, json.dumps(manifest, ensure_ascii=False, indent=1))
        z.writestr(README, _readme(manifest))
        for e in entries:
            src = Path(e["origin"])
            if not src.is_absolute():
                src = artifact_dir / src
            if src.is_file():
                z.write(src, e["path"])
        if with_source:
            with tempfile.TemporaryDirectory() as td:
                snap = Path(td) / "source.zip"
                try:
                    r = subprocess.run(["git", "archive", "--format=zip", "-o", str(snap), "HEAD"],
                                       cwd=root, capture_output=True, timeout=60, check=False)
                    if r.returncode == 0 and snap.is_file():
                        z.write(snap, "source.zip")
                except (OSError, subprocess.TimeoutExpired):
                    pass
    return out


def _readme(m: dict[str, Any]) -> str:
    gaps = m["recipeGaps"]
    lines = [
        f"AI 产物复现胶囊 v{m['capsuleVersion']}",
        f"主题：{m['subject']}",
        f"封存：{m['createdAt']}",
        f"文件：{m['summary']['files']} 个 / {m['summary']['bytes'] / 1e6:.1f} MB",
        "",
        "验证：python -m capsule.cli verify 本胶囊.capsule",
        "重放：python -m capsule.cli replay 本胶囊.capsule --work-dir DIR",
        "",
        "锚点：commit " + (m["anchors"]["gitCommit"][:12] or "未知"),
    ]
    env = m.get("environment")
    if env:
        lines.append("环境：" + env["python"]["version"] + " / " + env["platform"]["system"]
                     + " / " + env["platform"]["machine"])
    if m.get("parameters"):
        lines.append("参数：" + ", ".join(m["parameters"]))
    if gaps:
        lines += ["", "注意：配方不完整，无法确定性重放：", *[f"  - {g}" for g in gaps]]
    else:
        lines += ["", "配方完整 → 可确定性重放。"]
    return "\n".join(lines) + "\n"


def info(capsule: Path) -> dict[str, Any]:
    with zipfile.ZipFile(capsule) as z:
        m = json.loads(z.read(MANIFEST))
    env = m.get("environment")
    return {"subject": m["subject"], "version": m["capsuleVersion"],
            "createdAt": m["createdAt"], "recipe": m["recipe"],
            "gaps": m["recipeGaps"], "warnings": m.get("warnings", []),
            "anchors": m["anchors"],
            "environment": ({"python": env["python"]["version"],
                             "platform": env["platform"],
                             "declaredDependencyFiles": env.get("declaredDependencyFiles", []),
                             "installedCount": len(env.get("installedPackages", {}))}
                            if env else None),
            "parameters": m.get("parameters", []),
            "signature": m.get("signature", []),
            "summary": m["summary"], "hasSource": "source.zip" in z.namelist()}


def verify(capsule: Path, *, root: Path | None = None,
           check_anchors: bool = False, check_environment: bool = False,
           dep_files: Sequence[str] = ()) -> dict[str, Any]:
    """结构完整 + 逐文件哈希 + 可选判据漂移。"""
    capsule = Path(capsule)
    if not capsule.is_file() or not zipfile.is_zipfile(capsule):
        return {"ok": False, "error": "不是有效的 zip 胶囊"}
    with zipfile.ZipFile(capsule) as z:
        bad = z.testzip()
        if bad:
            return {"ok": False, "error": f"压缩损坏：{bad}"}
        try:
            m = json.loads(z.read(MANIFEST))
        except (KeyError, json.JSONDecodeError) as e:
            return {"ok": False, "error": f"manifest 读不出：{e}"}
        if m.get("capsuleVersion") != CAPSULE_VERSION:
            return {"ok": False, "error": f"版本不符：{m.get('capsuleVersion')}"}

        missing, mismatch, checked = [], [], 0
        for e in m["files"]:
            path = e["path"]
            if path not in z.namelist():
                missing.append(path)
                continue
            data = z.read(path)
            if len(data) != e["bytes"] or hashlib.sha256(data).hexdigest() != e["sha256"]:
                mismatch.append(path)
            checked += 1

    drift: list[str] = []
    if check_anchors and root:
        now = compute_anchors(Path(root), m["anchors"].get("anchorGlobs", ()))
        for key in ("gitCommit", "anchorFilesSha256"):
            if m["anchors"].get(key) and now.get(key) and m["anchors"][key] != now[key]:
                drift.append(key)

    # 环境漂移：关键差异（Python 版本/依赖版本）算失败，其余入 notes 供参考。
    env_drift: list[str] = []
    env_notes: list[str] = []
    if check_environment:
        base_env = m.get("environment")
        if base_env:
            now_env = E.capture_environment(Path(root) if root else None, dep_files=dep_files)
            cmp = E.compare_environment(base_env, now_env)
            env_drift, env_notes = cmp["drift"], cmp["notes"]
        else:
            env_notes = ["胶囊内没有环境快照（旧版胶囊），无法比对环境"]

    return {"ok": not missing and not mismatch and not drift and not env_drift,
            "checked": checked, "missing": missing, "mismatch": mismatch,
            "anchorDrift": drift, "envDrift": env_drift, "envNotes": env_notes,
            "gaps": m["recipeGaps"], "subject": m["subject"]}


def replay(capsule: Path, work_dir: Path, *, root: Path | None = None) -> dict[str, Any]:
    """换机器重放：跑捕获的命令，比对签名文件哈希。"""
    capsule, work_dir = Path(capsule), Path(work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(capsule) as z:
        m = json.loads(z.read(MANIFEST))
        gaps = m["recipeGaps"]
        if gaps:
            return {"ok": False, "reason": "配方不完整", "gaps": gaps}
        z.extractall(work_dir)

    names = set(z.namelist())
    if "source.zip" in names:
        with zipfile.ZipFile(work_dir / "source.zip") as sz:
            sz.extractall(work_dir / "src")
        repo = (work_dir / "src").resolve()
    else:
        repo = Path(root).resolve() if root else Path.cwd().resolve()

    args = list(m["recipe"]["argv"])
    out_dir = (work_dir / "replay-out").resolve()

    # 参数还原：封存时声明的生成参数先落回输出目录，生成器再跑。
    # 这样 --config {{OUT}}/params.json 这类配方在换机器后仍读得到当时的配置。
    params = m.get("parameters", [])
    for rel in params:
        src = work_dir / "payload" / rel
        dst = out_dir / rel
        if src.is_file():
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(src.read_bytes())

    argv = [a.replace("{{OUT}}", str(out_dir)) for a in args]
    try:
        r = subprocess.run(argv, cwd=repo, capture_output=True, text=True, timeout=900)
    except (OSError, subprocess.TimeoutExpired) as e:
        return {"ok": False, "reason": f"生成命令执行失败：{e}"}
    report: dict[str, Any] = {"ok": False, "returnCode": r.returncode}
    if r.returncode != 0:
        report["stderr"] = r.stderr[-2000:]
        return report

    mismatches = []
    for e in m["files"]:
        if e["path"] not in m.get("signature", []):
            continue
        # 重放产物落在 {{OUT}}，按 payload 里的相对路径找回来
        rel = e["path"].split("/", 1)[1] if "/" in e["path"] else e["path"]
        p = out_dir / rel
        if not p.is_file():
            mismatches.append({"file": rel, "reason": "缺文件"})
        elif sha256_file(p) != e["sha256"]:
            mismatches.append({"file": rel, "reason": "哈希不同"})
    report["signatureChecked"] = len(m.get("signature", []))
    report["mismatches"] = mismatches
    report["ok"] = not mismatches

    # 环境差异如实报告，但不改变 ok：签名比对才是复现成功的判据。
    base_env = m.get("environment")
    if base_env:
        env = E.compare_environment(base_env, E.capture_environment(root))
        report["environment"] = env
        if env["drift"]:
            report.setdefault("warnings", []).extend(env["drift"])
    if params:
        report["parametersRestored"] = params
    return report

"""AI 产物复现胶囊：把配方、事实源、判据锚点与产物哈希封成可验证、可重放的交付件。"""

from .core import (CAPSULE_VERSION, collect, compute_anchors, info, make_recipe,
                   pack, recipe_gaps, replay, sha256_file, verify)
# 不导出 `run` 函数：它会盖住同名子模块 capsule.run，导致
# `import capsule.run as R` 拿到函数而不是模块。用 capture_run 这个名字。
from .run import build_recipe, load_recipe, run as capture_run
from .environment import capture_environment, compare_environment, parse_declared

__all__ = [
    "CAPSULE_VERSION", "collect", "compute_anchors", "info", "make_recipe",
    "pack", "recipe_gaps", "replay", "sha256_file", "verify",
    "build_recipe", "load_recipe", "capture_run",
    "capture_environment", "compare_environment", "parse_declared",
]

"""Capsule 内核判据测试：篡改要查出、缺口要如实报、重放后签名要逐字节一致。"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

import capsule.run as R
from capsule import core as C

ROOT = Path(__file__).resolve().parent.parent
GEN = ROOT / "examples" / "gen_demo.py"
PY = sys.executable


def make_recipe(name: str = "demo") -> dict:
    return C.make_recipe([PY, str(GEN), "--out", "{{OUT}}", "--title", name], captured=True)


class CapsuleTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.art = self.base / "art"
        self.art.mkdir()
        (self.art / "result.json").write_text('{"a":1}', encoding="utf-8")
        (self.art / "run.log").write_text("v1\n", encoding="utf-8")
        self.capsule = self.base / "a.capsule"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    # ---------------------------------------------------------------- 基础

    def test_hash_and_glob(self) -> None:
        dig = C.sha256_file(self.art / "result.json")
        self.assertEqual(len(dig), 64)
        self.assertTrue(C._glob_match("sub/a.py", ("*.py",)))
        self.assertFalse(C._glob_match("sub/a.txt", ("*.py",)))
        self.assertTrue(C._glob_match("a.png", C.DEFAULT_EXCLUDE))

    def test_pack_verify_roundtrip(self) -> None:
        C.pack(self.art, self.capsule, root=ROOT, recipe=make_recipe())
        r = C.verify(self.capsule)
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["checked"], 2)
        with zipfile.ZipFile(self.capsule) as z:
            names = z.namelist()
        self.assertIn("source.zip", names)
        self.assertIn("payload/result.json", names)
        self.assertIn("payload/run.log", names)   # .log 不在默认排除表，两个文件都封

    def test_subject_is_honored(self) -> None:
        C.pack(self.art, self.base / "subject.capsule", root=self.base,
               subject="自定义主题名", recipe=C.make_recipe(["echo", "x"], cwd="."))
        self.assertEqual(C.info(self.base / "subject.capsule")["subject"], "自定义主题名")

    def test_tampered_payload_detected(self) -> None:
        C.pack(self.art, self.capsule, root=ROOT, recipe=make_recipe())
        with zipfile.ZipFile(self.capsule, "a") as z:
            z.writestr("payload/result.json", "被换过")
        r = C.verify(self.capsule)
        self.assertFalse(r["ok"])
        self.assertIn("payload/result.json", r["mismatch"])

    def test_inferred_recipe_refuses_replay(self) -> None:
        C.pack(self.art, self.capsule, root=ROOT)  # 无配方
        i = C.info(self.capsule)
        self.assertEqual(i["recipe"]["source"], "inferred")
        self.assertTrue(i["gaps"])
        r = C.replay(self.capsule, self.base / "work", root=ROOT)
        self.assertFalse(r["ok"])
        self.assertEqual(r["reason"], "配方不完整")

    # ---------------------------------------------------------------- run 捕获

    def test_run_captures_recipe_with_placeholder(self) -> None:
        out = self.base / "gen"
        argv = [PY, str(GEN), "--out", str(out), "--title", "捕获测试"]
        rec = R.run(argv, out)
        self.assertEqual(rec["result"]["returnCode"], 0)
        self.assertIn("{{OUT}}", rec["argv"])
        self.assertNotIn(str(out), " ".join(rec["argv"]))
        self.assertTrue((out / "recipe.json").is_file())
        self.assertEqual((out / "result.json").stat().st_size > 0, True)

    def test_run_records_failure_honestly(self) -> None:
        out = self.base / "bad"
        rec = R.run([PY, str(GEN), "--out", str(out), "--fail"], out)
        self.assertEqual(rec["result"]["returnCode"], 3)
        self.assertTrue((out / "recipe.json").is_file())

    def test_pack_auto_reads_recipe_json(self) -> None:
        out = self.base / "gen2"
        R.run([PY, str(GEN), "--out", str(out), "--title", "auto"], out)
        C.pack(out, self.capsule, root=ROOT, recipe=None)  # 不传配方
        i = C.info(self.capsule)
        self.assertEqual(i["recipe"]["source"], "captured")
        self.assertEqual(i["gaps"], [])

    def test_msys_broken_path_detected(self) -> None:
        self.assertTrue(C._broken_msys_path("D;C:/Users/x"))
        self.assertFalse(C._broken_msys_path("D:/score-corpus"))

    # ---------------------------------------------------------------- 重放

    def test_replay_signature_matches(self) -> None:
        out = self.base / "gen3"
        R.run([PY, str(GEN), "--out", str(out), "--title", "重放"], out)
        C.pack(out, self.capsule, root=ROOT,
               recipe=make_recipe("重放"),
               signature=("result.json",))
        r = C.replay(self.capsule, self.base / "replay", root=ROOT)
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["signatureChecked"], 1)
        self.assertEqual(r["mismatches"], [])
        # 产物确实重生成了（不是复用胶囊内的）
        self.assertTrue((self.base / "replay" / "replay-out" / "result.json").is_file())

    def test_replay_detects_changed_signature(self) -> None:
        # 封存时产物是 a=1；生成器（重放时）却出 a=2 → 必须报哈希不同。
        # 用两个不同的生成器脚本模拟「当时的代码」与「现在的代码」漂移。
        (self.art / "result.json").write_text('{"a":1}', encoding="utf-8")
        now_gen = self.base / "now_gen.py"
        now_gen.write_text(
            "import pathlib,sys\n"
            "out=sys.argv[sys.argv.index('--out')+1]\n"
            "p=pathlib.Path(out);p.mkdir(parents=True,exist_ok=True)\n"
            "(p/'result.json').write_text('{\"a\":2}')\n", encoding="utf-8")
        C.pack(self.art, self.capsule, root=ROOT,
               recipe=C.make_recipe([PY, str(now_gen), "--out", "{{OUT}}"], captured=True),
               signature=("result.json",))
        r = C.replay(self.capsule, self.base / "replay2", root=ROOT)
        self.assertFalse(r["ok"])
        self.assertTrue(any(x["reason"] == "哈希不同" for x in r["mismatches"]))

    # ---------------------------------------------------------------- 锚点

    def test_anchor_drift_reported(self) -> None:
        # 新仓可能还没有 commit（gitCommit 为空），显式给一个基线值再改它。
        seeded = C.compute_anchors(ROOT, ("tests/test_capsule.py",))
        seeded = dict(seeded, gitCommit="a" * 40)
        with mock.patch.object(C, "compute_anchors", return_value=seeded):
            C.pack(self.art, self.capsule, root=ROOT, recipe=make_recipe(),
                   anchor_globs=("tests/test_capsule.py",))
        changed = dict(seeded, gitCommit="0" * 40)
        with mock.patch.object(C, "compute_anchors", return_value=changed):
            r = C.verify(self.capsule, root=ROOT, check_anchors=True)
        self.assertFalse(r["ok"])
        self.assertIn("gitCommit", r["anchorDrift"])

    def test_manifest_is_versioned_json(self) -> None:
        C.pack(self.art, self.capsule, root=ROOT, recipe=make_recipe())
        with zipfile.ZipFile(self.capsule) as z:
            m = json.loads(z.read(C.MANIFEST))
            readme = z.read(C.README).decode("utf-8")
        self.assertEqual(m["capsuleVersion"], "1.0")
        self.assertIn("signature", m)
        self.assertIn("锚点", readme)


if __name__ == "__main__":
    unittest.main()

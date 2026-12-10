"""v1.1 判据：环境漂移如实报、参数随胶囊走且重放时还原。"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

from capsule import core as C
from capsule import environment as E
import capsule.run as R

ROOT = Path(__file__).resolve().parent.parent
GEN = ROOT / "examples" / "gen_demo.py"
PY = sys.executable


def base_env(**overrides):
    d = E.capture_environment(ROOT, installed={"alpha": "1.0", "beta": "2.0"})
    for k, v in overrides.items():
        # 让测试可用 installed={...} 简写注入安装清单
        d["installedPackages" if k == "installed" else k] = v
    return d


class EnvironmentTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.art = self.base / "art"
        self.art.mkdir()
        (self.art / "result.json").write_text('{"v":1}', encoding="utf-8")
        self.cap = self.base / "a.capsule"

    def tearDown(self):
        self.tmp.cleanup()

    def recipe(self):
        return C.make_recipe([PY, str(GEN), "--out", "{{OUT}}"], captured=True)

    # ---- 环境比对 ---------------------------------------------------------

    def test_python_minor_drift_is_critical(self):
        b = base_env()
        c = base_env()
        c["python"] = dict(b["python"], minor=b["python"]["minor"] + 1)
        r = E.compare_environment(b, c)
        self.assertTrue(any("次版本" in x for x in r["drift"]))
        self.assertTrue(r["drift"])

    def test_patch_and_platform_are_notes_only(self):
        b = base_env()
        c = base_env()
        c["python"] = dict(b["python"], micro=b["python"]["micro"] + 1,
                           version="9.9.9")
        c["platform"] = dict(b["platform"], machine="arm64")
        r = E.compare_environment(b, c)
        self.assertEqual(r["drift"], [])
        self.assertTrue(any("patch" in x for x in r["notes"]))
        self.assertTrue(any("架构" in x for x in r["notes"]))

    def test_declared_dependency_version_drift_critical(self):
        b = base_env()
        b["declaredDependencies"] = {"alpha": "==1.0"}
        c = base_env(installed={"alpha": "1.1", "beta": "2.0"})
        r = E.compare_environment(b, c)
        self.assertTrue(any("alpha" in x for x in r["drift"]))

    def test_undeclared_package_change_not_critical(self):
        b = base_env()
        c = base_env(installed={"alpha": "1.0", "beta": "9.9"})
        r = E.compare_environment(b, c)
        # beta 未声明且当前仍装了（只是版本变），不进 drift
        self.assertEqual(r["drift"], [])

    def test_parse_declared_requirements(self):
        text = "# comment\nrequests==2.31.0\nrich>=13.0  # inline\nflask[async]~=3.0\n-p extra.txt\n"
        d = E.parse_declared(text)
        self.assertEqual(d["requests"], "2.31.0")
        self.assertEqual(d["rich"], "13.0")
        self.assertIn("flask", d)
        self.assertNotIn("-p", d)

    # ---- 胶囊集成 ---------------------------------------------------------

    def test_pack_captures_environment_snapshot(self):
        env = base_env()
        C.pack(self.art, self.cap, root=ROOT, recipe=self.recipe(), environment=env)
        i = C.info(self.cap)
        self.assertIsNotNone(i["environment"])
        self.assertEqual(i["environment"]["installedCount"], 2)
        with zipfile.ZipFile(self.cap) as z:
            m = json.loads(z.read(C.MANIFEST))
        self.assertEqual(m["environment"]["installedPackages"]["alpha"], "1.0")

    def test_verify_env_detects_drift(self):
        env = base_env()
        C.pack(self.art, self.cap, root=ROOT, recipe=self.recipe(), environment=env)
        drifted = base_env()
        drifted["python"] = dict(env["python"], minor=env["python"]["minor"] + 1)
        from unittest import mock
        with mock.patch.object(E, "capture_environment", return_value=drifted):
            r = C.verify(self.cap, root=ROOT, check_environment=True)
        self.assertFalse(r["ok"])
        self.assertTrue(any("次版本" in x for x in r["envDrift"]))

    def test_verify_without_env_flag_ignores_environment(self):
        env = base_env()
        C.pack(self.art, self.cap, root=ROOT, recipe=self.recipe(), environment=env)
        drifted = base_env()
        drifted["python"] = dict(env["python"], minor=env["python"]["minor"] + 1)
        from unittest import mock
        with mock.patch.object(E, "capture_environment", return_value=drifted):
            r = C.verify(self.cap, root=ROOT, check_environment=False)
        self.assertTrue(r["ok"])  # 不查就不报，符合「opt-in」设计

    # ---- 参数入囊 ---------------------------------------------------------

    def test_param_auto_in_signature(self):
        (self.art / "params.json").write_text('{"page":"A2"}', encoding="utf-8")
        C.pack(self.art, self.cap, root=ROOT, recipe=self.recipe(),
               param_globs=("params.json",), signature=("result.json",))
        i = C.info(self.cap)
        self.assertEqual(i["parameters"], ["params.json"])
        self.assertIn("payload/params.json", i["signature"])

    def test_param_tamper_detected(self):
        (self.art / "params.json").write_text('{"page":"A2"}', encoding="utf-8")
        C.pack(self.art, self.cap, root=ROOT, recipe=self.recipe(),
               param_globs=("params.json",), signature=("result.json",))
        with zipfile.ZipFile(self.cap, "a") as z:
            z.writestr("payload/params.json", '{"page":"A4"}')
        r = C.verify(self.cap)
        self.assertFalse(r["ok"])
        self.assertIn("payload/params.json", r["mismatch"])

    def test_param_restored_on_replay(self):
        """生成器读 {{OUT}}/params.json，重放时参数先还原，能逐字节复现。"""
        out = self.base / "gen"
        gen = self.base / "param_gen.py"
        gen.write_text(
            "import json,pathlib,sys\n"
            "out=pathlib.Path(sys.argv[sys.argv.index('--out')+1])\n"
            "out.mkdir(parents=True,exist_ok=True)\n"
            "p=json.loads((out/'params.json').read_text(encoding='utf-8'))\n"
            "(out/'result.json').write_text(json.dumps(p,sort_keys=True))\n",
            encoding="utf-8")
        p = out / "params.json"
        out.mkdir()
        p.write_text('{"page":"A2","dpi":300}', encoding="utf-8")
        argv = [PY, str(gen), "--out", str(out)]
        rec = R.run(argv, out)
        self.assertEqual(rec["result"]["returnCode"], 0, rec["result"]["stderrTail"])
        C.pack(out, self.cap, root=ROOT, recipe=C.make_recipe(
            [PY, str(gen), "--out", "{{OUT}}"], captured=True),
            param_globs=("params.json",), signature=("result.json",),
            environment=base_env())
        r = C.replay(self.cap, self.base / "replay", root=ROOT)
        self.assertTrue(r["ok"], r)
        self.assertIn("params.json", r.get("parametersRestored", []))
        produced = json.loads((self.base / "replay" / "replay-out" / "result.json").read_text())
        self.assertEqual(produced, {"page": "A2", "dpi": 300})


if __name__ == "__main__":
    unittest.main()

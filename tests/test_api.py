"""0002: ochiq API va mustaqillik — yadro integratsiyalarni bilmaydi, adapter faqat sinovchi.api ni ishlatadi."""
import ast
import unittest

from helpers import ROOT, TmpHome

from sinovchi import api

ADAPTERS = ROOT / "adapters"


def sinovchi_imports(path):
    out = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.ImportFrom) and (node.module or "").startswith("sinovchi"):
            out |= {node.module} if node.module != "sinovchi" else {f"sinovchi.{a.name}" for a in node.names}
        elif isinstance(node, ast.Import):
            out |= {a.name for a in node.names if a.name.startswith("sinovchi")}
    return out


class ApiTest(TmpHome):
    def go_repo(self, name):
        r = self.tmp / name
        r.mkdir()
        (r / "go.mod").write_text(f"module example.invalid/{name}\n")
        return r

    def test_ac3_propose_keeps_every_repo(self):
        data = api.propose_config("demo", {"svc-a": self.go_repo("a"), "svc-b": self.go_repo("b")})
        self.assertEqual(list(data["repos"]), ["svc-a", "svc-b"])
        self.assertEqual({k: v["repo"] for k, v in data["kinds"].items()}, {
            "be.unit": "svc-a", "be.static": "svc-a", "be.unit:svc-b": "svc-b", "be.static:svc-b": "svc-b"})
        cfg = api.load_config(api.write_config(data, self.tmp / "c.toml", header="test"))
        self.assertEqual({k.kind for k in cfg.kinds.values()}, {"be.unit", "be.static"})

    def test_write_config_rejects_invalid(self):
        bad = {"project": {"name": "Yomon Nom"}}
        with self.assertRaises(api.ConfigError):
            api.write_config(bad, self.tmp / "x.toml")
        self.assertFalse((self.tmp / "x.toml").exists())

    def test_public_names_exist(self):
        for name in api.__all__:
            self.assertTrue(hasattr(api, name), name)
        self.assertEqual(api.API_VERSION, 1)


class IndependenceTest(unittest.TestCase):
    def test_ac4_core_does_not_know_integrations(self):
        for f in (ROOT / "sinovchi").rglob("*.py"):
            low = f.read_text(encoding="utf-8").lower()
            for bad in ("loyihachi", "loyihaçi", "adapters", "project.json", "state.db"):
                self.assertNotIn(bad, low, f"{f.relative_to(ROOT)}: {bad}")

    @unittest.skipUnless(ADAPTERS.is_dir(), "adapters/ yo'q — yadro alohida")
    def test_ac2_adapters_use_only_public_api(self):
        for f in ADAPTERS.rglob("*.py"):
            self.assertLessEqual(sinovchi_imports(f), {"sinovchi.api"}, f.relative_to(ROOT))

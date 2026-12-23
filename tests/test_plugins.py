"""0003: plagin reyestri — ichki plaginlar, tashqi (foydalanuvchi/paket) plaginlar, xavfsizlik."""
import unittest

from helpers import TmpHome

from sinovchi import plugins


class BuiltinPluginsTest(TmpHome):
    def test_builtin_registry_is_clean_and_complete(self):
        reg = plugins.load(include_external=False)
        self.assertEqual(reg.problems, [])
        self.assertEqual(reg.stack_names(),
                         ["gradle", "maven", "flutter", "web", "node", "go", "rust", "dotnet", "swift", "python"])
        self.assertTrue({"exit", "junit", "flutter", "dart-analyze", "checkstyle", "sarif", "unittest", "pytest", "ruff",
                         "jest-json", "eslint", "go-test", "cargo", "clippy", "trx", "swift"} <= set(reg.parsers()))
        for p in reg.plugins.values():
            self.assertEqual(p.source, "builtin")

    def test_every_builtin_function_exists(self):
        """`plugins check` ning ichki plaginlar uchun ekvivalenti: barcha funksiyalar modulda bor."""
        reg = plugins.load(include_external=False)
        for p in reg.plugins.values():
            names = [s["function"] for s in p.parsers.values() if s.get("function")]
            names += [s["post"] for s in p.parsers.values() if s.get("post")]
            names += [s["function"] for s in list(p.checks.values()) + list(p.exporters.values())]
            if p.stack and p.stack["function"]:
                names.append(p.stack["function"])
            for n in names:
                self.assertTrue(callable(plugins.function(p, n)), f"{p.name}.{n}")


if __name__ == "__main__":
    unittest.main()

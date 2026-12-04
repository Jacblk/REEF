"""The offline core suite discovers every current runtime module without running it."""

from pathlib import Path
import subprocess
import sys
import unittest


class CoreSuiteDiscoveryTests(unittest.TestCase):
    def test_core_suite_includes_all_runtime_module_checks(self):
        root = Path(__file__).resolve().parents[2]
        result = subprocess.run([sys.executable, "-B", str(root / "tools" / "run_tests.py"),
                                 "--suite", "core", "--list"], cwd=root,
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        names = result.stdout.splitlines()
        for module in ("capabilities", "members", "memories", "brains", "habitats", "core"):
            with self.subTest(module=module):
                self.assertTrue(any(name.startswith("tests." + module + ".") for name in names),
                                "Missing runtime module: " + module)


if __name__ == "__main__":
    unittest.main()

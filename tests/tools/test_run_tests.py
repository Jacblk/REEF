"""Suite discovery stays offline and does not run the selected tests."""

from pathlib import Path
import subprocess
import sys
import unittest


class CoreSuiteDiscoveryTests(unittest.TestCase):
    def listed(self, *arguments):
        root = Path(__file__).resolve().parents[2]
        result = subprocess.run([sys.executable, "-B", str(root / "tools" / "run_tests.py"),
                                 *arguments, "--list"], cwd=root,
                                capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        return result.stdout.splitlines()

    def test_core_suite_includes_all_runtime_module_checks(self):
        names = self.listed("--suite", "core")
        for module in ("capabilities", "members", "memories", "brains", "habitats", "core"):
            with self.subTest(module=module):
                self.assertTrue(any(name.startswith("tests." + module + ".") for name in names),
                                "Missing runtime module: " + module)
        self.assertFalse(any(name.startswith("tests.experiments.") or name.startswith("tests.verification.")
                             or name.startswith("tests.tools.") for name in names))

    def test_default_suite_is_product_code_and_repository_checks(self):
        names = self.listed()
        product = self.listed("--suite", "product")
        self.assertEqual(names, product)
        for prefix in ("tests.capabilities.", "tests.members.", "tests.memories.", "tests.brains.",
                       "tests.habitats.", "tests.core.", "tests.tools."):
            with self.subTest(prefix=prefix):
                self.assertTrue(any(name.startswith(prefix) for name in names), prefix)
        self.assertFalse(any(name.startswith("tests.experiments.") or name.startswith("tests.verification.")
                             for name in names))

    def test_archive_is_opt_in_and_all_covers_product_plus_archive(self):
        product = set(self.listed("--suite", "product"))
        archive = set(self.listed("--suite", "archive"))
        everything = set(self.listed("--suite", "all"))
        self.assertTrue(any(name.startswith("tests.experiments.legacy.") for name in archive))
        self.assertTrue(any(name.startswith("tests.experiments.task_lifecycle.") for name in archive))
        self.assertTrue(any(name.startswith("tests.verification.") for name in archive))
        self.assertFalse(product & archive)
        self.assertEqual(product | archive, everything)

    def test_existing_suite_names_still_resolve(self):
        experiments = self.listed("--suite", "experiments")
        verification = self.listed("--suite", "verification")
        repository = self.listed("--suite", "repository")
        self.assertTrue(any(name.startswith("tests.experiments.legacy.") for name in experiments))
        self.assertTrue(any(name.startswith("tests.experiments.task_lifecycle.") for name in experiments))
        self.assertTrue(any(name.startswith("tests.verification.") for name in verification))
        self.assertTrue(any(name.startswith("tests.tools.") for name in repository))
        self.assertFalse(any(name.startswith("tests.core.") for name in repository))


if __name__ == "__main__":
    unittest.main()

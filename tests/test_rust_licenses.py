import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "packaging"))

from rust_licenses import problems, satisfiable, shipped_crates  # noqa: E402


class ExpressionTests(unittest.TestCase):
    def test_permissive_and_compatible_licences_pass(self):
        for expression in ["MIT", "MIT OR Apache-2.0", "MIT/Apache-2.0", "Apache-2.0 / MIT",
                           "(MIT OR Apache-2.0) AND Unicode-3.0", "Apache-2.0 WITH LLVM-exception", "MPL-2.0"]:
            self.assertTrue(satisfiable(expression), expression)

    def test_an_or_needs_one_allowed_side_and_an_and_needs_both(self):
        self.assertTrue(satisfiable("SSPL-1.0 OR MIT"))
        self.assertFalse(satisfiable("SSPL-1.0 AND MIT"))
        self.assertFalse(satisfiable("GPL-2.0-only"))
        self.assertFalse(satisfiable("Apache-2.0 WITH Commons-Clause"))
        self.assertFalse(satisfiable(""))
        with self.assertRaises(ValueError):
            satisfiable("(MIT OR Apache-2.0")

    def test_problems_name_the_crates(self):
        found = problems({"MIT": [("a", "1")], "": [("b", "2")], "BUSL-1.1": [("c", "3")]})
        self.assertEqual(len(found), 2)
        self.assertIn("b 2", found[0])
        self.assertIn("c 3", found[1])


class ShippedTests(unittest.TestCase):
    def test_dev_dependencies_are_left_out(self):
        metadata = {
            "packages": [{"name": "sonara-desktop", "id": "root"}, {"name": "a", "id": "a"}, {"name": "t", "id": "t"}, {"name": "b", "id": "b"}],
            "resolve": {"nodes": [
                {"id": "root", "deps": [{"pkg": "a", "dep_kinds": [{"kind": None}]}, {"pkg": "t", "dep_kinds": [{"kind": "dev"}]}]},
                {"id": "a", "deps": [{"pkg": "b", "dep_kinds": [{"kind": "build"}]}]},
                {"id": "t", "deps": []},
                {"id": "b", "deps": []},
            ]},
        }
        self.assertEqual(shipped_crates(metadata), {"a", "b"})


if __name__ == "__main__":
    unittest.main()

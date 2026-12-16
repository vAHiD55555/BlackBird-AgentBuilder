import unittest

from guardian.scripts_guard import digest, static_check


class StaticCheckTests(unittest.TestCase):
    def test_clean_code_passes(self):
        result = static_check("import statistics\n\ndef score(xs):\n    return statistics.fmean(xs)\n")
        self.assertTrue(result["ok"], result["findings"])

    def test_empty_code_fails(self):
        self.assertFalse(static_check("   ")["ok"])

    def test_syntax_error_fails(self):
        result = static_check("def broken(:\n")
        self.assertFalse(result["ok"])

    def test_os_import_rejected(self):
        result = static_check("import os\nos.system('ls')\n")
        self.assertFalse(result["ok"])
        self.assertTrue(any("os" in finding for finding in result["findings"]))

    def test_subprocess_rejected(self):
        self.assertFalse(static_check("from subprocess import run\n")["ok"])

    def test_eval_and_open_rejected(self):
        self.assertFalse(static_check("eval('1+1')")["ok"])
        self.assertFalse(static_check("open('/etc/passwd')")["ok"])

    def test_dunder_escape_rejected(self):
        self.assertFalse(static_check("x = ().__class__.__bases__")["ok"])

    def test_digest_is_stable(self):
        self.assertEqual(digest("x = 1\n"), digest("x = 1\n"))
        self.assertNotEqual(digest("x = 1\n"), digest("x = 2\n"))

    def test_oversized_code_rejected(self):
        self.assertFalse(static_check("#" * 25000)["ok"])


if __name__ == "__main__":
    unittest.main()

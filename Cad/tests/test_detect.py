import unittest

from hellobluegk_cad.detect import detect_cadquery


class CadQueryDetectionTests(unittest.TestCase):
    def test_detect_reports_interpreter_and_availability(self) -> None:
        status = detect_cadquery()
        self.assertIn("python_executable", status)
        self.assertIn("cadquery_available", status)
        if status["cadquery_available"]:
            self.assertTrue(status["ok"])
            self.assertEqual(status["code"], "CADQUERY_AVAILABLE")
            self.assertTrue(status["cadquery_version"])
        else:
            self.assertFalse(status["ok"])
            self.assertEqual(status["code"], "CADQUERY_MISSING")


if __name__ == "__main__":
    unittest.main()

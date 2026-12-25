import unittest

from hellobluegk_cad.errors import CadError
from hellobluegk_cad.units import convert_length, convert_volume


class UnitConversionTests(unittest.TestCase):
    def test_fifty_millimetres_is_five_hundredths_of_a_metre(self) -> None:
        self.assertEqual(convert_length(50.0, "mm", "m"), 0.05)

    def test_cube_volume_converts_from_cubic_millimetres(self) -> None:
        self.assertEqual(convert_volume(125000.0, "mm3", "m3"), 0.000125)

    def test_unknown_length_unit_reports_a_structured_error(self) -> None:
        with self.assertRaises(CadError) as raised:
            convert_length(1.0, "inch", "mm")
        self.assertEqual(raised.exception.code, "UNKNOWN_LENGTH_UNIT")
        payload = raised.exception.to_dict()
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["code"], "UNKNOWN_LENGTH_UNIT")


if __name__ == "__main__":
    unittest.main()

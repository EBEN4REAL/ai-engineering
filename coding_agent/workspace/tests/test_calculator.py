import unittest
from calculator import divide


class CalculatorTests(unittest.TestCase):
    def test_regular_division(self):
        self.assertEqual(divide(8, 2), 4)

    def test_zero_denominator(self):
        with self.assertRaises(ValueError):
            divide(8, 0)


if __name__ == '__main__':
    unittest.main()

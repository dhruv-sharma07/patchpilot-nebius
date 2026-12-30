import unittest

from cart.pricing import apply_discount, apply_tax, split_bill


class PricingTests(unittest.TestCase):
    def test_apply_discount_normal(self) -> None:
        self.assertEqual(apply_discount(200.0, 15.0), 170.0)

    def test_apply_discount_clamped_bounds(self) -> None:
        self.assertEqual(apply_discount(100.0, 150.0), 0.0)
        self.assertEqual(apply_discount(100.0, -20.0), 100.0)

    def test_apply_tax_precision(self) -> None:
        self.assertEqual(apply_tax(99.5, 0.18), 117.41)

    def test_split_bill_valid(self) -> None:
        self.assertEqual(split_bill(100.0, 3), 33.33)

    def test_split_bill_rejects_zero(self) -> None:
        with self.assertRaises(ValueError):
            split_bill(100.0, 0)


if __name__ == "__main__":
    unittest.main()

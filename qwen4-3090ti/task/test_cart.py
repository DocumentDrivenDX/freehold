import unittest
from cart import subtotal

class CartTests(unittest.TestCase):
    def test_empty(self):
        self.assertEqual(subtotal([]), 0)
    def test_multiple_quantities(self):
        self.assertEqual(subtotal([
            {'unit_price': 7, 'quantity': 3},
            {'unit_price': 11, 'quantity': 2},
        ]), 43)
    def test_zero_quantity(self):
        self.assertEqual(subtotal([{'unit_price': 8, 'quantity': 0}]), 0)

if __name__ == '__main__':
    unittest.main()

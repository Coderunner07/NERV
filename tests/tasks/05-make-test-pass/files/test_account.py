import unittest
from account import Account


class AccountTest(unittest.TestCase):
    def test_withdraw(self):
        a = Account(10)
        a.withdraw(4)
        self.assertEqual(a.balance, 6)

    def test_overdraw_rejected(self):
        a = Account(5)
        with self.assertRaises(ValueError):
            a.withdraw(6)
        self.assertEqual(a.balance, 5)

    def test_negative_deposit_rejected(self):
        with self.assertRaises(ValueError):
            Account().deposit(-1)

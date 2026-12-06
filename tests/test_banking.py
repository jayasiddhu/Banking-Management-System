import sqlite3
import tempfile
import unittest
from pathlib import Path

from app import Bank, BankingError, format_amount, parse_amount


class BankingTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.bank = Bank(Path(self.temp_dir.name) / "test.db")
        self.customer_id, self.account = self.bank.register(
            "Asha Customer", "555-0100", "asha", "correct-horse"
        )
        self.recipient_id, self.recipient_account = self.bank.register(
            "Ravi Recipient", "555-0101", "ravi", "another-horse"
        )

    def tearDown(self):
        self.bank.close()
        self.temp_dir.cleanup()

    def test_registration_authentication_and_account_creation(self):
        self.assertEqual(self.bank.authenticate("ASHA", "correct-horse"), self.customer_id)
        with self.assertRaises(BankingError):
            self.bank.authenticate("asha", "wrong-password")
        self.assertEqual(len(self.bank.accounts(self.customer_id)), 1)
        self.assertEqual(len(self.bank.create_account(self.customer_id)), 12)

    def test_deposit_withdraw_and_balance_use_exact_paise(self):
        self.bank.deposit(self.customer_id, self.account, parse_amount("125.40"))
        self.bank.withdraw(self.customer_id, self.account, parse_amount("25.10"))
        self.assertEqual(self.bank.balance(self.customer_id, self.account), 10_030)
        self.assertEqual(format_amount(10_030), "100.30")

    def test_failed_withdrawal_does_not_create_transaction(self):
        with self.assertRaises(BankingError):
            self.bank.withdraw(self.customer_id, self.account, 1)
        self.assertEqual(self.bank.balance(self.customer_id, self.account), 0)
        self.assertEqual(self.bank.transactions(self.customer_id), [])

    def test_transfer_requires_beneficiary_and_updates_both_balances(self):
        self.bank.deposit(self.customer_id, self.account, 5_000)
        with self.assertRaises(BankingError):
            self.bank.transfer(self.customer_id, self.account, self.recipient_account, 1_000)
        self.bank.add_beneficiary(self.customer_id, "Ravi", self.recipient_account)
        self.bank.transfer(self.customer_id, self.account, self.recipient_account, 1_250)
        self.assertEqual(self.bank.balance(self.customer_id, self.account), 3_750)
        self.assertEqual(self.bank.balance(self.recipient_id, self.recipient_account), 1_250)
        self.assertEqual(len(self.bank.transactions(self.customer_id, limit=5)), 2)

    def test_failed_transfer_leaves_both_accounts_and_history_unchanged(self):
        self.bank.add_beneficiary(self.customer_id, "Ravi", self.recipient_account)
        with self.assertRaises(BankingError):
            self.bank.transfer(self.customer_id, self.account, self.recipient_account, 1)
        self.assertEqual(self.bank.balance(self.customer_id, self.account), 0)
        self.assertEqual(self.bank.balance(self.recipient_id, self.recipient_account), 0)
        self.assertEqual(self.bank.transactions(self.customer_id), [])

    def test_duplicate_beneficiary_and_cross_customer_balance_are_rejected(self):
        self.bank.add_beneficiary(self.customer_id, "Ravi", self.recipient_account)
        with self.assertRaises(sqlite3.IntegrityError):
            self.bank.add_beneficiary(self.customer_id, "Ravi again", self.recipient_account)
        with self.assertRaises(BankingError):
            self.bank.balance(self.customer_id, self.recipient_account)

    def test_amount_validation_rejects_zero_and_fractional_paise(self):
        for value in ("0", "-2", "1.001", "NaN", "not money"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                parse_amount(value)


if __name__ == "__main__":
    unittest.main()

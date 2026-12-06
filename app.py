import getpass
import hashlib
import hmac
import logging
import os
import secrets
import sqlite3
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path


DATABASE_PATH = Path(__file__).with_name("banking.db")
SCHEMA_PATH = Path(__file__).with_name("schema.sql")
LOG_PATH = Path(__file__).with_name("app.log")
PASSWORD_ITERATIONS = 310_000
LOGGER = logging.getLogger("banking")
LOGGER.addHandler(logging.NullHandler())
LOGGER.propagate = False


def configure_logging(log_path=LOG_PATH):
    level_name = os.getenv("BANKING_LOG_LEVEL", "INFO").upper()
    level = logging.getLevelName(level_name)
    if not isinstance(level, int):
        raise ValueError("BANKING_LOG_LEVEL must be DEBUG, INFO, WARNING, ERROR, or CRITICAL.")

    formatter = logging.Formatter(
        "%(asctime)s %(levelname)s %(name)s - %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    for handler in LOGGER.handlers[:]:
        LOGGER.removeHandler(handler)
        handler.close()

    LOGGER.setLevel(level)
    LOGGER.propagate = False
    for handler in (logging.FileHandler(log_path, encoding="utf-8"), logging.StreamHandler()):
        handler.setFormatter(formatter)
        LOGGER.addHandler(handler)
    return LOGGER


class BankingError(Exception):
    """Raised when a banking operation cannot be completed."""


def parse_amount(value):
    try:
        amount = Decimal(value)
    except (InvalidOperation, ValueError):
        raise ValueError("Enter a valid amount, for example 25.00.") from None

    if not amount.is_finite() or amount <= 0 or amount * 100 != (amount * 100).to_integral_value():
        raise ValueError("Amount must be positive and have no more than two decimal places.")
    return int(amount * 100)


def format_amount(amount_paise):
    return f"{amount_paise // 100}.{amount_paise % 100:02d}"


def hash_password(password):
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt, PASSWORD_ITERATIONS
    )
    return f"pbkdf2_sha256${PASSWORD_ITERATIONS}${salt.hex()}${digest.hex()}"


def verify_password(password, encoded):
    try:
        algorithm, iterations, salt_hex, digest_hex = encoded.split("$")
        if algorithm != "pbkdf2_sha256":
            return False
        digest = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), int(iterations)
        )
        return hmac.compare_digest(digest.hex(), digest_hex)
    except (ValueError, TypeError):
        return False


class Bank:
    def __init__(self, database_path=DATABASE_PATH):
        LOGGER.debug("Opening SQLite database and initializing schema")
        self.connection = sqlite3.connect(database_path)
        self.connection.row_factory = sqlite3.Row
        self.connection.execute("PRAGMA foreign_keys = ON")
        self.connection.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
        LOGGER.info("Database connection ready")

    def close(self):
        self.connection.close()
        LOGGER.info("Database connection closed")

    @staticmethod
    def _timestamp():
        return datetime.now(timezone.utc).isoformat(timespec="seconds")

    def _new_account_number(self):
        while True:
            account_number = str(secrets.randbelow(900_000_000_000) + 100_000_000_000)
            exists = self.connection.execute(
                "SELECT 1 FROM accounts WHERE account_number = ?", (account_number,)
            ).fetchone()
            if not exists:
                return account_number

    def register(self, name, phone, username, password):
        LOGGER.info("Starting customer registration")
        name, phone = name.strip(), phone.strip()
        username = username.strip().lower()
        if not name or not phone or not username:
            raise ValueError("Name, phone, and username are required.")
        if len(password) < 8:
            raise ValueError("Password must contain at least 8 characters.")

        with self.connection:
            LOGGER.debug("Creating customer and login records")
            customer_id = self.connection.execute(
                "INSERT INTO customers (name, phone) VALUES (?, ?)",
                (name, phone),
            ).lastrowid
            self.connection.execute(
                "INSERT INTO users (customer_id, username, password_hash) VALUES (?, ?, ?)",
                (customer_id, username, hash_password(password)),
            )
            account_number = self._new_account_number()
            self.connection.execute(
                "INSERT INTO accounts (account_number, customer_id, balance_paise) VALUES (?, ?, 0)",
                (account_number, customer_id),
            )
        LOGGER.info("Customer registration completed with an initial account")
        return customer_id, account_number

    def authenticate(self, username, password):
        LOGGER.debug("Looking up login credentials")
        user = self.connection.execute(
            "SELECT customer_id, password_hash FROM users WHERE username = ?",
            (username.strip().lower(),),
        ).fetchone()
        if user is None or not verify_password(password, user["password_hash"]):
            LOGGER.warning("Authentication failed")
            raise BankingError("Invalid username or password.")
        LOGGER.info("Authentication succeeded")
        return user["customer_id"]

    def create_account(self, customer_id):
        LOGGER.info("Creating an additional account")
        account_number = self._new_account_number()
        with self.connection:
            self.connection.execute(
                "INSERT INTO accounts (account_number, customer_id, balance_paise) VALUES (?, ?, 0)",
                (account_number, customer_id),
            )
        LOGGER.info("Additional account created")
        return account_number

    def accounts(self, customer_id):
        LOGGER.debug("Loading customer accounts")
        return self.connection.execute(
            "SELECT account_number, balance_paise FROM accounts WHERE customer_id = ? ORDER BY account_number",
            (customer_id,),
        ).fetchall()

    def _owned_account(self, customer_id, account_number):
        account = self.connection.execute(
            "SELECT account_number, balance_paise FROM accounts "
            "WHERE account_number = ? AND customer_id = ?",
            (account_number.strip(), customer_id),
        ).fetchone()
        if account is None:
            raise BankingError("That account does not belong to your profile.")
        return account

    def balance(self, customer_id, account_number):
        LOGGER.info("Checking account balance")
        balance = self._owned_account(customer_id, account_number)["balance_paise"]
        LOGGER.debug("Balance lookup completed")
        return balance

    def deposit(self, customer_id, account_number, amount_paise):
        LOGGER.info("Starting deposit")
        self._owned_account(customer_id, account_number)
        with self.connection:
            LOGGER.debug("Updating balance and recording deposit")
            self.connection.execute(
                "UPDATE accounts SET balance_paise = balance_paise + ? WHERE account_number = ?",
                (amount_paise, account_number.strip()),
            )
            self.connection.execute(
                "INSERT INTO transactions (transaction_type, to_account, amount_paise, created_at) "
                "VALUES ('DEPOSIT', ?, ?, ?)",
                (account_number.strip(), amount_paise, self._timestamp()),
            )
        LOGGER.info("Deposit completed")

    def withdraw(self, customer_id, account_number, amount_paise):
        LOGGER.info("Starting withdrawal")
        self._owned_account(customer_id, account_number)
        with self.connection:
            LOGGER.debug("Checking available funds and updating balance")
            result = self.connection.execute(
                "UPDATE accounts SET balance_paise = balance_paise - ? "
                "WHERE account_number = ? AND customer_id = ? AND balance_paise >= ?",
                (amount_paise, account_number.strip(), customer_id, amount_paise),
            )
            if result.rowcount != 1:
                LOGGER.warning("Withdrawal declined because funds are insufficient")
                raise BankingError("Insufficient funds.")
            LOGGER.debug("Recording withdrawal")
            self.connection.execute(
                "INSERT INTO transactions (transaction_type, from_account, amount_paise, created_at) "
                "VALUES ('WITHDRAWAL', ?, ?, ?)",
                (account_number.strip(), amount_paise, self._timestamp()),
            )
        LOGGER.info("Withdrawal completed")

    def add_beneficiary(self, customer_id, name, account_number):
        LOGGER.info("Starting beneficiary registration")
        name = name.strip()
        account_number = account_number.strip()
        if not name:
            raise ValueError("Beneficiary name is required.")
        target = self.connection.execute(
            "SELECT customer_id FROM accounts WHERE account_number = ?", (account_number,)
        ).fetchone()
        if target is None:
            raise BankingError("The destination account does not exist.")
        if target["customer_id"] == customer_id:
            raise BankingError("You cannot add your own account as a beneficiary.")
        with self.connection:
            self.connection.execute(
                "INSERT INTO beneficiaries (customer_id, name, account_number) VALUES (?, ?, ?)",
                (customer_id, name, account_number),
            )
        LOGGER.info("Beneficiary registration completed")

    def transfer(self, customer_id, from_account, to_account, amount_paise):
        LOGGER.info("Starting fund transfer")
        from_account, to_account = from_account.strip(), to_account.strip()
        self._owned_account(customer_id, from_account)
        beneficiary = self.connection.execute(
            "SELECT 1 FROM beneficiaries WHERE customer_id = ? AND account_number = ?",
            (customer_id, to_account),
        ).fetchone()
        if beneficiary is None:
            raise BankingError("Add this destination as a beneficiary before transferring.")
        if from_account == to_account:
            raise BankingError("You cannot transfer money to the same account.")

        with self.connection:
            LOGGER.debug("Checking funds and updating both account balances")
            result = self.connection.execute(
                "UPDATE accounts SET balance_paise = balance_paise - ? "
                "WHERE account_number = ? AND customer_id = ? AND balance_paise >= ?",
                (amount_paise, from_account, customer_id, amount_paise),
            )
            if result.rowcount != 1:
                LOGGER.warning("Transfer declined because funds are insufficient")
                raise BankingError("Insufficient funds.")
            self.connection.execute(
                "UPDATE accounts SET balance_paise = balance_paise + ? WHERE account_number = ?",
                (amount_paise, to_account),
            )
            self.connection.execute(
                "INSERT INTO transactions "
                "(transaction_type, from_account, to_account, amount_paise, created_at) "
                "VALUES ('TRANSFER', ?, ?, ?, ?)",
                (from_account, to_account, amount_paise, self._timestamp()),
            )
        LOGGER.info("Fund transfer completed")

    def transactions(self, customer_id, limit=None):
        LOGGER.debug("Loading transaction history")
        query = (
            "SELECT transaction_type, from_account, to_account, amount_paise, created_at "
            "FROM transactions "
            "WHERE from_account IN (SELECT account_number FROM accounts WHERE customer_id = ?) "
            "OR to_account IN (SELECT account_number FROM accounts WHERE customer_id = ?) "
            "ORDER BY id DESC"
        )
        parameters = [customer_id, customer_id]
        if limit is not None:
            query += " LIMIT ?"
            parameters.append(limit)
        rows = self.connection.execute(query, parameters).fetchall()
        LOGGER.debug("Loaded %s transaction records", len(rows))
        return rows


def prompt_amount():
    return parse_amount(input("Amount: ").strip())


def print_transactions(rows):
    if not rows:
        print("No transactions yet.")
        return
    for row in rows:
        print(
            f"{row['created_at']} | {row['transaction_type']} | "
            f"from: {row['from_account'] or '-'} | to: {row['to_account'] or '-'} | "
            f"{format_amount(row['amount_paise'])}"
        )


def customer_menu(bank, customer_id):
    actions = {
        "1": "Create another account",
        "2": "Deposit",
        "3": "Withdraw",
        "4": "Add beneficiary",
        "5": "Transfer",
        "6": "Mini statement",
        "7": "Transaction history",
        "8": "Balance enquiry",
        "9": "List accounts",
        "0": "Log out",
    }
    while True:
        print("\n" + "\n".join(f"{key}. {label}" for key, label in actions.items()))
        choice = input("Choose an option: ").strip()
        LOGGER.debug("Customer menu selected option %s", choice)
        try:
            if choice == "0":
                return
            if choice == "1":
                print("New account:", bank.create_account(customer_id))
            elif choice == "2":
                bank.deposit(customer_id, input("Account number: "), prompt_amount())
                print("Deposit successful.")
            elif choice == "3":
                bank.withdraw(customer_id, input("Account number: "), prompt_amount())
                print("Withdrawal successful.")
            elif choice == "4":
                name = input("Beneficiary name: ")
                account = input("Beneficiary account number: ")
                bank.add_beneficiary(customer_id, name, account)
                print("Beneficiary added.")
            elif choice == "5":
                source = input("From account number: ")
                destination = input("Beneficiary account number: ")
                bank.transfer(customer_id, source, destination, prompt_amount())
                print("Transfer successful.")
            elif choice == "6":
                print_transactions(bank.transactions(customer_id, limit=5))
            elif choice == "7":
                print_transactions(bank.transactions(customer_id))
            elif choice == "8":
                account = input("Account number: ")
                print("Balance:", format_amount(bank.balance(customer_id, account)))
            elif choice == "9":
                for account in bank.accounts(customer_id):
                    print(f"{account['account_number']} | {format_amount(account['balance_paise'])}")
            else:
                print("Choose a listed option.")
        except (BankingError, ValueError, sqlite3.IntegrityError) as error:
            LOGGER.warning("Customer menu action failed: %s", error)
            print("Error:", error)


def main():
    configure_logging()
    LOGGER.info("Starting Banking Management System")
    bank = Bank()
    try:
        while True:
            print("\nBanking Management System\n1. Register\n2. Log in\n0. Exit")
            choice = input("Choose an option: ").strip()
            try:
                if choice == "0":
                    return
                if choice == "1":
                    name = input("Full name: ")
                    phone = input("Phone: ")
                    username = input("Username: ")
                    password = getpass.getpass("Password (at least 8 characters): ")
                    customer_id, account_number = bank.register(name, phone, username, password)
                    print("Registration successful. Your first account:", account_number)
                    customer_menu(bank, customer_id)
                elif choice == "2":
                    username = input("Username: ")
                    password = getpass.getpass("Password: ")
                    customer_id = bank.authenticate(username, password)
                    customer_menu(bank, customer_id)
                else:
                    print("Choose a listed option.")
            except (BankingError, ValueError, sqlite3.IntegrityError) as error:
                LOGGER.warning("Main menu action failed: %s", error)
                print("Error:", error)
    finally:
        bank.close()
        LOGGER.info("Banking Management System stopped")


if __name__ == "__main__":
    main()

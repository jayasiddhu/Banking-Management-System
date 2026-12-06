# Banking Management System

A small, dependency-free banking application built with Python and SQLite. It
provides a text-based menu and stores data in `banking.db` beside `app.py`.

## Requirements

- Python 3.10 or later

## Run

From this directory:

```powershell
python app.py
```

Register a customer to create their first account, then use the menu to create
more accounts, deposit or withdraw funds, add beneficiaries, transfer money,
view a five-entry mini statement or full transaction history, and check balances.
The first run creates the database and its tables automatically.

## Application logs

The app writes a readable flow trace to `app.log` and also shows log messages
in the terminal. By default, `INFO` messages show startup, authentication,
banking operations, and success or failure; set `BANKING_LOG_LEVEL=DEBUG` to
see additional steps such as database and transaction processing.

```powershell
$env:BANKING_LOG_LEVEL = "DEBUG"
python app.py
```

Logs intentionally omit passwords, usernames, customer details, account
numbers, and transaction amounts.

## Data and safety

The SQLite schema is in `schema.sql` and includes `customers`, `accounts`,
`transactions`, `beneficiaries`, and `users`. Amounts are stored as integer
paise to avoid floating-point rounding; enter amounts with at most two decimal
places. Passwords are stored as salted PBKDF2 hashes. Withdrawals and transfers
are committed atomically, and transfers require a saved beneficiary.

This is an educational example, not production banking software. It does not
include regulatory controls, encryption at rest, audit infrastructure, or
deployment hardening.

## Run tests

```powershell
python -m unittest discover -s tests -v
```

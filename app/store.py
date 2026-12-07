from __future__ import annotations

from dataclasses import replace
from datetime import date
from decimal import Decimal
from threading import RLock

from .errors import ValidationError
from .models import Account, Session, Transaction, TransactionType


SESSIONS = {
    "admin-empresa-a": Session(
        token="admin-empresa-a",
        user_name="Ana Administradora",
        company_id="company-a",
        permissions=frozenset({"accounts.read", "transactions.read", "transactions.write"}),
    ),
    "consulta-empresa-a": Session(
        token="consulta-empresa-a",
        user_name="Carlos Consulta",
        company_id="company-a",
        permissions=frozenset({"accounts.read", "transactions.read"}),
    ),
    "admin-empresa-b": Session(
        token="admin-empresa-b",
        user_name="Beatriz Administradora",
        company_id="company-b",
        permissions=frozenset({"accounts.read", "transactions.read", "transactions.write"}),
    ),
    "sin-lectura-empresa-a": Session(
        token="sin-lectura-empresa-a",
        user_name="Samuel Sin Permiso",
        company_id="company-a",
        permissions=frozenset(),
    ),
}


def _seed_accounts() -> list[Account]:
    return [
        Account("account-a-bank", "company-a", "Banco", Decimal("1000.00")),
        Account("account-a-cash", "company-a", "Caja", Decimal("100.00")),
        Account("account-a-savings", "company-a", "Ahorro", Decimal("0.00")),
        Account(
            "account-a-closed",
            "company-a",
            "Cuenta cerrada",
            Decimal("300.00"),
            is_active=False,
        ),
        Account("account-b-private", "company-b", "Cuenta privada B", Decimal("5000.00")),
    ]


def _seed_transactions() -> list[Transaction]:
    return [
        # Movimiento anterior al período principal: debe formar parte del saldo inicial.
        Transaction(
            "tx-prior",
            "account-a-bank",
            date(2026, 10, 31),
            "INCOME",
            Decimal("200.00"),
        ),
        Transaction(
            "tx-1",
            "account-a-bank",
            date(2026, 11, 1),
            "INCOME",
            Decimal("300.00"),
        ),
        Transaction(
            "tx-2",
            "account-a-bank",
            date(2026, 11, 2),
            "EXPENSE",
            Decimal("100.00"),
        ),
        # Este movimiento debe excluirse de todos los cálculos.
        Transaction(
            "tx-inactive",
            "account-a-bank",
            date(2026, 11, 3),
            "INCOME",
            Decimal("9999.00"),
            is_active=False,
        ),
        Transaction(
            "tx-3",
            "account-a-bank",
            date(2026, 11, 4),
            "INCOME",
            Decimal("50.00"),
        ),
        Transaction(
            "tx-cash-1",
            "account-a-cash",
            date(2026, 11, 2),
            "EXPENSE",
            Decimal("150.00"),
        ),
        Transaction(
            "tx-company-b",
            "account-b-private",
            date(2026, 11, 2),
            "INCOME",
            Decimal("2500.00"),
        ),
    ]


class Store:
    """Almacén en memoria determinista para que el examen no dependa de Docker."""

    def __init__(self) -> None:
        self._lock = RLock()
        self.reset()

    def reset(self) -> None:
        with self._lock:
            self.accounts = _seed_accounts()
            self.transactions = _seed_transactions()
            self._next_transaction = 100

    def get_session(self, token: str) -> Session | None:
        return SESSIONS.get(token)

    def list_accounts(self, company_id: str) -> list[Account]:
        return [
            replace(account)
            for account in self.accounts
            if account.company_id == company_id and account.is_active
        ]

    def get_account(self, account_id: str) -> Account | None:
        return next(
            (replace(account) for account in self.accounts if account.id == account_id),
            None,
        )

    def list_transactions(self, account_id: str) -> list[Transaction]:
        return [
            replace(transaction)
            for transaction in self.transactions
            if transaction.account_id == account_id
        ]

    def create_transaction(
        self,
        *,
        account_id: str,
        transaction_date: date,
        transaction_type: TransactionType,
        amount: Decimal,
        idempotency_key: str,
    ) -> Transaction:
        with self._lock:
            # TODO EXAMEN 3 — IDEMPOTENCIA
            # La llave es única en todo el almacén. La búsqueda y la inserción
            # ocurren dentro del mismo lock para que dos peticiones simultáneas
            # con la misma llave no creen dos filas.
            existing = next(
                (
                    item
                    for item in self.transactions
                    if item.idempotency_key == idempotency_key
                ),
                None,
            )
            if existing is not None:
                same_operation = (
                    existing.account_id == account_id
                    and existing.transaction_date == transaction_date
                    and existing.transaction_type == transaction_type
                    and existing.amount == amount  # comparación Decimal: 25 == 25.00
                )
                if not same_operation:
                    raise ValidationError(
                        "La llave de idempotencia ya se usó con otros datos"
                    )
                return replace(existing)

            transaction = Transaction(
                id=f"tx-{self._next_transaction}",
                account_id=account_id,
                transaction_date=transaction_date,
                transaction_type=transaction_type,
                amount=amount,
                idempotency_key=idempotency_key,
            )
            self._next_transaction += 1
            self.transactions.append(transaction)
            return replace(transaction)


store = Store()

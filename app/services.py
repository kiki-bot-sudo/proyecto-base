from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

from .auth import require_permission
from .errors import ValidationError
from .models import (
    Account,
    FinancialPoint,
    FinancialSeries,
    Session,
    Transaction,
    TransactionType,
)
from .store import Store


def get_account_for_session(
    store: Store,
    session: Session,
    account_id: str,
) -> Account:
    require_permission(session, "accounts.read")
    account = store.get_account(account_id)

    # TODO EXAMEN 1 — AISLAMIENTO ENTRE EMPRESAS
    # Inexistente, inactiva o de otra empresa reciben el mismo mensaje genérico:
    # así no se puede distinguir si la cuenta existe en otra empresa.
    if (
        account is None
        or not account.is_active
        or account.company_id != session.company_id
    ):
        raise ValidationError("Cuenta no disponible")
    return account


def build_financial_series(
    store: Store,
    session: Session,
    account_id: str,
    from_date: date,
    to_date: date,
) -> FinancialSeries:
    require_permission(session, "transactions.read")
    if from_date > to_date:
        raise ValidationError("El período no es válido")

    account = get_account_for_session(store, session, account_id)
    transactions = store.list_transactions(account.id)

    # TODO EXAMEN 2 — INVARIANTES DE LA SERIE FINANCIERA
    # 1. Solo participan movimientos activos.
    # 2. Los movimientos anteriores a from_date se acumulan en opening_balance.
    # 3. Cada día del rango [from_date, to_date] aparece exactamente una vez.
    zero = Decimal("0.00")
    opening_balance = account.opening_balance
    by_day: dict[date, dict[str, Decimal]] = defaultdict(
        lambda: {"income": zero, "expense": zero}
    )

    for transaction in transactions:
        if not transaction.is_active:
            continue
        signed = (
            transaction.amount
            if transaction.transaction_type == "INCOME"
            else -transaction.amount
        )
        if transaction.transaction_date < from_date:
            opening_balance += signed
        elif transaction.transaction_date <= to_date:
            bucket = by_day[transaction.transaction_date]
            if transaction.transaction_type == "INCOME":
                bucket["income"] += transaction.amount
            else:
                bucket["expense"] += transaction.amount

    balance = opening_balance
    points: list[FinancialPoint] = []
    current_date = from_date
    while current_date <= to_date:
        day = by_day.get(current_date, {"income": zero, "expense": zero})
        income = day["income"]
        expense = day["expense"]
        net = income - expense
        balance += net
        points.append(
            FinancialPoint(
                date=current_date,
                total_income=income,
                total_expense=expense,
                net=net,
                balance=balance,
            )
        )
        current_date += timedelta(days=1)

    return FinancialSeries(
        account=account,
        from_date=from_date,
        to_date=to_date,
        opening_balance=opening_balance,
        closing_balance=balance,
        points=tuple(points),
    )


def create_transaction(
    store: Store,
    session: Session,
    *,
    account_id: str,
    transaction_date: date,
    transaction_type: str,
    amount_text: str,
    idempotency_key: str,
) -> Transaction:
    require_permission(session, "transactions.write")
    account = get_account_for_session(store, session, account_id)

    normalized_type = transaction_type.upper()
    if normalized_type not in {"INCOME", "EXPENSE"}:
        raise ValidationError("Tipo de movimiento inválido")

    try:
        amount = Decimal(amount_text)
    except InvalidOperation as error:
        raise ValidationError("Importe inválido") from error

    if amount <= 0 or amount.as_tuple().exponent < -2:
        raise ValidationError("El importe debe ser positivo y tener máximo dos decimales")
    if not idempotency_key.strip():
        raise ValidationError("La llave de idempotencia es obligatoria")

    return store.create_transaction(
        account_id=account.id,
        transaction_date=transaction_date,
        transaction_type=normalized_type,  # type: ignore[arg-type]
        amount=amount,
        idempotency_key=idempotency_key.strip(),
    )

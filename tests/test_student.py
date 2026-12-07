"""Pruebas propias del estudiante (TODO EXAMEN 5).

Cada prueba comprueba una condición que no cubren las pruebas visibles.
"""

from __future__ import annotations

from decimal import Decimal

from fastapi.testclient import TestClient

from app.store import store

from .conftest import graphql


SERIES = """
query Series($accountId: ID!, $fromDate: Date!, $toDate: Date!) {
  accountFinancialSeries(accountId: $accountId, fromDate: $fromDate, toDate: $toDate) {
    openingBalance
    closingBalance
    points { date totalIncome totalExpense net balance }
  }
}
"""

CREATE = """
mutation Create($input: CreateTransactionInput!) {
  createTransaction(input: $input) { id amount idempotencyKey }
}
"""


def test_single_day_period_on_inactive_day_ignores_inactive_and_keeps_balance(
    client: TestClient,
) -> None:
    """Período de un solo día (fromDate == toDate) sobre el día del movimiento
    inactivo de 9,999.00: debe haber exactamente un punto en cero y el saldo
    inicial debe incluir todos los movimientos activos previos."""
    payload = graphql(
        client,
        "admin-empresa-a",
        SERIES,
        {"accountId": "account-a-bank", "fromDate": "2026-11-03", "toDate": "2026-11-03"},
    )
    assert "errors" not in payload
    series = payload["data"]["accountFinancialSeries"]
    # 1000 + 200 + 300 - 100 = 1400
    assert series["openingBalance"] == "1400.00"
    assert series["closingBalance"] == "1400.00"
    assert series["points"] == [
        {
            "date": "2026-11-03",
            "totalIncome": "0.00",
            "totalExpense": "0.00",
            "net": "0.00",
            "balance": "1400.00",
        }
    ]


def test_company_a_cannot_create_transaction_in_company_b_account(
    client: TestClient,
) -> None:
    """La regla de aislamiento también protege mutaciones: Empresa A no puede
    escribir en la cuenta de Empresa B y no se crea ninguna fila."""
    rows_before = len(store.transactions)
    payload = graphql(
        client,
        "admin-empresa-a",
        CREATE,
        {
            "input": {
                "accountId": "account-b-private",
                "transactionDate": "2026-11-07",
                "transactionType": "EXPENSE",
                "amount": "1.00",
                "idempotencyKey": "cross-company-attempt",
            }
        },
    )
    assert payload["data"] is None
    assert payload["errors"][0]["message"] == "Cuenta no disponible"
    assert len(store.transactions) == rows_before

    # Y un token inválido recibe "No autorizado", no "Cuenta no disponible".
    invalid = graphql(
        client,
        "token-inventado",
        SERIES,
        {"accountId": "account-a-bank", "fromDate": "2026-11-01", "toDate": "2026-11-01"},
    )
    assert invalid["data"] is None
    assert invalid["errors"][0]["message"] == "No autorizado"


def test_same_key_with_equivalent_decimal_amount_is_the_same_operation(
    client: TestClient,
) -> None:
    """La comparación usa Decimal normalizado: "25", "25.0" y "25.00" son la
    misma operación. Una llave distinta con datos iguales sí crea otra fila."""
    base = {
        "accountId": "account-a-bank",
        "transactionDate": "2026-11-07",
        "transactionType": "income",  # se normaliza a INCOME
        "idempotencyKey": "student-key",
    }
    first = graphql(client, "admin-empresa-a", CREATE, {"input": {**base, "amount": "25"}})
    second = graphql(client, "admin-empresa-a", CREATE, {"input": {**base, "amount": "25.00"}})
    third = graphql(
        client,
        "admin-empresa-a",
        CREATE,
        {"input": {**base, "amount": "25.0", "transactionType": "INCOME"}},
    )
    assert "errors" not in first and "errors" not in second and "errors" not in third
    ids = {r["data"]["createTransaction"]["id"] for r in (first, second, third)}
    assert len(ids) == 1
    assert sum(t.idempotency_key == "student-key" for t in store.transactions) == 1

    other = graphql(
        client,
        "admin-empresa-a",
        CREATE,
        {"input": {**base, "amount": "25.00", "idempotencyKey": "student-key-2"}},
    )
    assert "errors" not in other
    assert other["data"]["createTransaction"]["id"] not in ids
    stored = [t for t in store.transactions if t.idempotency_key and t.idempotency_key.startswith("student-key")]
    assert len(stored) == 2
    assert all(t.amount == Decimal("25.00") for t in stored)

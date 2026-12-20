"""What customers have bought."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from shop.basket import Basket


@dataclass(frozen=True)
class Invoice:
    number: int
    customer: str
    issued: date
    total: Decimal


class InvoiceBook:
    """Every invoice of the shop, kept in memory."""

    def __init__(self) -> None:
        self._invoices: list[Invoice] = []

    def issue(self, basket: Basket, today: date) -> Invoice:
        if not basket.lines:
            raise ValueError("an empty basket can't be invoiced")
        invoice = Invoice(len(self._invoices) + 1, basket.customer, today, basket.total)
        self._invoices.append(invoice)
        return invoice

    def find(self, number: int) -> Invoice | None:
        return next((i for i in self._invoices if i.number == number), None)

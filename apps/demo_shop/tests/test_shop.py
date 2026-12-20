from datetime import date
from decimal import Decimal

import pytest
from shop.basket import Basket
from shop.invoices import InvoiceBook


def test_a_basket_adds_up():
    basket = Basket("ann")
    basket.add("pen", Decimal("1.50"), 2)
    basket.add("book", Decimal("10"))
    assert basket.total == Decimal("13.00")
    with pytest.raises(ValueError):
        basket.add("pen", Decimal("1"), 0)


def test_an_invoice_is_issued_and_found():
    book, basket = InvoiceBook(), Basket("ann")
    with pytest.raises(ValueError):
        book.issue(basket, date(2026, 1, 1))
    basket.add("pen", Decimal("1.50"))
    invoice = book.issue(basket, date(2026, 1, 1))
    assert book.find(invoice.number) == invoice
    assert book.find(99) is None

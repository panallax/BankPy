from pathlib import Path

from src.mail_parser import MailParser, parse_amount_cents

FIXTURES = Path(__file__).parent / "fixtures"


def test_caixabank_charge_fixture():
    body = (FIXTURES / "caixabank_charge.txt").read_text()
    assert MailParser().process_message(body) == {
        "date": "2026-12-21",
        "operation": "CARREC",
        "amount": "-8,60",
        "subject": "MERCADO DE SAN IL",
        "concept": None,
        "account": "015",
        "balance": None,
        "balance_account": None,
    }


def test_caixabank_credit_fixture():
    body = (FIXTURES / "caixabank_credit.txt").read_text()
    assert MailParser().process_message(body) == {
        "date": "2026-11-22",
        "operation": "ABONAMENT",
        "amount": "7,85",
        "subject": "BIZUM REBUT",
        "concept": "BIZUM",
        "account": "015",
        "balance": None,
        "balance_account": None,
    }


def test_charge_with_thousands_separator():
    body = (
        "El 01-02-26 s'ha fet un CARREC de TIENDA en el compte acabat en 123 "
        "per un import de 1.234,50 EUR."
    )
    result = MailParser().process_message(body)
    assert result["amount"] == "-1.234,50"
    assert parse_amount_cents(result["amount"]) == -123450


def test_unrecognised_email_returns_none_fields():
    result = MailParser().process_message("Correo cualquiera")
    assert result["amount"] is None
    assert result["date"] is None


def test_parse_amount_cents_european_format():
    assert parse_amount_cents("-1.234,56") == -123456
    assert parse_amount_cents("12,50") == 1250
    assert parse_amount_cents("8,6") == 860
    assert parse_amount_cents("0,07") == 7
    assert parse_amount_cents("100") == 10000
    assert parse_amount_cents(None) is None
    assert parse_amount_cents("abc") is None


def test_parses_balance_notice():
    body = (Path(__file__).parent / "fixtures" / "caixabank_balance.txt").read_text()
    result = MailParser().process_message(body)
    assert result["balance"] == "123,45"
    assert result["balance_account"] == "015"
    assert result["operation"] is None


def test_balance_notice_tolerates_extra_whitespace():
    body = "El saldo disponible en el compte acabat en 015 el dia 25-12-26 és de  123,45 EUR."
    assert MailParser().process_message(body)["balance"] == "123,45"
    assert MailParser().process_message(body.replace(" és de  ", "\nés de\u00a0"))["balance"]

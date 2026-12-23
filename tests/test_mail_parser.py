from src.mail_parser import MailParser, parse_amount


def test_detects_charge_as_negative_amount():
    body = "Fecha 01-01-2026\nCARREC de TIENDA EJEMPLO en el compte ES00\n12,50 EUR"
    result = MailParser().process_message(body)
    assert result["operation"] == "CARREC"
    assert result["amount"] == "-12,50"


def test_detects_credit():
    body = "Fecha 01-01-2026\nABONAMENT amb concepte de NOMINA\n1500,00 EUR"
    result = MailParser().process_message(body)
    assert result["operation"] == "ABONAMENT"
    assert result["amount"] == "1500,00"


def test_parse_amount_european_format():
    assert parse_amount("-1.234,56") == -1234.56
    assert parse_amount("12,50") == 12.5
    assert parse_amount(None) is None

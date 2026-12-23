from src.mail_parser import MailParser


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

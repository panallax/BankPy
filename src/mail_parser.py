import re
from datetime import datetime
from decimal import Decimal, InvalidOperation


def parse_amount_cents(raw):
    """Convierte un importe con formato europeo ('-1.234,56') a céntimos enteros (-123456)."""
    if raw is None:
        return None
    try:
        euros = Decimal(raw.replace(".", "").replace(",", "."))
    except InvalidOperation:
        return None
    return int(euros * 100)


def _parse_date(raw):
    """Convierte 'dd-mm-yy' a ISO 'YYYY-MM-DD'. Devuelve None si no es válida."""
    try:
        return datetime.strptime(raw, "%d-%m-%y").strftime("%Y-%m-%d")
    except (TypeError, ValueError):
        return None


class MailParser:
    """Parser de los correos de notificación de CaixaBank (en catalán)."""

    BANK = "CaixaBank"

    DATE = re.compile(r"\bEl (\d{2}-\d{2}-\d{2})\b")
    OPERATION = re.compile(r"\bfet un (CARREC|ABONAMENT)\b")
    SUBJECT = re.compile(r"\b(?:CARREC|ABONAMENT) de (.+?) en el compte")
    ACCOUNT = re.compile(r"acabat en (\d+)")
    AMOUNT = re.compile(r"import de ([\d.,]+)\s*EUR")
    CONCEPT = re.compile(r"en concepte de (.+?)\.?\s*$", re.MULTILINE)
    # "El saldo disponible en el compte acabat en 015 el dia 25-12-26 és de 123,45 EUR."
    BALANCE = re.compile(
        r"saldo\s+disponible\s+en\s+el\s+compte\s+acabat\s+en\s+(\d+)\s+el\s+dia\s+"
        r"(\d{2}-\d{2}-\d{2})\s+és\s+de\s+(-?[\d.,]+)\s*EUR"
    )

    def process_message(self, body_content):
        """Extrae información relevante del cuerpo del mensaje usando regex."""
        date_match = self.DATE.search(body_content)
        operation_match = self.OPERATION.search(body_content)
        subject_match = self.SUBJECT.search(body_content)
        account_match = self.ACCOUNT.search(body_content)
        amount_match = self.AMOUNT.search(body_content)
        concept_match = self.CONCEPT.search(body_content)

        balance_match = self.BALANCE.search(body_content)

        operation = operation_match.group(1) if operation_match else None
        amount = None
        if amount_match:
            amount = ("-" if operation == "CARREC" else "") + amount_match.group(1)

        return {
            "date": _parse_date(date_match.group(1)) if date_match else None,
            "operation": operation,
            "amount": amount,
            "subject": subject_match.group(1).strip() if subject_match else None,
            "concept": concept_match.group(1).strip() if concept_match else None,
            "account": account_match.group(1) if account_match else None,
            # Balance notice: the bank's own figure for the account (never a movement).
            "balance": balance_match.group(3) if balance_match else None,
            "balance_account": balance_match.group(1) if balance_match else None,
        }

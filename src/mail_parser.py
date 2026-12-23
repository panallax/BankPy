import re


def parse_amount(raw):
    """Convierte un importe con formato europeo ('-1.234,56') a float."""
    if raw is None:
        return None
    return float(raw.replace(".", "").replace(",", "."))


class MailParser:
    def __init__(self):
        pass

    def process_message(self, body_content):
        """Extrae información relevante del cuerpo del mensaje usando regex."""

        is_charge = "CARREC" in body_content
        operator = "-" if is_charge else ""
        date_pattern = r"[\d{2}-]+"
        amount_pattern = r"[\d\,\.]+(?=\sEUR)"

        if is_charge:
            subject_pattern = r"(?<=de ).+(?= en el compte)"
        else:
            subject_pattern = r"(?<=concepte de ).+(?=\n)"

        amount_match = re.search(amount_pattern, body_content)
        date_match = re.search(date_pattern, body_content)
        subject_match = re.search(subject_pattern, body_content)

        extracted_info = {
            "date": date_match.group(0) if date_match else None,
            "operation": "CARREC" if is_charge else "ABONAMENT",
            "amount": operator + amount_match.group(0) if amount_match else None,
            "subject": subject_match.group(0) if subject_match else None,
        }
        return extracted_info

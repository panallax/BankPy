from src.database import BankDatabase
from src.gmail_client import GmailClient
from src.mail_parser import MailParser, parse_amount
from src.pubsub_handler import start_listening

PROJECT_ID = "email-sender-493015"
SUBSCRIPTION_ID = "email-pull"
TOPIC_NAME = "projects/email-sender-493015/topics/email-received"


def handle_new_email():
    mail_parser = MailParser()
    database = BankDatabase()
    client = GmailClient("config/credentials.json", "config/token_alex.json")
    message = client.get_last_message()
    if not message:
        return
    if database.message_exists(message["id"]):
        print(f"Mensaje {message['id']} ya procesado, se ignora")
        return
    content = client.get_message_content(message["id"])
    movement = mail_parser.process_message(content)
    amount = parse_amount(movement["amount"])
    if amount is None:
        print(f"No se pudo extraer el importe del mensaje {message['id']}")
        return
    inserted = database.insert_movement(
        amount=amount,
        subject=movement["subject"],
        operation=movement["operation"],
        date=movement["date"],
        message_id=message["id"],
        received_at=client.get_received_at(message["id"]),
        account=movement["account"],
        concept=movement["concept"],
    )
    if inserted:
        print(f"Movimiento registrado: {movement}")
    else:
        print(f"Movimiento duplicado, no se guarda (mensaje {message['id']})")


def main():
    gmail_client = GmailClient("config/credentials.json", "config/token_alex.json")
    gmail_client.setup_watch(TOPIC_NAME)

    start_listening(PROJECT_ID, SUBSCRIPTION_ID, handle_new_email)


if __name__ == "__main__":
    main()

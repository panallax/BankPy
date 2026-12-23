from src.gmail_client import GmailClient
from src.mail_parser import MailParser
from src.pubsub_handler import start_listening

PROJECT_ID = "email-sender-493015"
SUBSCRIPTION_ID = "email-pull"
TOPIC_NAME = "projects/email-sender-493015/topics/email-received"


def handle_new_email():
    mail_parser = MailParser()
    client = GmailClient("config/credentials.json", "config/token_alex.json")
    message = client.get_last_message()
    print(message)
    if message:
        content = client.get_message_content(message["id"])
        print(f"Mensaje ID: {message['id']}\nContenido:\n{content}\n{'-' * 40}")
        print(mail_parser.process_message(content))


def main():
    gmail_client = GmailClient("config/credentials.json", "config/token_alex.json")
    gmail_client.setup_watch(TOPIC_NAME)

    start_listening(PROJECT_ID, SUBSCRIPTION_ID, handle_new_email)


if __name__ == "__main__":
    main()

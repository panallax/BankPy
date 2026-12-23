import base64
import os.path

from bs4 import BeautifulSoup
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build

# Permisos: Solo lectura de mensajes y gestión de 'watch' para Pub/Sub
SCOPES = [
    "https://www.googleapis.com/auth/gmail.readonly",
    # 'https://www.googleapis.com/auth/gmail.metadata'
]


class GmailClient:
    def __init__(
        self,
        credentials_path="../config/credentials.json",
        token_path="../config/token_alex.json",
    ):
        self.credentials_path = credentials_path
        self.token_path = token_path
        self.creds = self._authenticate()
        self.service = build("gmail", "v1", credentials=self.creds)

    def _authenticate(self):
        """Gestiona el flujo de OAuth2 y devuelve las credenciales."""
        creds = None
        if os.path.exists(self.token_path):
            creds = Credentials.from_authorized_user_file(self.token_path, SCOPES)

        if not creds or not creds.valid:
            if creds and creds.expired and creds.refresh_token:
                creds.refresh(Request())
            else:
                flow = InstalledAppFlow.from_client_secrets_file(self.credentials_path, SCOPES)
                creds = flow.run_local_server(port=0)
            with open(self.token_path, "w") as token:
                token.write(creds.to_json())
        return creds

    def get_last_message(self, query="from:alerta@caixabank.com", max_results=5):
        """Busca los últimos mensajes que coincidan con un filtro."""
        results = self.service.users().messages().list(userId="me", q=query, maxResults=1).execute()
        message = results.get("messages", [])
        return message[0] if message else None

    def get_received_at(self, msg_id):
        """Devuelve la fecha de recepción del mensaje en milisegundos epoch."""
        message = (
            self.service.users().messages().get(userId="me", id=msg_id, format="minimal").execute()
        )
        return int(message["internalDate"])

    def get_message_content(self, msg_id):
        """Descarga y decodifica el cuerpo de un mensaje específico."""
        message = self.service.users().messages().get(userId="me", id=msg_id).execute()

        # El cuerpo del mensaje suele venir en base64 dentro de 'payload'
        payload = message.get("payload")

        def find_body(parts):
            for part in parts:
                if part["mimeType"] == "text/plain":
                    return part["body"].get("data")
                if part["mimeType"] == "text/html":
                    return part["body"].get("data")
                if "parts" in part:
                    return find_body(part["parts"])
            return None

        data = find_body(payload.get("parts", [payload]))
        if data:
            decoded_data = base64.urlsafe_b64decode(data).decode("utf-8")
            soup = BeautifulSoup(decoded_data, "html.parser")
            return soup.get_text(separator="\n", strip=True)

        return "No se pudo extraer el texto."

    def setup_watch(self, topic_name):
        """Indica a Gmail que envíe notificaciones a un tema de Pub/Sub."""
        request = {
            "labelIds": ["INBOX"],  # Solo correos que lleguen a la bandeja de entrada
            "topicName": topic_name,
        }
        return self.service.users().watch(userId="me", body=request).execute()


# if "__main__" == __name__:
#     client = GmailClient()
#     messages = client.get_last_messages()
#     print(messages)
#     for msg in messages:
#         content = client.get_message_content(msg['id'])
#         print(f"Mensaje ID: {msg['id']}\nContenido:\n{content}\n{'-'*40}")
#         print(client.process_message(content))

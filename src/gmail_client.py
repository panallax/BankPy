import base64
import os.path

from bs4 import BeautifulSoup
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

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

    def get_sender(self, msg_id):
        """Devuelve la cabecera From de un mensaje (petición ligera, sin cuerpo)."""
        message = (
            self.service.users()
            .messages()
            .get(userId="me", id=msg_id, format="metadata", metadataHeaders=["From"])
            .execute()
        )
        return self._header(message, "From")

    def get_message(self, msg_id):
        """Descarga un mensaje completo."""
        return self.service.users().messages().get(userId="me", id=msg_id).execute()

    @staticmethod
    def get_received_at(message):
        """Fecha de recepción de un mensaje completo, en milisegundos epoch."""
        return int(message["internalDate"])

    @staticmethod
    def _header(message, name):
        for header in message.get("payload", {}).get("headers", []):
            if header["name"].lower() == name.lower():
                return header["value"]
        return ""

    @staticmethod
    def get_text(message):
        """Decodifica el cuerpo de un mensaje completo y devuelve texto plano."""

        def find_body(parts):
            for part in parts:
                if part["mimeType"] in ("text/plain", "text/html") and part["body"].get("data"):
                    return part["body"]["data"]
                if "parts" in part:
                    data = find_body(part["parts"])
                    if data:
                        return data
            return None

        payload = message.get("payload", {})
        data = find_body(payload.get("parts", [payload]))
        if not data:
            return None
        decoded = base64.urlsafe_b64decode(data).decode("utf-8")
        return BeautifulSoup(decoded, "html.parser").get_text(separator="\n", strip=True)

    def list_new_message_ids(self, start_history_id, fallback_query):
        """IDs de mensajes nuevos en INBOX desde ``start_history_id``, más antiguos primero.

        Devuelve ``(ids, latest_history_id)``. Si Gmail ya no conserva ese historial
        (error 404, caduca a los ~7 días), recurre a una búsqueda con ``fallback_query``;
        los mensajes ya guardados se descartan después por su ``message_id``.
        """
        try:
            ids, page_token, latest = [], None, start_history_id
            while True:
                response = (
                    self.service.users()
                    .history()
                    .list(
                        userId="me",
                        startHistoryId=start_history_id,
                        historyTypes=["messageAdded"],
                        labelId="INBOX",
                        pageToken=page_token,
                    )
                    .execute()
                )
                for record in response.get("history", []):
                    for added in record.get("messagesAdded", []):
                        if added["message"]["id"] not in ids:
                            ids.append(added["message"]["id"])
                latest = response.get("historyId", latest)
                page_token = response.get("nextPageToken")
                if not page_token:
                    return ids, latest
        except HttpError as error:
            if error.resp.status != 404:
                raise
        results = self.service.users().messages().list(userId="me", q=fallback_query).execute()
        ids = [m["id"] for m in reversed(results.get("messages", []))]
        profile = self.service.users().getProfile(userId="me").execute()
        return ids, profile["historyId"]

    def setup_watch(self, topic_name):
        """Indica a Gmail que envíe notificaciones a un tema de Pub/Sub."""
        request = {
            "labelIds": ["INBOX"],  # Solo correos que lleguen a la bandeja de entrada
            "topicName": topic_name,
        }
        return self.service.users().watch(userId="me", body=request).execute()

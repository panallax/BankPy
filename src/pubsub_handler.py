import json
import logging

from google.cloud import pubsub_v1

logger = logging.getLogger(__name__)


def start_listening(project_id, subscription_id, callback_function):
    subscriber = pubsub_v1.SubscriberClient()
    subscription_path = subscriber.subscription_path(project_id, subscription_id)
    logger.info("Iniciando escucha de Pub/Sub...")

    def wrapper(message):
        # Google envía un JSON con el email del usuario y el historyId
        data = json.loads(message.data.decode("utf-8"))
        logger.info("Notificación de Gmail recibida")

        try:
            callback_function(data)
        except Exception:
            # Sin ack, Pub/Sub reentrega la notificación; la deduplicación evita repetidos.
            logger.exception("Error procesando la notificación, se reintentará")
            message.nack()
        else:
            message.ack()

    streaming_pull_future = subscriber.subscribe(subscription_path, callback=wrapper)
    logger.info("Escuchando notificaciones en %s", subscription_path)

    try:
        streaming_pull_future.result()
    except Exception:
        streaming_pull_future.cancel()
        logger.exception("Error escuchando")
        raise

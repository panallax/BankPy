from google.cloud import pubsub_v1
import json

def start_listening(project_id, subscription_id, callback_function):
    subscriber = pubsub_v1.SubscriberClient()
    subscription_path = subscriber.subscription_path(project_id, subscription_id)
    print("Iniciando escucha de Pub/Sub...")

    def wrapper(message):
        # Google envía un JSON con el email del usuario y el historyId
        data = json.loads(message.data.decode('utf-8'))
        print(f"¡Notificación recibida de: {data['emailAddress']}!")
        
        # Llamamos a la función que bajará el correo y usará tus regex
        callback_function()
        
        # Confirmamos que hemos recibido el mensaje
        message.ack()

    streaming_pull_future = subscriber.subscribe(subscription_path, callback=wrapper)
    print(f"Escuchando notificaciones en {subscription_path}...")

    try:
        streaming_pull_future.result()
    except Exception as e:
        streaming_pull_future.cancel()
        print(f"Error escuchando: {e}")
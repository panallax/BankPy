# BankPy

Centraliza los movimientos de tus cuentas bancarias leyendo los correos de notificación
(por IMAP, en un buzón de Gmail dedicado) y registrándolos en una base de datos para
analizar tus gastos y ahorro.

## Puesta en marcha
1. Crea una cuenta de Gmail solo para esto y haz que el banco envíe ahí las notificaciones.
2. Activa la verificación en dos pasos y crea una **contraseña de aplicación**.
3. Copia `.env.example` a `.env` y rellena `IMAP_USER` e `IMAP_PASSWORD`.
4. `uv sync` y `uv run --env-file .env python main.py`.

## Dashboard
1. Crea tu usuario: `uv run --env-file .env python -m src.auth create-user <nombre>`.
2. Arranca el servicio de correo (`main.py`) y, en otra terminal, el dashboard:
   `uv run --env-file .env uvicorn --factory src.web.app:create_app --host 127.0.0.1 --port 8000`.
3. Abre http://127.0.0.1:8000, entra y fija el saldo actual de cada cuenta.

## Despliegue en una Raspberry Pi
Con Docker, accesible solo desde tu red de Tailscale. Ver [`DEPLOY.md`](DEPLOY.md).

## Desarrollo
```bash
uv sync
uv run pytest
uv run ruff check .
```

Ver `CLAUDE.md` para el detalle de la arquitectura.

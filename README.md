# OpenBankFlow

Centraliza los movimientos de tus cuentas bancarias leyendo los correos de notificación
(por IMAP, en un buzón de Gmail dedicado) y registrándolos en una base de datos para
analizar tus gastos y ahorro.

## Puesta en marcha
1. Crea una cuenta de Gmail solo para esto y haz que el banco envíe ahí las notificaciones.
2. Activa la verificación en dos pasos y crea una **contraseña de aplicación**.
3. Copia `.env.example` a `.env` y rellena `IMAP_USER` e `IMAP_PASSWORD`.
4. `uv sync` y `uv run --env-file .env python main.py`.

## Desarrollo
```bash
uv sync
uv run pytest
uv run ruff check .
```

Ver `CLAUDE.md` para el detalle de la arquitectura.

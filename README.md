# OpenBankFlow

Centraliza los movimientos de tus cuentas bancarias leyendo los correos de notificación
y registrándolos en una base de datos para analizar tus gastos y ahorro.

## Desarrollo
```bash
uv sync
uv run pytest
uv run ruff check .
```

Necesitas `config/credentials.json` (cliente OAuth de Google Cloud). Ver `CLAUDE.md` para el detalle.

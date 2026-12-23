# OpenBankFlow

Tracker personal de finanzas. Lee los correos de notificación de movimientos de mis bancos
(Gmail), extrae fecha, importe, concepto y comercio, y los guarda en SQLite. Objetivo final:
una web propia (FastAPI + frontend ligero) con saldo total, movimientos, ahorro y métricas.
Se desplegará en una Raspberry Pi (ARM) con Docker como servicio siempre activo.

## Flujo
Gmail `watch` → Pub/Sub (pull) → `handle_new_email` → `MailParser` → `BankDatabase` (SQLite).

## Estructura
- `main.py`: punto de entrada, orquesta el flujo.
- `src/gmail_client.py`: OAuth y lectura de correos (solo `gmail.readonly`).
- `src/pubsub_handler.py`: escucha de notificaciones de Pub/Sub.
- `src/mail_parser.py`: regex que extraen los datos del correo (un parser por banco).
- `src/database.py`: acceso a SQLite (`config/openbankflow.db`).
- `tests/`: pytest; `tests/fixtures/` con correos anonimizados.

## Comandos
- `uv sync`: instala dependencias (incluye grupo dev).
- `uv run pytest`: tests.
- `uv run ruff check . && uv run ruff format .`: lint y formato.
- `uv run python main.py`: arranca el listener (requiere `config/credentials.json`).

## Convenciones
- Código, nombres, commits y comentarios técnicos en inglés. README y este fichero en español.
- Dependencias con `uv add` (nunca editar `uv.lock` a mano). Python >= 3.12.
- Todo parser nuevo lleva tests con una fixture anonimizada.
- Importes: guardar con precisión (céntimos como entero o `Decimal`), no `float`, al evolucionar el esquema.
- Mantener el consumo bajo: el destino es una Raspberry Pi.

## Seguridad (importante)
- `config/` contiene credenciales OAuth, tokens y la base de datos: **nunca** leerlos, imprimirlos,
  copiarlos ni commitearlos. Están bloqueados en `.claude/settings.json` y en `.gitignore`.
- No incluir datos bancarios reales (IBAN, saldos, nombres) en tests, fixtures, logs ni commits.
- Al depurar con un correo real, anonimizarlo antes de pegarlo en una fixture.

## Problemas conocidos (pendientes)
- `src/database.py`: `insert_movement` tiene parámetros y columnas inconsistentes; no se llama desde `main.py`.
- `mail_parser.py`: `date_pattern` es frágil; falta distinguir banco y extraer comercio.
- `get_last_message` coge solo el último correo; mejor usar `history.list` con el `historyId` de Pub/Sub
  para no perder ni duplicar movimientos.
- `main.py` tiene `PROJECT_ID`/`TOPIC_NAME` hardcodeados: moverlos a variables de entorno.

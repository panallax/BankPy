# OpenBankFlow

Tracker personal de finanzas. Lee los correos de notificación de movimientos de mis bancos
(Gmail), extrae fecha, importe, concepto y comercio, y los guarda en SQLite. Objetivo final:
una web propia (FastAPI + frontend ligero) con saldo total, movimientos, ahorro y métricas.
Se desplegará en una Raspberry Pi (ARM) con Docker como servicio siempre activo.

## Flujo
Gmail `watch` → Pub/Sub (pull) → `sync_new_emails` (`src/sync.py`) → `MailParser` → `BankDatabase` (SQLite).
Cada notificación dispara `history.list` desde el último `historyId` guardado (`sync_state`); solo avanza si
todos los mensajes se procesaron bien. Si Gmail ya no guarda ese historial (404), se busca por `FALLBACK_QUERY`.
El `watch` caduca a los 7 días: un hilo lo renueva cada 24 h (`renew_watch_periodically`).

## Estructura
- `main.py`: punto de entrada, orquesta el flujo.
- `src/config.py`: configuración desde variables de entorno (ver `.env.example`); `.env` no se versiona.
- `src/gmail_client.py`: OAuth y lectura de correos (solo `gmail.readonly`).
- `src/pubsub_handler.py`: escucha de notificaciones de Pub/Sub (ack si va bien, nack si falla).
- `src/sync.py`: sincronización incremental de correos nuevos con un candado (el cliente de Google no es thread-safe).
- `src/mail_parser.py`: regex que extraen los datos del correo (un parser por banco).
- `src/database.py`: acceso a SQLite (`config/openbankflow.db`).
- `tests/`: pytest; `tests/fixtures/` con correos anonimizados.

## Comandos
- `uv sync`: instala dependencias (incluye grupo dev).
- `uv run pytest`: tests.
- `uv run ruff check . && uv run ruff format .`: lint y formato.
- `uv run python -m src.database`: crea la base de datos y el esquema (respeta `DB_PATH`). También se crea sola al arrancar `main.py`.
- `uv run --env-file .env python main.py`: arranca el listener (requiere `config/credentials.json` y un `.env`).

## Convenciones
- Código, nombres, commits y comentarios técnicos en inglés. README y este fichero en español.
- Dependencias con `uv add` (nunca editar `uv.lock` a mano). Python >= 3.12.
- Todo parser nuevo lleva tests con una fixture anonimizada.
- Importes: siempre en céntimos enteros (`movements.amount_cents`, negativo para cargos); nunca `float`.
  El parser los convierte con `parse_amount_cents` (usa `Decimal`).
- Mantener el consumo bajo: el destino es una Raspberry Pi.

## Seguridad (importante)
- `config/` contiene credenciales OAuth, tokens y la base de datos: **nunca** leerlos, imprimirlos,
  copiarlos ni commitearlos. Están bloqueados en `.claude/settings.json` y en `.gitignore`.
- No incluir datos bancarios reales (IBAN, saldos, nombres) en tests, fixtures, logs ni commits.
- Al depurar con un correo real, anonimizarlo antes de pegarlo en una fixture.

## Formato de los correos (CaixaBank, en catalán)
- Cargo: `El dd-mm-yy s'ha fet un CARREC de <comercio> en el compte acabat en <nnn> per un import de <importe> EUR.`
- Abono: igual con `ABONAMENT de <origen>` y al final `en concepte de <concepto>.`
- Fixtures reales anonimizadas en `tests/fixtures/caixabank_*.txt`. Los correos no traen hora ni referencia.
- Duplicados: el banco a veces envía el mismo movimiento dos veces; se descartan por `message_id` de Gmail
  y por mismo contenido recibido en una ventana de 10 minutos (`BankDatabase.dedupe_window`).

## Concepto editable
`movements.concept` empieza con el concepto del correo (o NULL en los cargos) y está pensado para que el
usuario lo edite desde la web: usar `BankDatabase.update_concept(id, texto)`. No forma parte de la clave de
deduplicación, y el parser nunca debe sobrescribirlo en un movimiento ya guardado.

## Problemas conocidos (pendientes)
- Falta el parser del segundo banco; el filtro `from:alerta@caixabank.com` está fijo en `gmail_client.py`.
- Un mensaje que falla siempre (no por la API) bloquea el avance del `historyId`; revisar los logs.

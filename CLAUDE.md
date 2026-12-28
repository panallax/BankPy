# BankPy

Tracker personal de finanzas. Lee los correos de notificación de movimientos de mis bancos
(buzón de Gmail dedicado, por IMAP), extrae fecha, importe, concepto y comercio, y los guarda en
SQLite. Objetivo final: una web propia (FastAPI + frontend ligero) con saldo total, movimientos,
ahorro y métricas. Se desplegará en una Raspberry Pi (ARM) con Docker como servicio siempre activo.

## Flujo
IMAP IDLE (`ImapMailClient`) → `sync_new_emails` (`src/sync.py`) → `MailParser` → `BankDatabase` (SQLite).
- El buzón es solo para las notificaciones del banco. Se accede con una contraseña de aplicación de Google
  (sin OAuth, sin Google Cloud). La carpeta se abre en modo solo lectura: los correos no se marcan como leídos.
- Tras cada despertar de IDLE (o cada 5 min) se leen los correos del remitente con UID mayor al último guardado
  (`sync_state`: `imap_last_uid`, `imap_uidvalidity`). El UID solo avanza si todos se procesaron bien.
- Si cambia el UIDVALIDITY se relee todo; la deduplicación por `Message-ID` evita repetidos.
- Primera ejecución: procesa todos los correos existentes del remitente (útil para importar histórico).
- `main.py` (`serve`) reconecta con espera creciente (5 s → 5 min) si se cae la conexión. Con la contraseña
  incorrecta espera 1 h entre intentos (no sale: Docker lo reiniciaría al instante y Google podría bloquear la cuenta).
- Un correo que no es cargo ni abono (`operation` = None, p. ej. el de saldo) nunca se guarda como movimiento.

## Dashboard web
Proceso aparte de `main.py` (FastAPI + frontend estático con Chart.js incluido en `src/web/static/`, sin CDN).
Ambos procesos comparten el mismo SQLite (modo WAL).
- Saldo: el banco no informa del saldo en cada movimiento, así que se guarda un **saldo de referencia** por cuenta
  (`balance_snapshots`: manual o del correo mensual del banco). Saldo actual = última referencia + movimientos
  recibidos después (`src/balances.py`). El valor del banco siempre manda: al registrar una referencia se guarda
  también lo que se había calculado (`expected_cents`) para auditar la desviación.
- Gráfica de evolución del saldo: periodo elegible (atajos «Este mes» —por defecto, del día 1 a hoy—, 3 y 12 meses, o
  fechas libres). `GET /api/balance-history?start=&end=` (`queries.balance_history`): un punto por día, o por semana si
  el periodo supera 92 días; máximo 1830 días. Los atajos se recalculan en cada recarga para que terminen siempre hoy.
- Categorías de gasto (`src/categories.py`): solo los cargos (los abonos no tienen). Orden de preferencia: 1) histórico del
  usuario (`merchant_rules`: comercio ya clasificado o confirmado a mano → `category_source = 'rule'`, directo);
  2) sugerencia por palabras clave del nombre (`KEYWORDS_TEXT` → `'auto'`, queda por confirmar); 3) pendiente
  (`category_id` NULL). Elegir o confirmar una categoría (`PATCH /api/movements/{id}` con `category_id`) la guarda como
  `'manual'`, la recuerda para ese comercio y la aplica a los demás cargos del comercio que no sean `'manual'`. Una
  categoría manual nunca se sobrescribe. Los **Bizum** (el comercio contiene «BIZUM») nunca se clasifican solos ni
  entran en el histórico: nombran a una persona y el motivo cambia en cada pago, así que se clasifican uno a uno. Las categorías son comunes (`DEFAULT_CATEGORIES`), el histórico es por usuario;
  el comercio se compara normalizado (`merchant_key`: sin acentos, símbolos ni números). Se clasifica al insertar y al
  abrir la base (`backfill`). `GET /api/expenses-by-category` reparte el gasto del periodo (el mismo de la gráfica de
  saldo); los traspasos no cuentan. Para ampliar las sugerencias basta con añadir palabras a `KEYWORDS_TEXT`.
- Ahorro del mes = ingresos − gastos (los traspasos entre cuentas propias, `movements.is_transfer`, no cuentan);
  el % es sobre los ingresos y se compara con el objetivo de cada usuario (`users.savings_goal_pct`).
- Interfaz: el panel (`#`) muestra saldo total, mes en curso, gráficas y movimientos. El nombre de usuario abre un
  desplegable con «Configuración de la cuenta» (`#configuracion`: cuentas y saldos de referencia, objetivo de ahorro) y
  «Cerrar sesión». Todo lo que sea configuración de la cuenta va en esa página, no en el panel.
- Actualización en vivo: `main.py` y el dashboard no se hablan; el punto común es la base de datos. El panel abierto
  pregunta cada 5 s a `GET /api/version` (`queries.data_version`: unos agregados baratos) y solo recarga todo si
  cambió; además recarga cada 5 min por seguridad. No recarga la tabla mientras se escribe un concepto ni la página
  de configuración. Si se añade algo nuevo que el panel muestre, incluirlo en `data_version`.
- Los endpoints de escritura hacen `conn.commit()` ellos mismos: FastAPI ejecuta el código posterior al `yield` de una
  dependencia cuando la respuesta ya se ha enviado, y la siguiente petición de la página leería datos antiguos.
  `get_conn` usa `check_same_thread=False` porque la dependencia y el endpoint corren en hilos distintos.
- Varios usuarios con login: `users`, `accounts.user_id`, `sessions` (token aleatorio en cookie HttpOnly
  SameSite=Strict; en BD solo su hash). Toda consulta de `src/queries.py` filtra por usuario. Contraseñas con scrypt.
  El buzón IMAP es único: las cuentas nuevas se asignan al primer usuario creado.
- Los textos de los correos (comercio, concepto) no son de fiar: el frontend los pinta solo con `textContent`/`value`,
  nunca con `innerHTML`, y la CSP del servidor prohíbe scripts y estilos en línea.

## Estructura
- `main.py`: punto de entrada, bucle de conexión y reconexión.
- `src/config.py`: configuración desde variables de entorno (ver `.env.example`); `.env` no se versiona.
- `src/mail_client.py`: cliente IMAP y conversión de correos a `IncomingEmail`.
- `src/sync.py`: sincronización incremental de correos nuevos.
- `src/mail_parser.py`: regex que extraen los datos del correo (un parser por banco).
- `src/database.py`: esquema y escritura de movimientos en SQLite (`config/openbankflow.db`). `uv run python -m src.database` la crea.
- `src/balances.py`: saldos de referencia, saldo en un instante y conciliación con el saldo del banco.
- `src/categories.py`: categorías de gasto, sugerencia por el nombre del comercio e histórico de comercios clasificados.
- `src/queries.py`: consultas del dashboard (resumen, evolución del saldo, ahorro, movimientos), siempre por usuario.
- `src/auth.py`: usuarios, contraseñas y sesiones; `python -m src.auth create-user <nombre>` crea un usuario.
- `src/backup.py`: copia diaria consistente de la base de datos (`python -m src.backup`, conserva 14).
- `Dockerfile`, `compose.yaml`, `.dockerignore`, `DEPLOY.md`: despliegue en la Raspberry (ver abajo).
- `src/web/`: `app.py` (API FastAPI) y `static/` (HTML, CSS, JS y Chart.js).
- `tests/`: pytest; `tests/fixtures/` con correos anonimizados.

## Comandos
- `uv sync`: instala dependencias (incluye grupo dev).
- `uv run pytest`: tests.
- `uv run ruff check . && uv run ruff format .`: lint y formato.
- `uv run python -m src.database`: crea la base de datos y el esquema (respeta `DB_PATH`). También se crea sola al arrancar `main.py`.
- `uv run --env-file .env python main.py`: arranca el servicio (requiere un `.env` con `IMAP_USER` e `IMAP_PASSWORD`).
- `uv run --env-file .env python -m src.auth create-user <nombre>`: crea un usuario del dashboard (pide la contraseña, mín. 10 caracteres).
- `uv run --env-file .env uvicorn --factory src.web.app:create_app --host 127.0.0.1 --port 8000`: arranca el dashboard.
  Con HTTPS (p. ej. `tailscale serve`) usar `WEB_COOKIE_SECURE=1`; la zona horaria se cambia con `TIMEZONE` (por defecto Europe/Madrid).

## Despliegue
Guía paso a paso en `DEPLOY.md`. Dos contenedores de una misma imagen (`sync` = `main.py`, `web` = uvicorn) con la
base de datos en `./data` (`DB_PATH=/data/openbankflow.db`). Se ejecutan sin root, con sistema de archivos de solo
lectura y sin capacidades; el `.env` solo llega a `sync` (el dashboard no necesita la contraseña del buzón). El
dashboard solo se publica en `127.0.0.1:8000` y se expone a la red de Tailscale con `tailscale serve` (HTTPS, por eso
`WEB_COOKIE_SECURE=1` por defecto en `compose.yaml`). `compose.yaml` no se ha podido ejecutar en el equipo de
desarrollo (sin el plugin `docker compose`): la imagen sí se probó con `docker run`. Comprobar con
`docker compose config` en la Raspberry. Si cambian las dependencias, `uv.lock` debe estar al día (`uv sync --frozen`).

## Convenciones
- Código, nombres, commits y comentarios técnicos en inglés. README y este fichero en español.
- Dependencias con `uv add` (nunca editar `uv.lock` a mano). Python >= 3.12.
- Todo parser nuevo lleva tests con una fixture anonimizada.
- Importes: siempre en céntimos enteros (`movements.amount_cents`, negativo para cargos); nunca `float`.
  El parser los convierte con `parse_amount_cents` (usa `Decimal`).
- Mantener el consumo bajo: el destino es una Raspberry Pi.

## Seguridad (importante)
- `.env` (usuario y contraseña de aplicación) y `config/` (base de datos) **nunca** se leen, imprimen,
  copian ni commitean. Están bloqueados en `.claude/settings.json` y en `.gitignore`.
- No registrar la contraseña ni el contenido de los correos en logs. `Settings` oculta la contraseña en su `repr`.
- No incluir datos bancarios reales (IBAN, saldos, nombres) en tests, fixtures, logs ni commits.
- Al depurar con un correo real, anonimizarlo antes de pegarlo en una fixture.

## Formato de los correos (CaixaBank, en catalán)
- Cargo: `El dd-mm-yy s'ha fet un CARREC de <comercio> en el compte acabat en <nnn> per un import de <importe> EUR.`
- Abono: igual con `ABONAMENT de <origen>` y al final `en concepte de <concepto>.`
- Fixtures reales anonimizadas en `tests/fixtures/caixabank_*.txt`. Los correos no traen hora ni referencia.
- Duplicados: el banco a veces envía el mismo movimiento dos veces; se descartan por `Message-ID`
  y por mismo contenido recibido en una ventana de 30 s (`DEDUPE_WINDOW_SECONDS`). Los correos no traen hora ni
  referencia: dos pagos idénticos a propósito dentro de esa ventana se toman por duplicado, así que se mantiene corta.

- Aviso de saldo: `El saldo disponible en el compte acabat en <nnn> el dia dd-mm-yy és de <importe> EUR.` Se guarda como
  saldo de referencia (`balances.record_balance(..., SOURCE_BANK_EMAIL)`, en el instante de recepción del correo) vía
  `BankDatabase.record_bank_balance`; nunca como movimiento. Fixture: `tests/fixtures/caixabank_balance.txt`.
  Un correo de saldo ya leído y descartado antes de existir el parser no se relee solo (el UID ya avanzó).

## Concepto editable
`movements.concept` empieza con el concepto del correo (o NULL en los cargos) y está pensado para que el
usuario lo edite desde la web: usar `BankDatabase.update_concept(id, texto)`. No forma parte de la clave de
deduplicación, y el parser nunca debe sobrescribirlo en un movimiento ya guardado.

## Problemas conocidos (pendientes)
- No hay forma de cambiar la contraseña desde la web (solo `src.auth`); candidato para la página de configuración.
- Los traspasos entre cuentas propias se marcan a mano en el dashboard; no hay detección automática.
- Futuro: desglose de gastos por
  categoría (motor de clasificación por decidir) y un buzón IMAP por usuario.
- Falta el parser del segundo banco; `BANK_SENDER` admite un único remitente.
- Un correo que falla siempre en el procesado bloquea el avance del UID; revisar los logs.
- Sin probar con un buzón real todavía.

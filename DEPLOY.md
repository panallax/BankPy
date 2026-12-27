# Despliegue en la Raspberry Pi

BankPy se ejecuta en Docker con dos contenedores: `sync` (lee los correos del banco por IMAP) y `web` (el
dashboard). Comparten la base de datos en `./data`. El dashboard solo es accesible desde tu red de Tailscale.

Todos los comandos de la Raspberry se ejecutan por SSH (`ssh usuario@nombre-de-la-raspberry`).

## 1. Requisitos en la Raspberry
```bash
uname -m                       # aarch64 (64 bits) o armv7l (32 bits): ambos valen
docker --version && docker compose version
tailscale status               # debe estar conectada
```
- Si falta Docker: seguir https://docs.docker.com/engine/install/debian/ (incluye el plugin `docker compose`) y
  después `sudo usermod -aG docker $USER` (volver a entrar por SSH).
- Que arranque con el sistema: `sudo systemctl enable docker tailscaled`.
- **Importante si estás de viaje:** en https://login.tailscale.com/admin/machines abre el menú de la Raspberry →
  **Disable key expiry**. Si no, a los ~180 días se desconecta de tu red y no podrás volver a entrar.

## 2. Llevar el código
Desde la Raspberry, si tiene acceso al repositorio:
```bash
git clone git@github.com:panallax/BankPy.git ~/BankPy && cd ~/BankPy
```
O desde tu PC, sin git en la Raspberry:
```bash
rsync -a --exclude .git --exclude .venv --exclude config --exclude data --exclude '.env*' \
  ~/BankPy/ usuario@raspberry:~/BankPy/
```

## 3. Configuración (el `.env`)
Desde tu PC (el contenido es secreto: va cifrado por Tailscale y no se versiona):
```bash
scp ~/BankPy/.env usuario@raspberry:~/BankPy/.env
ssh usuario@raspberry 'chmod 600 ~/BankPy/.env'
```
Si el usuario de la Raspberry no tiene uid 1000 (`id -u`), añade `BANKPY_UID` y `BANKPY_GID` al `.env`.
No hace falta `DB_PATH`: en Docker siempre es `/data/openbankflow.db`.

## 4. Llevar tu base de datos actual (recomendado)
Así conservas usuarios, saldos, conceptos editados y el punto por el que va la lectura del correo. Si empezaras
con una base vacía, volvería a importar todo el histórico del buzón y tendrías que rehacer lo manual.

1. En tu PC, **para `main.py` y el dashboard** (`Ctrl+C`). Dos instancias leyendo el buzón se desincronizarían.
2. Copia consistente y envío (sigue valiendo aunque estuviera en uso):
   ```bash
   cd ~/BankPy
   sqlite3 config/openbankflow.db ".backup 'bankpy-migrate.db'"
   ssh usuario@raspberry 'mkdir -p ~/BankPy/data'
   scp bankpy-migrate.db usuario@raspberry:~/BankPy/data/openbankflow.db
   rm bankpy-migrate.db
   ```
   Tu `config/openbankflow.db` queda en el PC como copia antigua.

## 5. Arrancar
```bash
cd ~/BankPy
docker compose config --quiet && echo "compose.yaml válido"
docker compose up -d --build        # la primera vez tarda unos minutos en una Raspberry
docker compose ps                   # sync y web en "running"; web pasa a "healthy"
docker compose logs -f sync         # Ctrl+C para salir (no para el servicio)
```
Debe aparecer algo como `Email uid=...: already processed` o, al llegar un correo, `stored`.

## 6. Abrir el dashboard desde tu red de Tailscale
El dashboard se publica en `127.0.0.1:8010` de la Raspberry (el 8000 suele estar ocupado, p. ej. por Portainer;
se cambia con `BANKPY_WEB_PORT`). Hay dos casos según cómo tengas Tailscale.

**Tailscale instalado en el sistema:**
```bash
sudo tailscale serve --bg --https=8443 8010
tailscale serve status              # muestra la URL, p. ej. https://raspberry.tu-red.ts.net:8443
```

**Tailscale en un contenedor** (el caso de la Raspberry de desarrollo): el contenedor no ve el `127.0.0.1` del
host, así que hay que meter `web` en su misma red Docker. Crea `compose.override.yaml` (solo en la Raspberry, no se
versiona) con el nombre real de esa red (`docker network ls`):
```yaml
services:
  web:
    networks:
      default: {}
      tailscale:
        aliases:
          - bankpy-web
networks:
  tailscale:
    external: true
    name: <red-del-contenedor-tailscale>
```
y publica con (`docker compose up -d` antes, para que `web` se una a la red):
```bash
docker exec tailscale tailscale serve --bg --https=8443 http://bankpy-web:8000
```
Añadir un puerto nuevo no toca otros reenvíos que ya tengas.

En los dos casos hay que habilitar **HTTPS** y **Serve** en la tailnet: la primera vez, el comando imprime un enlace
para activarlo. Abre la URL desde cualquier dispositivo de tu Tailscale. Nada queda expuesto a tu red local ni a
internet. La cookie de sesión es `Secure`: el login solo funciona por esa URL https.

**SSH desde WSL por Tailscale:** si la conexión se queda colgada en el intercambio de claves, el MTU efectivo de la ruta
es menor que el de `tailscale0` (1280). Se arregla en el equipo desde el que te conectas:
`sudo ip link set dev tailscale0 mtu 1150` (temporal).

Si no usas usuarios aún, créalos en la Raspberry:
```bash
docker compose run --rm -it web python -m src.auth create-user alex
```

## 7. Comprobar que sobrevive a un reinicio
Los contenedores tienen `restart: unless-stopped`, así que vuelven solos si Docker arranca con el sistema. Para probar
solo BankPy sin tocar el resto de la Raspberry: `docker compose restart`. Reiniciar la máquina entera (`sudo reboot`)
solo si no sirve otros servicios importantes; después, `docker compose ps` y abre la URL.

## Uso diario
| Qué | Comando (en `~/BankPy`) |
|---|---|
| Ver el estado | `docker compose ps` |
| Logs del correo / del dashboard | `docker compose logs -f --tail 100 sync` / `... web` |
| Reiniciar | `docker compose restart` |
| Parar | `docker compose down` |
| Actualizar a una versión nueva | `git pull && docker compose up -d --build` |
| Cambiar el `.env` | editarlo y `docker compose up -d --force-recreate sync` |

Los logs de los contenedores van en hora UTC y se rotan solos (3 ficheros de 10 MB).

## Copias de seguridad
Una copia diaria a las 4:00, guardando las últimas 14, en `~/BankPy/data/backups/`:
```bash
crontab -e
# añade esta línea (ajusta la ruta si no es /home/usuario):
0 4 * * * cd /home/usuario/BankPy && docker compose exec -T sync python -m src.backup >> data/backup.log 2>&1
```
Esas copias están en la misma tarjeta SD: no protegen de que la tarjeta muera. De vez en cuando trae una a tu PC:
```bash
scp -r usuario@raspberry:~/BankPy/data/backups ~/bankpy-backups
```

## Si algo falla
- **`web` no pasa a healthy** → `docker compose logs web`.
- **Contraseña del buzón incorrecta** → `sync` registra `IMAP login failed` y espera **1 hora** entre intentos
  (para no bloquear tu cuenta de Google). Corrige el `.env` y `docker compose up -d --force-recreate sync`.
- **`permission denied` en `/data`** → los ficheros de `./data` deben pertenecer al uid de `BANKPY_UID`:
  `sudo chown -R $(id -u):$(id -g) ~/BankPy/data`.
- **El panel no se actualiza** → mira la hora «Actualizado» arriba; si avanza, el panel funciona y el problema está
  en el correo (`docker compose logs sync`).

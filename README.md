# Saucex Calls: registro público de calls de memecoins de Solana

Un registro de calls con el market cap de entrada, el pico alcanzado después y la hora exacta. Incluye las perdedoras. El archivo se puede verificar con su hash.

Mismo espíritu que otros datasets abiertos de calls, pero con nuestros propios datos y nuestro propio criterio.

## Contenido

- `calls.jsonl`: una call por línea (JSON Lines, UTF-8).
- `attest.json`: hash SHA-256 del archivo, número de filas y periodo.
- `verify.py`: comprueba el hash y valida cada fila.
- `tools/caller.py`: descubre tokens, filtra y apunta calls nuevas.
- `tools/pumpfun_listener.py`: escucha tokens nuevos de pump.fun en vivo y los evalúa con los mismos filtros.
- `tools/tracker.py`: actualiza precio actual y pico (el pico nunca baja).
- `tools/stats.py`: estadísticas sin red.
- `tools/calls_log.py`: registra quién llama qué en el grupo (para el ranking).
- `tools/leaderboard.py`: ranking de callers por mediana y pico.
- `tools/tg_bot.py`: bot del grupo (calls, ranking con puntos, PNL, alertas).
- `tools/dashboard.py`: panel web local con la tabla de calls y filtros.
- `tools/points.py`: puntuación por call con baselines por market cap.
- `tools/cards.py`: tarjetas PNG de PNL y del grupo.
- `tools/test_bot.py`: pruebas en seco (sin red ni Telegram).
- `watchlist.jsonl`: tokens vistos en el feed, pendientes de tener par o edad suficiente.

## Esquema

| Campo | Tipo | Significado |
|---|---|---|
| `mint` | string | Contrato del token en Solana (clave primaria) |
| `sym` | string | Ticker en el momento de la call |
| `t` | integer | Hora de la call (Unix, segundos) |
| `utc` | string | La misma hora en ISO-8601 UTC |
| `mc` | number | Market cap en USD al hacer la call (referencia de entrada) |
| `peak` | number | Máximo múltiplo alcanzado después de la call. Nunca baja |
| `tg` | integer/null | Número de mensaje en el canal público, si se publicó |
| `p0` | number | Precio de entrada (complementario) |
| `score` | integer | Nota de calidad 0-100 en el momento de la call |
| `last_mc` | number | Último market cap medido |
| `last_mult` | number | Último múltiplo medido (no es el pico) |
| `ms` | array | Hitos ya avisados en Telegram (2, 3, 5, 10). Evita repetir avisos |

`peak` empieza en `1.0` y solo sube. Un `peak` de `2.5` significa que la call llegó a 2,5 veces su market cap de entrada.

## Uso

Solo requiere Python 3.9 o superior, sin dependencias.

```bash
# Explorar candidatos sin guardar nada
python tools/caller.py

# Guardar las calls que pasan los filtros
python tools/caller.py --write

# Actualizar precio y pico, y regenerar attest.json
python tools/tracker.py --write

# Ademas avisar en Telegram los hitos x2/x3/x5/x10 (una vez por hito, con GIF)
python tools/tracker.py --write --send

# Ver el resumen sin red
python tools/stats.py

# Verificar el archivo
python verify.py
```

Para publicar en Telegram, el caller lee `TELEGRAM_BOT_TOKEN` y `TELEGRAM_CHAT_ID` del entorno. Nunca se guardan en el repo:

```bash
python tools/caller.py --write --send
```

En PowerShell:

```powershell
$env:TELEGRAM_BOT_TOKEN = "..."
$env:TELEGRAM_CHAT_ID = "@saucexcalls"
```

## Listener de pump.fun

Escucha el feed público de PumpPortal (`wss://pumpportal.fun/api/data`) y anota cada token nuevo en el segundo en que se crea. Después, cuando el token ya tiene par y edad mínima, aplica los mismos filtros del caller.

```bash
pip install -r requirements.txt

# Observar 2 minutos sin guardar nada
python tools/pumpfun_listener.py --seconds 120

# Guardar y publicar
python tools/pumpfun_listener.py --seconds 300 --write --send
```

Un token recién creado todavía no tiene par de mercado, así que la call no se publica hasta que aparece en DexScreener (normalmente al migrar).

Mientras sigue en la bonding curve (liquidez casi cero) no se descarta: se reintenta cada `--retry-minutes` (20 por defecto) hasta que migra, y caduca a las `--max-hours` (8 por defecto). Solo se da por descartado cuando ya migró y no pasa los filtros.

## Bot del grupo (tiempo real)

`tools/tg_bot.py` es el bot que vive en el grupo: recibe los mensajes al instante (long polling), apunta cualquier mint real que peguen los miembros, contesta si lo apuntó, mide los picos en segundo plano y responde a los comandos.

```bash
python tools/tg_bot.py            # bucle principal
python tools/tg_bot.py --once     # una pasada (prueba)
```

Comandos en el grupo:

- `/lb [1d|7d|30d|all] [top]`: ranking de callers con puntos (sistema de Phanes: cada call se mide contra la media de su tramo de market cap, `tools/points.py`).
- `/lb me` o `/lb @usuario`: estadísticas de un caller.
- `/calls [periodo] [Nx]`: últimas calls o screener en vivo (`/calls 1d 5x`).
- `/fc <ca>`: quién llamó primero un token.
- `/check <ca>`: todas las calls de un proyecto, en orden.
- `/kol [@usuario]`: ficha del caller, top 3, últimas 5 y logros.
- `/pnl <ca>`: tarjeta PNG brandeada (marca Saucex Calls) con el múltiplo, MC de entrada, ATH y ahora.
- `/gpnl [periodo]`: tarjeta resumen del grupo.
- `/elb [periodo]`: exporta el ranking a Excel (necesita `openpyxl`).
- `/th <ca>`, `/dev <ca>`, `/soc <ca>`, `/price <ca>`: holders, creador, redes y ficha.
- `/style`: menú de estilo de las tarjetas (colores de acento, números y textos, fondo). Presets `neon`, `gold`, `ice`, `mono`, `blood`; también `/style accent #ff5500`, `/style number gold`, `/style text #ffffff`, `/style bg skull|chrome` y `/style reset`. Se guarda por grupo y en Discord por servidor.
- `/vip`: membresía VIP y sus ventajas. Admin: `/vip add` (respondiendo al mensaje de la persona, `30` días por defecto), `/vip del`, `/vip list`, `/vip price 0.1 SOL / mes` y `/vip channel @canal`.
- `/me`: tus calls. `/help`: ayuda.

Guarda todo en `calls.db` (SQLite, local). Los picos se miden cada minuto con DexScreener (precio más alto de todos los pares) durante 30 días desde cada call. Cada aviso de hito manda un GIF generado con el múltiplo exacto y la marca Saucex Calls; si entre dos medidas cruza varios hitos, se manda solo el más alto. Además avisa de migraciones a DEX y de caídas del 60-70 % desde el ATH (una vez por call). Un hito solo se marca como enviado si Telegram lo acepta, y si dos usuarios llaman el mismo token se avisa una sola vez.

### Panel web (DApp)

`tools/dashboard.py` sirve un panel local con ranking, tabla de calls, filtros y métricas en `http://127.0.0.1:8787` (se actualiza solo cada 30 s). Lee `calls.db` en solo lectura.

```bash
python tools/dashboard.py
python tools/dashboard.py --host 0.0.0.0   # accesible desde tu red local
```

Para que arranque solo al iniciar sesión hay un acceso directo en la carpeta de inicio de Windows (`start_bot.bat`). Si quieres quitarlo, borra `SaucexCallsBot.lnk` de `%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup`.

Mientras el bot corre en el PC, el registrador del workflow queda desactivado (los dos no pueden leer los mensajes del grupo a la vez). Si el PC está apagado, no se registran calls nuevas, pero el workflow sigue publicando las calls del listener.

## Ranking de callers (sin bot)

`tools/calls_log.py` lee los mensajes del grupo con `getUpdates` y apunta en `calls_log.jsonl` quién pegó cada mint (usuario, hora, mensaje). `tools/leaderboard.py` cruza ese registro con los picos de `calls.jsonl` y ordena a los callers por mediana y mejor múltiplo.

```bash
# Registrar novedades del grupo (requiere TELEGRAM_BOT_TOKEN)
python tools/calls_log.py --read

# Ranking de los últimos 7 días (o --all, --days 30)
python tools/leaderboard.py
```

Para que el bot vea los mensajes de los miembros, en BotFather hay que desactivar el modo privacidad (`/setprivacy` → Disable) y el bot debe ser administrador del grupo. Sin eso solo ve comandos y respuestas dirigidas a él.

Cualquier mint real de Solana se acepta: si no acaba en `pump` ni está ya en `calls.jsonl`, se comprueba en la cadena (RPC de Solana, con DexScreener como respaldo). Un ticker suelto (`$PEPE`) no se puede asociar a un token con seguridad, así que no se registra. Con `--reply` el bot contesta en el grupo si apuntó la call o si el texto no parece un token.

## Ejecutarlo sin tu PC encendido

`.github/workflows/calls.yml` lo ejecuta en GitHub Actions cada 15 minutos: escucha 10 minutos, evalúa, publica en Telegram, actualiza los picos y avisa los hitos (x2, x3, x5, x10 con GIF), y guarda los datos en el repo.

Cada hito se avisa una sola vez por call: el campo `ms` de la fila recuerda cuáles ya se enviaron. La primera vez que el tracker ve una call antigua marca sus hitos ya alcanzados sin enviarlos, para no llenar el grupo de avisos retroactivos.

Para activarlo, en el repo de GitHub:

1. Settings → Secrets and variables → Actions → New repository secret.
2. Añade `TELEGRAM_BOT_TOKEN` y `TELEGRAM_CHAT_ID` (`@saucexcalls` o el ID numérico).

Con eso corre en la nube, sin depender de tu ordenador. También se puede lanzar a mano desde la pestaña Actions.

## Filtros del caller

Por defecto descarta tokens con:

- Liquidez menor de 15.000 USD o volumen 24h menor de 5.000 USD.
- Market cap fuera de 15.000 a 2.000.000 USD.
- Par con menos de 10 minutos de vida.
- Top-10 de holders por encima del 45 % (sin contar cuentas conocidas, como pools).
- Mint authority o freeze authority activos.
- Riesgos graves de RugCheck (rug, honeypot, mint ilimitado, etc.).
- Nota de calidad menor de 60.

Todos los umbrales se pueden cambiar con `--help`.

## Honestidad sobre los datos

- El pico es un techo observado, no un beneficio real: el token pudo tocarlo y caer sin que nadie vendiera ahí.
- El pico depende de que el tracker se ejecute: si no corre, el pico real puede ser mayor.
- El precio viene de DexScreener (orientativo, no precio garantizado de ejecución).
- Los filtros reducen el riesgo; no lo eliminan. Un rug puede ocurrir con buenos números.
- Esto no es consejo financiero.

## Licencia

- Datos (`calls.jsonl`, `attest.json`): CC0 1.0, dominio público.
- Código: MIT.

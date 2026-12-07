# Saucex Calls: registro público de calls de memecoins de Solana

Un registro de calls con el market cap de entrada, el pico alcanzado después y la hora exacta. Incluye las perdedoras. El archivo se puede verificar con su hash.

Mismo espíritu que otros datasets abiertos de calls, pero con nuestros propios datos y nuestro propio criterio.

## Contenido

- `calls.jsonl`: una call por línea (JSON Lines, UTF-8).
- `attest.json`: hash SHA-256 del archivo, número de filas y periodo.
- `verify.py`: comprueba el hash y valida cada fila.
- `tools/caller.py`: descubre tokens, filtra y apunta calls nuevas.
- `tools/tracker.py`: actualiza precio actual y pico (el pico nunca baja).
- `tools/stats.py`: estadísticas sin red.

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

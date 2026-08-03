

# API de Búsqueda de VIN de Bid.Cars — archivo de subastas autoalojado

Una alternativa autoalojada a las suscripciones de pago para historiales de VIN. Busca registros de subastas de Copart e IAAI (a través del directorio público de bid.cars) por VIN y **archiva permanentemente cada registro que encuentra en una base de datos SQLite local** — por lo que un VIN listado hoy seguirá devolviendo datos completos y válidos semanas o años después, incluso si el lote se elimina en la fuente original.

Diseñado para una carga de trabajo real: ~100k comprobaciones de VIN/mes, ~4% de tasa de aciertos, detalles completos de subasta + fotos para cada acierto.

## Por qué esto reemplaza una suscripción

```
                        ┌────────────────────────────────────────────┐
 your app ── VIN ──────▶│  this API                                  │
                        │  1. SQLite archive hit?  → return (no web) │
                        │  2. "not found" cached?  → return (no web) │
                        │  3. otherwise: scrape bid.cars (1 req/sec, │
                        │     retries, backoff), store forever,      │
                        │     return                                 │
                        └────────────────────────────────────────────┘
```

- **Los registros son permanentes.** Una vez que un VIN se captura, se sirve desde el disco para siempre. Los lotes vendidos son un hecho histórico y nunca se vuelven a raspar.
- **Los fallos también se almacenan en caché.** El ~96% de las comprobaciones son "nunca listados": esas respuestas se confían durante 7 días (configurable), por lo que las comprobaciones repetidas no cuestan nada y los vehículos listados recientemente aparecerán dentro de una semana. `refresh=1` fuerza una comprobación en vivo.
- **Las subastas pendientes convergen.** Un registro capturado antes de que terminara su subasta se vuelve a raspar al acceder a él después de 3 días, por lo que los precios de venta finales se completan automáticamente.
- **Respetuoso por diseño.** Un limitador de tasa global (predeterminado: 1 req/seg + jitter) en todos los hilos, reintentos con retroceso exponencial y suplantación de TLS de navegador. ~3-4k recuperaciones a la fuente/día en el peor de los casos: muy por debajo del límite.

**Costo de ejecución: un único VPS de $5–8/mes** (1 vCPU / 1 GB es suficiente: SQLite, sin servicios externos). Con el archivado de fotos activado, añade ~2 GB de disco/mes a 4k vehículos/mes, o déjalo desactivado y almacena solo las URLs del CDN.

## Inicio rápido (Docker — recomendado)

```bash
git clone https://github.com/AhsanRiaz786/bid.cars-api
cd bid.cars-api
cp .env.example .env
# set API_KEY in .env:  python3 -c "import secrets; print(secrets.token_urlsafe(32))"
docker compose up -d --build
curl http://127.0.0.1:8000/health
```

El archivo reside en el volumen `bidcars_data` y sobrevive a las reconstrucciones y actualizaciones. Haz una copia de seguridad copiando `/data/bidcars.db` (y `/data/photos` si el archivado está activado).

### Sin Docker

```bash
python3 -m venv venv && source venv/bin/activate
pip install -r requirements.txt
API_KEY=changeme gunicorn -w 1 --threads 16 -b 0.0.0.0:8000 server:app
```

> Mantén `-w 1` (un único trabajador, muchos hilos): el limitador de tasa global que protege la IP de tu servidor vive dentro del proceso. El raspado está limitado por E/S, por lo que los hilos proporcionan toda la concurrencia que esta carga de trabajo necesita.

## Precarga del archivo

¿Tienes una lista de VINs que ya pagaste para buscar? Impórtalos una vez para que el tráfico del primer día se sirva desde la caché:

```bash
python warm_cache.py vins.txt      # one VIN per line; ~1 VIN/sec for new ones
```

## API

Todos los endpoints `/api/*` requieren el encabezado `X-API-Key` cuando `API_KEY` está configurado (configúralo siempre en producción).

### `GET /api/lookup?vin=4JGDA5HB8HA881503`

Búsqueda individual con prioridad en caché. Añade `&refresh=1` para forzar un raspado en vivo.

```json
{
  "success": true,
  "vin": "4JGDA5HB8HA881503",
  "source": "cache",
  "lookup_url": "https://bid.cars/en/lot/0-43890783/...",
  "first_seen_at": "2026-07-01T09:12:44Z",
  "updated_at": "2026-07-01T09:12:44Z",
  "archived_photos": [],
  "data": {
    "lot": "0-43890783", "auction": "iaai",
    "title": "2017 Mercedes-Benz GLE 350",
    "year": 2017, "make": "Mercedes-Benz", "model": "GLE 350",
    "status": "sold", "final_bid": 13250.0,
    "actual_cash_value": 16610.0, "estimate_repair_cost": 4200.0,
    "odometer": 32431, "primary_damage": "Front End",
    "location": "Phoenix (AZ)", "seller": "State Farm Insurance",
    "sale_document": "Salvage Title (Arizona)",
    "photo_urls": ["https://pluto.bid.cars/photos/..."]
  }
}
```

`source` indica de dónde proviene la respuesta: `cache`, `live`, `refreshed`, `cache_stale` (fuente caída, se sirve copia antigua), `negative_cache`.

No encontrado → `404` con `{"error": "vin_not_found", "source": "live|negative_cache"}`.
Fuente inalcanzable y nada en caché → `503 upstream_error` (seguro para reintentar).

### `POST /api/batch`

```json
{ "vins": ["VIN1", "VIN2"], "refresh": false }
```

Hasta `BATCH_MAX` (predeterminado 100) VINs; duplicados resueltos una vez; resultados en orden de entrada; los errores por VIN nunca fallan todo el lote. Los VIN en caché se devuelven al instante, los nuevos se ponen en cola a través del limitador de tasa (~2s cada uno).

### `GET /api/records/<vin>`

Lee **solo** el archivo local — nunca realiza raspados. Úsalo para comprobar "¿ya lo capturé?" sin costo alguno en la fuente.

### `GET /api/photos/<vin>`

URLs de fotos del CDN más archivos archivados localmente (servidos en `/api/photos/<vin>/<file>` cuando `ARCHIVE_PHOTOS=true`).

### `GET /api/stats`

Tamaño del archivo, contadores por día (búsquedas, aciertos en caché, raspados, errores) y `upstream_requests_saved_last_30_days` — el número que demuestra que la caché está cumpliendo su función.

### `GET /health`

Comprobación de actividad sin autenticación para monitores de tiempo de actividad.

## Configuración

Todo es una variable de entorno (consulta `.env.example`):

| Variable | Predeterminado | Significado |
|---|---|---|
| `API_KEY` | *(vacío)* | Requiere `X-API-Key` en `/api/*`. **Configúralo en producción.** |
| `DB_PATH` | `data/bidcars.db` | Ubicación del archivo SQLite |
| `NEGATIVE_TTL_HOURS` | `168` | Tiempo que se confían las respuestas "no encontrado" |
| `REFRESH_PENDING_HOURS` | `72` | Vuelve a comprobar registros cuya subasta no había concluido |
| `REFRESH_NOT_SOLD_HOURS` | `336` | Vuelve a comprobar lotes "no vendidos" (se vuelven a listar) |
| `MIN_REQUEST_INTERVAL` | `1.0` | Segundos globales entre solicitudes a la fuente |
| `BATCH_MAX` / `BATCH_WORKERS` | `100` / `4` | Tamaño del lote / concurrencia |
| `ARCHIVE_PHOTOS` | `false` | Descarga fotos al disco (`PHOTOS_DIR`) |

## Cálculo de capacidad (carga de trabajo del cliente)

| | Volumen | Solicitudes a la fuente |
|---|---|---|
| Comprobaciones mensuales de VIN | 100,000 | — |
| Fallos de primera vez (~96%) | ~96,000 → en caché negativa | ≤ 1 solicitud de búsqueda c/u |
| Aciertos de primera vez (~4%) | ~4,000 → archivados permanentemente | 2 solicitudes c/u (búsqueda + página del lote) |
| Comprobaciones repetidas | cuantas sean | **0** |

Peor caso ≈ 104k solicitudes a la fuente/mes ≈ promedio de 2.4/minuto — el limitador predeterminado (1/seg) deja un margen de >20×, y cada mes repetido se vuelve más barato a medida que el archivo y la caché negativa se llenan.

## Notas operativas (sinceras)

- Esto raspa las páginas públicas de bid.cars. El analizador (`parser.py`) está aislado para que los cambios en el marcado sean una corrección de un solo archivo; vigila `scrape_errors` en `/api/stats` — un pico repentino significa que el sitio cambió o tu IP está siendo limitada.
- Si bid.cars está brevemente caído, los VIN en caché siguen respondiendo (`cache_stale`); solo los VIN nunca vistos devuelven `503`.
- SQLite es una decisión intencional: esta es una carga de trabajo intensiva en lectura y de nodo único. Con 4k registros nuevos/mes, la DB crece ~10–15 MB/mes. No hay servidor de base de datos que ejecutar.

## Desarrollo

```bash
pip install -r requirements-dev.txt
pytest -v          # 25 tests, no network needed (fixtures + fake scraper)
```

```
bid.cars-api/
├── server.py       # Flask API (thin HTTP layer)
├── service.py      # cache-first resolution policy
├── scraper.py      # polite bid.cars client (rate limit, retries)
├── parser.py       # HTML → structured record
├── db.py           # SQLite archive + negative cache + stats
├── photos.py       # optional background photo archiver
├── config.py       # env-driven settings
├── warm_cache.py   # bulk VIN importer
└── tests/          # offline test suite
```

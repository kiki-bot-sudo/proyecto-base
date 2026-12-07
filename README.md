# Examen Unidad III — Auditoría y corrección de un dashboard financiero

Proyecto FastAPI + Strawberry GraphQL con un dashboard en JavaScript. Se corrigieron
cuatro defectos: aislamiento entre empresas, serie financiera, idempotencia y respuestas
asíncronas fuera de orden.

---

## 1. Ejecución

### Requisitos previos

- Python 3.10 o superior (probado con Python 3.15).
- Git.
- Un navegador moderno.

### Pasos

```bash
git clone https://github.com/kiki-bot-sudo/proyecto-base.git
cd proyecto-base

python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
python -m pip install -r requirements.txt

pytest                              # ejecuta todas las pruebas
uvicorn app.main:app --reload       # inicia la aplicación
```

- Dashboard: <http://127.0.0.1:8000>
- GraphiQL: <http://127.0.0.1:8000/graphql> (ejemplos en `operaciones.graphql`).
  En el panel *Headers* agrega `{ "Authorization": "Bearer admin-empresa-a" }`.
- Si el puerto 8000 está ocupado: `uvicorn app.main:app --reload --port 8001`.

No se agregaron variables de ambiente ni configuración adicional. Los datos viven en
memoria: reiniciar el servidor restaura los datos iniciales.

### Sesiones de demostración

Son identificadores de demostración definidos en `app/store.py`, no secretos reales.

| Sesión                  | Empresa | Permisos                                                 |
|-------------------------|---------|----------------------------------------------------------|
| `admin-empresa-a`       | A       | `accounts.read`, `transactions.read`, `transactions.write` |
| `consulta-empresa-a`    | A       | `accounts.read`, `transactions.read`                     |
| `admin-empresa-b`       | B       | los tres permisos                                        |
| `sin-lectura-empresa-a` | A       | ninguno                                                  |

### Resultado esperado de `pytest`

```
15 passed, 1 warning
```

El *warning* es un aviso de deprecación de Starlette/HTTPX y no es una falla.

---

## 0. Diagnóstico inicial (TODO 0)

Estado inicial de `pytest`: **4 passed, 8 failed, 3 skipped**, como indicaba el enunciado.

| # | Síntoma reproducido | Evidencia | Hipótesis inicial |
|---|---------------------|-----------|-------------------|
| 1 | Banco 1–7 nov devuelve saldo inicial `1000.00` (esperado `1200.00`), solo 3–4 puntos en lugar de 7 y un saldo final inflado por `9999.00`. | `test_series_preserves_financial_invariants`, `test_partial_period_…`, `test_cash_…`, `test_savings_…` fallan; consulta `SerieBanco` en GraphiQL. | `build_financial_series` no suma los movimientos anteriores a `fromDate`, no filtra `is_active` y solo itera los días que tienen movimientos. |
| 2 | Con `admin-empresa-a` la consulta de `account-b-private` devuelve datos de la Empresa B (saldo `7500.00`). Lo mismo con `account-a-closed`. | `test_foreign_account_is_not_visible`, `test_inactive_account_is_not_available`. | `get_account_for_session` solo comprueba que la cuenta existe; no compara empresa ni estado. |
| 3 | El botón **Ejecutar doble envío** devuelve `firstId` ≠ `secondId` y el saldo sube dos veces. | `test_repeating_the_same_key_…`, `test_reusing_a_key_…`. | `Store.create_transaction` ignora `idempotency_key` y siempre inserta. |
| 4 | Consulta lenta (1.2 s) seguida de otra sin retraso: la gráfica muestra el segundo período y luego regresa al primero. | Reproducido en el navegador con los pasos del enunciado. | `loadSeries` pinta cualquier respuesta que llegue, sin saber si es la más reciente. |

**Orden de trabajo:** 1) aislamiento (seguridad, porque fuga datos de otra empresa y además
`get_account_for_session` se reutiliza en la serie y en la mutación); 2) serie financiera;
3) idempotencia; 4) dashboard; 5) pruebas propias; 6) README.

---

## 2. Diagnóstico y decisiones

### TODO 1 — Aislamiento entre empresas (`app/services.py`)

- **Causa:** `get_account_for_session` solo validaba que la cuenta existiera.
- **Solución:** una sola condición rechaza con `ValidationError("Cuenta no disponible")`
  si la cuenta no existe, está inactiva o su `company_id` no coincide con el de la sesión.
  Primero se exige `accounts.read`. Como `build_financial_series` y `create_transaction`
  usan esta función, la misma regla protege consultas **y** mutaciones.
- **Alternativa descartada:** mensajes distintos ("cuenta inactiva", "pertenece a otra
  empresa"). Se descartó porque permiten enumerar cuentas de otras empresas.
  También se descartó filtrar solo en `list_accounts`: un cliente puede enviar
  cualquier `accountId` directamente por GraphQL.
- **Evidencia:** `test_foreign_account_is_not_visible`, `test_inactive_account_is_not_available`,
  `test_company_owner_can_read_its_account` y la prueba propia
  `test_company_a_cannot_create_transaction_in_company_b_account`.

### TODO 2 — Serie financiera (`app/services.py`)

- **Causa:** tres defectos: no sumaba movimientos activos anteriores al saldo inicial,
  incluía movimientos inactivos y generaba puntos solo para los días con movimientos.
- **Solución:**
  1. se ignoran los movimientos con `is_active == False`;
  2. los anteriores a `fromDate` se suman (ingreso +, egreso −) a `openingBalance`;
  3. los que están dentro de `[fromDate, toDate]` se agrupan por día;
  4. se recorre cada día desde `fromDate` hasta `toDate` con `timedelta(days=1)`;
     un día sin movimientos tiene `0.00` de ingresos y egresos;
  5. `balance += net` en cada día, así el último punto es `closingBalance`.
  Todo se calcula con `Decimal`; no hay importes escritos en el código.
- **Alternativa descartada:** rellenar los huecos con el último saldo después de ordenar
  los días existentes. Era más frágil (no cubre el inicio del período ni una cuenta sin
  movimientos, como Ahorro). Recorrer el calendario garantiza "exactamente una vez" por día.
- **Evidencia:** las cuatro pruebas visibles de serie y la prueba propia
  `test_single_day_period_on_inactive_day_ignores_inactive_and_keeps_balance`.

### TODO 3 — Idempotencia (`app/store.py`)

- **Causa:** `create_transaction` siempre creaba una fila nueva.
- **Solución:** dentro del mismo `with self._lock` se busca una transacción con la misma
  llave. Si existe y coinciden cuenta, fecha, tipo e importe (comparado como `Decimal`,
  por lo que `25`, `25.0` y `25.00` son iguales), se devuelve la existente. Si algún dato
  difiere se lanza `ValidationError("La llave de idempotencia ya se usó con otros datos")`.
  Si no existe, se inserta. El tipo ya llega normalizado en mayúsculas desde `services.py`.
- **Alcance de la llave:** **única en todo el almacén** (no por empresa). Es la opción más
  simple y estricta; con UUID generados en el cliente las colisiones entre empresas no son
  un caso real. La validación de cuenta (TODO 1) ocurre antes, así que una empresa no puede
  usar una llave para escribir en cuentas ajenas.
- **Alternativa descartada:** comprobar la llave fuera del lock y luego insertar. Dos
  peticiones simultáneas podrían pasar ambas la comprobación y crear dos filas
  (condición de carrera). También se descartó `ValueError`, porque GraphQL lo oculta.
- **Evidencia:** `test_repeating_the_same_key_…`, `test_reusing_a_key_…` y la prueba
  propia `test_same_key_with_equivalent_decimal_amount_is_the_same_operation`.

### TODO 4 — Respuestas fuera de orden (`dashboard/app.js`)

- **Causa:** `loadSeries` pintaba cualquier respuesta, aunque ya hubiera una petición
  más reciente; además el `catch` limpiaba el dashboard ante cualquier error.
- **Solución:** combinación de **AbortController** y **número de secuencia**:
  - al iniciar una consulta se aborta la anterior; el navegador cancela el `fetch`
    y la respuesta lenta nunca se procesa;
  - cada consulta guarda su número de secuencia; solo la más reciente puede pintar
    o limpiar el dashboard (cubre el caso en que la respuesta vieja ya había llegado
    cuando se abortó);
  - en el `catch`, un `AbortError` (o una respuesta obsoleta) se ignora: no muestra
    error ni borra el resultado nuevo.
  - `delayMs` se conserva para reproducir el caso.
- **Qué pasa con la petición anterior:** se cancela en el navegador. El servidor puede
  terminar de calcularla, pero su resultado se descarta.
- **Alternativa descartada:** deshabilitar el botón *Actualizar* mientras hay una
  consulta pendiente. Evita el problema pero obliga al usuario a esperar la consulta
  lenta que ya no le interesa.
- **Evidencia:** prueba manual con la sesión de Ana: 1–7 nov con retraso 1.2 s →
  *Actualizar*; inmediatamente 4–7 nov, *Sin retraso* → *Actualizar*. El dashboard
  queda en 4–7 nov y no regresa al primer período. En la pestaña *Network* del navegador
  la primera petición aparece como `(canceled)`.
  También lo automaticé con Chromium sin interfaz (DevTools Protocol) usando esos mismos pasos:
  con el `app.js` original el dashboard terminó en `2026-11-01 — 2026-11-07` (saldo inicial
  $1,200.00, la respuesta lenta sobrescribió la reciente); con la corrección terminó en
  `2026-11-04 — 2026-11-07` (saldo inicial $1,400.00).

### TODO 5 — Pruebas propias (`tests/test_student.py`)

| Prueba | Condición adicional que comprueba |
|--------|-----------------------------------|
| `test_single_day_period_on_inactive_day_ignores_inactive_and_keeps_balance` | Período de un solo día (`fromDate == toDate`) justo en el día del movimiento inactivo de 9,999: un único punto en cero y saldo inicial con todos los activos previos (`1400.00`). |
| `test_company_a_cannot_create_transaction_in_company_b_account` | La **mutación** entre empresas se rechaza sin crear filas, y un token inventado recibe `No autorizado`. |
| `test_same_key_with_equivalent_decimal_amount_is_the_same_operation` | `25`, `25.0` y `25.00` (y `income` en minúsculas) son la misma operación; una llave distinta con datos iguales sí crea otra fila. |

---

## 3. Resultados

- **pytest:** `15 passed, 1 warning` (0 fallidas, 0 omitidas).
- **Banco, 1 al 7 de noviembre de 2026:** saldo inicial **1200.00**
  (1000.00 base + 200.00 del 31 de octubre), saldo final **1450.00**.
- **Día sin movimientos:** el 3 de noviembre solo tiene el movimiento inactivo de 9,999.00,
  que no participa. Ese día aparece con ingresos `0.00`, egresos `0.00`, net `0.00` y
  conserva el saldo del día anterior (`1400.00`).
- **Llave repetida:** enviar dos veces `exam-key-001` (Banco, 2026-11-07, INCOME, 25.00)
  devolvió `tx-100` en ambas peticiones; solo existe una fila con esa llave.

---

## 4. Decisión arquitectónica

> Avisar al navegador cuando una cuenta entre en números rojos, aunque el cálculo se haga
> en segundo plano.

**Propuesta:** una combinación de **cola / publicación‑suscripción internamente** y
**SSE (Server‑Sent Events)** hacia el navegador.

**Flujo:**
1. `createTransaction` guarda el movimiento y, en la misma transacción de base de datos,
   un registro en una tabla *outbox* (`TransactionCreated`, con `event_id`).
2. Un proceso publica los eventos del outbox en una cola/bróker (p. ej. RabbitMQ o Redis Streams).
3. Un *worker* consume el evento, recalcula el saldo de la cuenta y, si pasa de ≥ 0 a < 0,
   publica `AccountOverdrawn` (con `event_id`, `company_id`, `account_id`) en un canal pub/sub.
4. El servidor web está suscrito a ese canal y lo reenvía por SSE solo a las conexiones
   de la empresa correspondiente (con permiso `accounts.read`).
5. El navegador muestra la alerta.

**Comunicación interna vs. transporte al navegador:** la cola/pub‑sub conecta servicios
del backend (durable, con reintentos y confirmaciones). SSE es solo el canal de entrega
al navegador: unidireccional servidor→cliente, sobre HTTP, con reconexión automática.
No se necesita WebSocket porque el navegador no envía mensajes por ese canal; el polling
se descarta porque agrega latencia y carga innecesaria.

**Consumidor desconectado:**
- Si el *worker* está caído, los eventos quedan en la cola y se procesan al volver.
- Si el navegador está desconectado, la alerta se guarda como notificación persistente;
  al reconectar, SSE envía `Last-Event-ID` y el servidor reenvía lo pendiente
  (o el dashboard consulta las notificaciones no leídas al cargar).

**Eventos duplicados:** las colas garantizan entrega *al menos una vez*. Cada evento lleva
un `event_id` único; el consumidor registra los `event_id` procesados (tabla con
restricción única) y omite los repetidos. Además, la alerta solo se emite en la transición
de saldo ≥ 0 a < 0, y el navegador ignora IDs de evento que ya mostró. Es la misma idea
que la llave de idempotencia del TODO 3.

---

## 5. Uso responsable de IA

- **Tareas en las que usé IA:** usé Claude Code (asistente de programación) para leer el
  proyecto, reproducir las fallas con `pytest`, proponer y aplicar las correcciones de los
  TODO 1–4, escribir las tres pruebas propias y redactar el borrador de este README.
- **Qué revisé o ajusté:** comprobé que la validación de cuenta (TODO 1) se ejecuta antes de
  la idempotencia, para que una llave no permita escribir en cuentas de otra empresa; que la
  comparación del importe se hace con `Decimal` y no con el texto original (`25` = `25.00`);
  que la búsqueda de la llave y la inserción quedaran dentro del mismo `with self._lock`; y
  que el `catch` del dashboard ya no limpia el resultado nuevo cuando se cancela la petición
  anterior.
- **Cómo comprobé las invariantes:** ejecuté `pytest` antes (4/8/3) y después (15/0/0),
  comparé la serie de Banco con la tabla del enunciado, probé en GraphiQL el acceso entre
  empresas y el doble envío, y reproduje en el navegador el caso de respuestas fuera de orden.

# AliExpress Affiliate para Home Assistant

Integración personalizada de Home Assistant que lee los pedidos de afiliado de
AliExpress desde el informe interno de **AliExpress Portals**
(`portals.aliexpress.com`) usando la **cookie de sesión del navegador**, y
expone los totales de ventas y comisiones separados por su situación.

> La API oficial de Open Platform da error 505 a las cuentas inscritas en el
> Programa de Influencers, por lo que esta integración usa directamente el
> endpoint que alimenta la tabla *Live Order Tracking* del panel de Portals.

Los sensores son:

- **Finales / liquidadas** (`Completed settlement`): comisiones ya verificadas
  y pagadas. Se acumulan de forma persistente y solo crecen.
- **Completadas y pagadas** (`Completed Orders` + `Completed Payments`):
  pedidos que aún no están liquidados. Se recalculan en cada actualización y
  pueden bajar (devoluciones, pedidos inválidos, etc.).

## Sensores

| Entidad | `state_class` | Contenido |
| --- | --- | --- |
| `sensor.aliexpress_affiliate_final_sales` | `total_increasing` | Importe de ventas de pedidos liquidados |
| `sensor.aliexpress_affiliate_final_commissions` | `total_increasing` | Comisión de pedidos liquidados |
| `sensor.aliexpress_affiliate_completed_or_paid_sales` | `total` | Importe de pedidos completados o pagados sin liquidar |
| `sensor.aliexpress_affiliate_completed_or_paid_commissions` | `total` | Comisión de pedidos completados o pagados sin liquidar |

Los identificadores se generan en inglés al crear las entidades (Home Assistant
no los traduce). El nombre visible sí se traduce: en español son "Ventas
finales", "Comisiones finales", "Ventas completadas o pagadas" y "Comisiones
completadas o pagadas".

Cada sensor incluye atributos con el número de pedidos, la divisa de liquidación,
la ventana consultada y el desglose por estado.

### Por qué `total_increasing` y `total`

- Las liquidadas no pueden volver atrás: AliExpress ya ha verificado el pedido y
  pagado la comisión. Por eso se acumulan y se publican como
  `total_increasing`, que es lo que Home Assistant espera para un contador que
  solo crece (estadísticas correctas en el panel de energía/histórico).
- Las completadas y pagadas sí pueden bajar: un pedido puede pasar a `Invalid`,
  ser reembolsado o no confirmarse. Publicarlas como `total_increasing` haría que
  Home Assistant interpretase cada bajada como un reinicio del contador. Por eso
  usan `total`.

> **Nota sobre `device_class`:** Home Assistant solo admite `state_class: total`
> para los sensores con `device_class: monetary`, y avisa (y con el tiempo
> rechazará) `total_increasing`. Como el requisito es que los importes
> liquidados sean `total_increasing`, esos dos sensores **no** declaran
> `device_class: monetary`; mantienen la unidad de la divisa de liquidación y el
> icono. Los sensores de pendientes sí usan `monetary` + `total`, que es la
> combinación oficialmente válida.

## Requisitos

1. Sesión iniciada en [AliExpress Portals](https://portals.aliexpress.com/).
2. La cabecera `Cookie` de la página *Live Order Tracking*. Es la misma sesión
   del navegador: da acceso a la cuenta, así que trátala como una contraseña.

No hace falta `tracking_id`, `access_token` ni claves de API.

## Instalación

### HACS (recomendado)

1. Añade este repositorio como repositorio personalizado de tipo *Integration*.
2. Instala **AliExpress Affiliate**.
3. Reinicia Home Assistant.

### Manual

Copia la carpeta `custom_components/aliexpress_affiliate` dentro de
`<config>/custom_components/` y reinicia Home Assistant.

La estructura debe quedar así:

```text
config/
└── custom_components/
    └── aliexpress_affiliate/
        ├── __init__.py
        ├── aggregation.py
        ├── config_flow.py
        ├── const.py
        ├── coordinator.py
        ├── diagnostics.py
        ├── manifest.json
        ├── portals.py
        ├── sensor.py
        ├── strings.json
        └── translations/
            ├── en.json
            └── es.json
```

## Configuración

1. Ve a **Ajustes → Dispositivos y servicios → Añadir integración**.
2. Busca **AliExpress Affiliate**.
3. Copia la cookie de sesión:
   1. Inicia sesión en [portals.aliexpress.com](https://portals.aliexpress.com/).
   2. Abre **Live Order Tracking**.
   3. Pulsa **F12 → Red/Network**, recarga con **F5**.
   4. Busca la petición `order_tracking.htm` (o `fetchEffectData.htm`).
   5. Copia el valor completo de la cabecera **Cookie** de la petición.
4. Pégalo en el formulario de la integración (se tolera pegar también el
   prefijo `Cookie:` y los saltos de línea del panel de red).

La integración valida la cookie consultando un día del informe. La cookie
caduca cada cierto tiempo (y al cerrar sesión); cuando eso ocurre Home
Assistant muestra una notificación de **reautenticación**: vuelve a copiar una
cookie nueva y pégala. No hace falta borrar la integración.

> **Seguridad:** la cookie se guarda en `.storage` de Home Assistant. Los
> diagnósticos la redactan. Si crees que se ha filtrado, cierra sesión en
> todos los dispositivos de AliExpress y cambia la contraseña: la cookie
> antigua dejará de servir.

### Opciones

Desde **Configurar** en la integración puedes cambiar:

| Opción | Por defecto | Rango | Descripción |
| --- | --- | --- | --- |
| `update_interval` | 30 min | 5–1440 | Cada cuánto se consulta el informe |
| `lookback_days` | 180 días | 1–180 | Días de pedidos que se consultan |

`lookback_days` se usa para:

- La ventana de los pedidos pendientes (completados + pagados).
- El *backfill* inicial de los pedidos liquidados la primera vez que se
  configura la integración.

## Cómo se calculan los totales

El panel carga la tabla desde
`https://portals.aliexpress.com/cps/report/fetchEffectData.htm`. La integración
usa ese mismo endpoint con la cookie de sesión, en páginas de 20 filas.

Los importes se publican en la divisa de liquidación que devuelve AliExpress
(`settledCurrency`); no se hace conversión de divisa. Vienen como texto decimal
(`"11.60"`) y se convierten a céntimos para agregarlos sin errores de coma
flotante.

### Pedidos liquidados (finales)

- Se consultan con `orderTimeType=EFFECT_SETTLED_TIME` y `orderStatus=SETTLED`.
- Se suman `completedOrderAmount` y (`estimatedCompletedCommission` +
  `newBuyerBonus`).
- La primera vez se pide el periodo `[ahora - lookback_days, ahora]`.
- En cada actualización se pide desde el último *checkpoint* menos 7 días de
  solape, para no perder filas indexadas con retraso (las filas liquidadas no
  cambian).
- Los pedidos se deduplican por `subOrderId` y el acumulado se guarda en
  `.storage` de Home Assistant. Por eso el sensor **solo crece**, incluso tras
  reiniciar Home Assistant, y las claves vistas se conservan al menos
  `lookback_days + 30` días para que una fila que siga apareciendo en el
  informe no se vuelva a contar.

### Pedidos completados o pagados (pendientes)

- Se consultan dos veces, con `orderTimeType=EFFECT_PAY_TIME`:
  - `orderStatus=PAID` (`Completed Payments`): `completedPaymentsAmount` y
    `estimatedPaymentCommission`.
  - `orderStatus=SETTLING` (`Completed Orders`): `completedOrderAmount` y
    `estimatedCompletedCommission`.
- Se suman los importes y comisiones actuales de ambos estados dentro de la
  ventana `lookback_days`.
- Cada actualización sustituye el valor anterior: si un pedido se invalida o se
  reembolsa, el total baja.

## Atributos de los sensores

- `orders`: número de pedidos incluidos.
- `currency`: divisa de liquidación devuelta por AliExpress.
- `last_update`: última actualización correcta.
- `since` (solo finales): inicio del acumulado persistente.
- `window_days` (solo pendientes): ventana consultada.
- `breakdown` (solo pendientes): ventas, comisiones y pedidos por estado.
- `note`: recordatorio de la semántica del sensor.

## Limitaciones

- El informe permite consultar como máximo **180 días** hacia atrás. El
  acumulado final empieza en la fecha de instalación menos `lookback_days`; no
  recupera el histórico anterior.
- El acumulado final depende de que la integración esté funcionando: al
  reactivarse se consulta el hueco desde el último checkpoint (con solape),
  limitado a 180 días. Si la integración está desactivada más de 180 días
  pueden perderse liquidaciones intermedias.
- La cookie caduca: hay que renovarla cuando Home Assistant pida
  reautenticación. Si se cierra la sesión en el navegador, la cookie guardada
  también deja de funcionar.
- La sesión debe seguir siendo válida. AliExpress puede añadir captchas o
  verificación adicional para sesiones automatizadas.
- Los importes son los que devuelve AliExpress en la divisa de liquidación de
  la cuenta; la integración no hace conversión de divisa.
- Es una integración **no oficial**: usa un endpoint interno del panel.
  AliExpress puede cambiarlo o añadir límites de uso en cualquier momento.

## Solución de problemas

- **`invalid_cookie`**: la cookie no vale o ha caducado. Inicia sesión de nuevo
  en Portals y copia una cookie fresca.
- **Aviso de reautenticación de AliExpress**: la sesión ha caducado. Pega una
  cookie nueva en el flujo que abre Home Assistant; no borres la integración.
- **`cannot_connect`**: comprueba la conexión a `portals.aliexpress.com`.
- **El sensor final no sube**: AliExpress tarda en liquidar (a veces semanas).
  Revisa el atributo `last_update` y los logs de Home Assistant.
- **Los totales no coinciden con el portal**: el portal puede mostrar otro
  periodo o incluir comisiones de incentivo. Los atributos `breakdown` y
  `orders` ayudan a comparar.

## Desarrollo

El código no tiene dependencias externas aparte de Home Assistant y `aiohttp`
(incluido en Home Assistant).

### Pruebas

Las pruebas usan `pytest-homeassistant-custom-component` (incluye Home Assistant
para poder arrancar la integración de verdad). Con `uv`:

```bash
uv sync --group dev
uv run pytest -q
```

Comprobaciones rápidas de estilo:

```bash
uvx ruff format custom_components tests
uvx ruff check custom_components tests
python -m compileall custom_components/aliexpress_affiliate
```

Las pruebas cubren:

- `tests/test_aggregation.py`: conversión de céntimos y comisiones.
- `tests/test_integration.py`: creación de los 4 sensores, valores, `state_class`,
  crecimiento y persistencia de los liquidados, flujo de configuración, flujo
  de opciones y limpieza del almacenamiento al borrar la integración.
- `tests/test_portals.py`: conversión de importes del informe, paginación del
  endpoint de Portals, detección de sesión caducada, flujo de configuración con
  cookie, reautenticación, sensores y redacción de la cookie en los diagnósticos.

Los diagnósticos están disponibles en **Ajustes → Dispositivos y servicios →
AliExpress Affiliate → Descargar diagnósticos**; la cookie se redacta
automáticamente.

## Licencia

MIT. Véase el archivo [LICENSE](LICENSE).

AliExpress y Alibaba son marcas de Alibaba Group. Este proyecto no está
afiliado ni respaldado por AliExpress.

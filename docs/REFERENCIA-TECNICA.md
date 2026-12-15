# Conciliado para Shopify — Referencia técnica

App autoalojada y de un solo comercio para tiendas Shopify en México. El comprador paga su pedido con **CoDi** desde la app de su banco. La app usa CoDi a través del **API de pey**. Cuando llega el webhook firmado de pey, el pedido pasa solo de "Pago pendiente" a "Pagado", con el `transactionId` de CoDi, el `trackingKey` y el banco emisor en la nota del pedido. Los pagos vencidos o que no cuadran quedan etiquetados para revisión. Nadie tiene que conciliar a mano ni pedir comprobantes por WhatsApp.

Es una entrada para el **Shopify Bounty** del Hackatón México 2026: AWS CDK (Python), Lambda (Python 3.12), API Gateway y DynamoDB.

> **Regla de oro.** Solo el servidor habla con pey, y lo único que marca un pedido como pagado es un **webhook de pey verificado**: firma Standard Webhooks válida, tolerancia de 300 s, deduplicación por `webhook-id` y por `transactionId`, y monto exacto. El navegador nunca lo decide, y una consulta a pey por sí sola tampoco.

---

## Arquitectura

```
 Comprador                         AWS (cdk deploy, una cuenta por comercio)                    pey / Shopify
 ─────────                         ────────────────────────────────────────                    ─────────────
 Página de agradecimiento ──POST /charges (session token)──▶ ApiFn ──POST /codi/qr───────────▶ api.pey.mx
 (Checkout UI extension)  ◀──QR + monto + vence + statusToken──┘ │   └─ Admin GraphQL: order ─▶ Shopify
        │  GET /status/{token} cada 3 s ──▶ ApiFn (solo lectura)  │
 "Pagar mi pedido" (/pay) ──POST /charges (pedido + correo)─────┘
                                                                  DynamoDB: charges · payments · webhook_events
 Banco del comprador ──paga──▶ Banxico/CoDi ──▶ pey ──POST /webhooks/pey (firmado)──▶ WebhookFn
                                                      verifica firma → dedupe → monto → PAID (transacción condicional)
                                                      └─ Shopify: nota + orderMarkAsPaid + tag codi-pagado
 EventBridge cada 5 min ──▶ ReconcileFn: reintenta Shopify, vence cobros (codi-vencido),
                            marca a revisar lo que pey reporta pagado sin webhook (nunca PAID),
                            cancela pedidos sin pago tras N minutos (desactivado por omisión)
```

| Ruta | Lambda | Qué hace |
|---|---|---|
| `POST /charges` | `ApiFn` | Crea el cobro CoDi (QR por omisión, push opcional) de un pedido. Autenticación: session token de Shopify (extensión, solo pedidos de menos de 60 min) o número de pedido más correo (página `/pay`). El monto sale de `totalOutstandingSet` leído en el servidor, nunca del cliente. Es idempotente: si hay un cobro vivo con el mismo monto, lo reutiliza. |
| `GET /status/{token}` | `ApiFn` | Estado de solo lectura para el comprador. El token es `orderId.HMAC`, así que no se pueden enumerar pedidos ajenos. |
| `GET /pay` | `ApiFn` | Página "Pagar mi pedido": pago diferido y respaldo de la extensión. |
| `POST /webhooks/pey` | `WebhookFn` | Verifica Standard Webhooks, deduplica, compara montos y marca pagado. |
| (programada) | `ReconcileFn` | Reconciliación cada 5 minutos. También se puede invocar a mano. |

**DynamoDB**, todas las tablas bajo demanda:
- `charges` (pk `charge_id`) con los GSI `by_order`, `by_status` y `by_pey_ref`. También guarda filas de control: `lease#<pedido>`, que evita crear dos cobros a la vez, y `paid#<pedido>`, que asegura un solo pago aceptado por pedido.
- `payments` (pk `transaction_id`). Un put condicional deduplica por transacción. El GSI disperso `by_sync` lista los pagos que todavía no se reflejan en Shopify.
- `webhook_events` (pk `webhook-id`). Deduplica las entregas. El `webhook-id` se registra **después** de procesar con éxito; si la Lambda falla o se agota el tiempo, el reintento de pey se procesa normalmente. TTL de 30 días.

Aceptar un pago es **una sola transacción de DynamoDB** con tres condiciones: el `transactionId` es nuevo, el cobro está `PENDING` o `EXPIRED`, y el pedido no tiene otro pago aceptado. Después se actualiza Shopify. Si Shopify falla, el pago queda registrado con `sync_pending` y el reconciliador lo reintenta. Un webhook con firma válida pero con datos inválidos (sin `transactionId`, monto no numérico o con fracciones de centavo) **no** se reintenta en bucle: se guarda como `REVIEW` (`MALFORMED`) con la clave `transactionId` (o `malformed#<webhook-id>` si falta), se etiqueta el pedido si se puede identificar y se responde 200. El 500 queda solo para fallas de infraestructura (DynamoDB o Secrets Manager); entonces pey reintenta, y procesar dos veces es inofensivo porque cada escritura está condicionada al `transactionId`.

**Estados de un cobro:** `PENDING` → `PAID` | `REVIEW` ("a revisar") | `EXPIRED` → `CANCELLED` | `SUPERSEDED`.

| Caso | Resultado |
|---|---|
| Firma inválida, sin encabezados o timestamp fuera de ±300 s | 401, no se escribe nada |
| Firma válida pero el cuerpo no es un objeto JSON | 200 y se registra el `webhook-id` para que pey no reintente; queda en el log `webhook_malformed_body`. No se escribe ningún pago |
| Mismo `webhook-id` repetido | 200, sin cambios |
| Mismo `transactionId` con otro `webhook-id` | 200, sin cambios |
| Monto distinto, de menos o de más | `REVIEW`, tag `codi-revisar` y nota con el monto recibido. **No** se marca pagado |
| Segundo pago al mismo QR (pey permite pagar un QR varias veces hasta que vence) | `REVIEW` (`ALREADY_PAID`) |
| Pago a un cobro cancelado o reemplazado (cambió el total) | `REVIEW` (`LATE_PAYMENT`) |
| El pedido se canceló o cambió en Shopify antes del pago | `REVIEW` (`ORDER_CHANGED`) |
| pey lista un pago `PAID` del QR pero nunca llegó un webhook verificado | `REVIEW` (`PAID_WITHOUT_WEBHOOK`). Nunca `PAID` por la consulta. Si el comercio reenvía el webhook desde los Webhook Logs de pey y llega verificado, entonces sí pasa a `PAID` |
| Webhook firmado pero mal formado (sin `transactionId`, monto inválido o con fracción de centavo, p. ej. `10.005`) | `REVIEW` (`MALFORMED`), 200 para que pey no reintente, nota con el monto "sin validar" |
| QR vencido sin pago | `EXPIRED` y tag `codi-vencido`. El comprador puede generar otro desde `/pay`. Si luego se paga, se quita `codi-vencido` |
| `PAID_WITHOUT_WEBHOOK` y después llega el webhook verificado | `PAID`, y se quita `codi-revisar` (`tagsRemove`). Otras revisiones del pedido conservan su tag |
| `CANCEL_AFTER_MINUTES` después de vencer, sin pago | `orderCancel` con reabastecimiento de inventario. **Desactivado por omisión** (0); actívalo con `-c cancelAfterMinutes=60` |

pey no tiene API de reembolsos, así que un pago "a revisar" se devuelve manualmente desde la banca del comercio.

## Estructura

```
infra/              CDK (Python): app.py y stack.py
src/conciliado/     Código de las Lambdas (solo stdlib más boto3)
  pey.py            Cliente de pey: POST /codi/qr, POST /codi/pn, GET /transaction/codi/qr/{id}
  webhook_verify.py Standard Webhooks (HMAC-SHA256, tolerancia de 300 s)
  shopify.py        Session token (HS256) y Admin GraphQL (client credentials)
  store.py          DynamoDB con escrituras condicionales
  service.py        Reglas de negocio: cobro, webhook, sincronización y reconciliación
  handlers.py       Entradas de las Lambdas
  pay_page.html     Página "Pagar mi pedido" (es-MX)
extensions/pago-pedido/   Checkout UI extension (Preact y componentes s-) para la página de agradecimiento
shopify.app.toml    Configuración de la app para Shopify CLI
tests/              pytest con moto (DynamoDB) y HTTP simulado (Shopify y pey)
scripts/push_secrets.py   Copia .env a Secrets Manager sin imprimir valores
```

## Configuración

La guía completa, de la API key de pey a la extensión de la página de agradecimiento, está en [DESPLIEGUE.md](DESPLIEGUE.md).

## Prueba de punta a punta (lo que ve el jurado)

1. En la tienda, compra el producto de MXN 0.01 y elige "CoDi (paga desde tu app bancaria)".
2. La página de agradecimiento muestra el QR, el monto, la cuenta regresiva de 10 minutos y los pasos.
3. Escanea el QR con tu app bancaria y paga.
4. pey envía `codi.qr.payment_received`. En CloudWatch (`WebhookFn`) aparecen `payment_accepted {"signature":"ok","amount":"ok"}` y `shopify_marked_paid {"orderMarkAsPaid":"ok"}`.
5. El bloque cambia a **"Pago recibido"**. En el admin, el pedido queda **Pagado**, con el tag `codi-pagado` y una nota con el `transactionId`, el `trackingKey` y el banco.
6. Si repites el mismo webhook desde los Webhook Logs de pey, no pasa nada. Si pagas dos veces el mismo QR antes de que venza, el segundo pago deja el pedido con el tag `codi-revisar` (el primero ya lo marcó pagado).

## Qué está verificado y qué se supone

**Verificado en la documentación oficial (revisado de nuevo el 7 dic 2026):**
- `POST /codi/qr`, con su cuerpo (`amount` en pesos, `concept` de 40 caracteres o menos, `expiration` 0 o de 360 s o más, `numRef` de 1 a 7 dígitos, `bankAccountId`, `metadata`) y su respuesta 201 (`id`, `qrString`). `POST /codi/pn`, con su cuerpo (`phoneNumber` de 10 dígitos, `expiration` de 360 s o más) y su respuesta (`transactionId`, `codiId`). `GET /transaction/codi/qr/{id}`. Todo esto está en `https://docs.pey.mx/openapi.json`.
- Payloads de los webhooks `codi.qr.payment_received` y `codi.pn.payment_received`, con `metadata.externalMetadata`. Están en las páginas `docs.pey.mx/docs/webhooks/codi/qr/` y `/pn/`. La sección `webhooks` del `openapi.json` existe pero está vacía.
- La firma Standard Webhooks y una sola URL de webhook por API key, según `docs.pey.mx/docs/webhooks/introduction/` y el tutorial de webhooks.
- Shopify Admin GraphQL 2026-10: `orderMarkAsPaid(input: {id})`, que no acepta referencia de pago, por eso se usan nota y tags; `tagsAdd`, `orderUpdate(note)`, `orderCancel` y los campos de `Order` que usamos.
- La verificación del session token: HS256 con el client secret, `aud` igual al client id, la tienda tomada de `dest` y 10 s de tolerancia. Es la misma lógica que `verify_checkout_ui_ext_req` en `Shopify/shopify-app-python`.
- El client credentials grant: `POST /admin/oauth/access_token`, cuerpo form-encoded, según `Shopify/example-auth--client-credentials-grant`.

**Supuesto, se confirma con el primer cobro real (todavía NO verificado: el backend ya está desplegado en AWS con su webhook de pey, pero no ha llegado un pago real ni se ha desplegado la extensión en Shopify):**
- Que el `amount` del webhook es exactamente el monto del QR, sin comisión al pagador. Evidencia documental a favor: el ejemplo del webhook QR trae `amount: 150` y el ejemplo de `GET /transaction/codi/qr/{id}` trae `amount: 100` con `amountBreakdown: {base: 100}`. Evidencia en contra: el ejemplo de `GET /transaction/{id}` (CoDi push, `API_CODI_PN`) trae `amount: 102.5` con `{base: 100, fee: 2.5}`, y el webhook solo documenta `amount` ("el monto recibido"), sin desglose. Si pey sumara una comisión, todos los pagos caerían en "a revisar": es seguro, pero el demo no mostraría "Pagado". Por eso el primer paso del go-live es un cobro real de MXN 0.01 revisando el payload en los Webhook Logs de pey (ver [Operación › Puesta en producción](OPERACION.md#puesta-en-producción)). La comparación se queda exacta: no se agrega tolerancia ni se acepta un pago por una consulta.
- Que en push, el `transactionId` del webhook es el mismo que devolvió `POST /codi/pn` (ambos se describen como el ULID de la transacción). Como respaldo, también se busca por `metadata.externalMetadata.chargeId`.
- Que `orderConfirmation.order.id` termina en el id numérico del pedido. El servidor toma el número final y arma `gid://shopify/Order/<n>`.
- Las versiones de `@shopify/ui-extensions` (`2026.10.x`), los nombres exactos de algunas props de los componentes `s-` y la búsqueda `orders(query: "name:<n>")`. La extensión no se ha desplegado.
- Las plantillas de correo de Shopify (variables Liquid del paso 6).

**No se usa:** payment links, reembolsos ni payouts. pey no tiene API de reembolsos.

## Limitaciones conocidas

- **El session token prueba la tienda, no el pedido.** Para acotarlo, la extensión solo cobra pedidos con menos de 60 minutos de creados (`extensionOrderMaxAgeMinutes`); los más viejos se pagan desde `/pay` con número de pedido y correo. Es una mitigación parcial: alguien con un token válido de la tienda que adivine el id de un pedido reciente podría generar su QR y ver nombre y monto. El dinero siempre va a la cuenta del comercio.
- **Doble pago poco común.** Si al comprador le quedan menos de 60 s del QR y pide otro, el anterior sigue vigente en pey hasta que vence; si paga los dos, el segundo queda "a revisar" (`ALREADY_PAID`). Lo mismo si tiene un QR vivo y pide el cobro push. No se marca el anterior como reemplazado porque eso convertiría un pago legítimo al QR viejo en "a revisar". El índice `by_order` es eventualmente consistente, así que dos solicitudes casi simultáneas podrían no ver el cobro recién creado (el lease de 20 s cubre las concurrentes).
- **`/pay` necesita acceso a datos protegidos de clientes (email).** Sin esa aprobación la búsqueda falla, y es el único camino para quien sale de la página de agradecimiento sin pagar.
- **Solo se construyó la página de agradecimiento** (`purchase.thank-you.block.render`). El bloque en "Estado del pedido" (cuentas de cliente) no está construido.
- **Nombre de la app.** Las reglas de nombres de la App Store de Shopify podrían rechazar un nombre que contenga "Shopify". Para el bounty (app de un solo comercio, sin listado público) no aplica, pero para publicarla habría que renombrarla.
- La cuenta regresiva usa la hora del servidor (`serverNow`), no el reloj del dispositivo.

## Checklist del bounty

- [x] **AWS CDK en Python**: `infra/app.py` y `infra/stack.py`. `npx aws-cdk synth` funciona sin credenciales.
- [x] **Lambda en Python 3.12**: tres funciones (`ApiFn`, `WebhookFn` y `ReconcileFn`), ARM64, solo stdlib más boto3.
- [x] **API Gateway** REST: `POST /charges`, `GET /status/{token}`, `GET /pay` y `POST /webhooks/pey`, con CORS y throttling por método.
- [x] **DynamoDB** con datos reales: cobros, pagos y eventos de webhook, con escrituras condicionales y transacciones para la idempotencia.
- [x] **Secretos** en Secrets Manager, leídos en tiempo de ejecución. Nada en el código, en el repo ni en el navegador.
- [x] **Integración con Shopify**: Admin GraphQL (`orderMarkAsPaid`, `tagsAdd`, `orderUpdate`, `orderCancel`) y una Checkout UI extension en la página de agradecimiento.
- [x] **Cobro CoDi real con el API de pey** (`POST /codi/qr`, push opcional con `POST /codi/pn` detrás de `pushEnabled`), y reacción solo al webhook firmado.
- [x] **Sin ruta de pago simulada** en el producto. Los dobles de prueba viven solo en `tests/`.
- [x] **Un solo comercio**: cobra únicamente a la cuenta del titular de las credenciales (la cuenta CoDi ligada a la API key, o `PEY_BANK_ACCOUNT_ID` si se define). No cobra a nombre de terceros.
- [x] **Nombre** sin "CoDi" ni "pey". La app usa CoDi a través del API de pey.
- [ ] Credenciales productivas propias cargadas y primer cobro real de MXN 0.01. Pendiente del titular.
- [ ] Extensión desplegada y aprobada con network access. Pendiente de la tienda de desarrollo.

## Declaración de trabajo previo y de terceros

- La lógica de verificación de Standard Webhooks y las reglas de validación del QR se portaron a Python desde el paquete TypeScript `@caja/pey` del mismo equipo, escrito dentro de la ventana del hackatón. Aquí no se importa nada de ese repo.
- El vector de prueba de Standard Webhooks viene de la especificación pública.
- La página `/pay` carga `qrcode-generator@1.4.4` desde cdnjs, con SRI, para dibujar el QR en el navegador. El QR solo codifica el `qrString` público de pey.

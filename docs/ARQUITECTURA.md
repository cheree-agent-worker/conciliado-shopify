# Arquitectura

Conciliado tiene tres piezas. La **extensión de checkout** vive en Shopify. La **página "Pagar mi pedido"** la sirve el backend. El **backend serverless** vive en la cuenta de AWS del comercio. Solo el backend habla con pey y con la Admin API de Shopify.

## Principios

1. **Solo un webhook verificado marca un pedido como pagado.** Ni la extensión, ni la página `/pay`, ni una consulta a pey lo pueden hacer. Si pey reporta un pago que nunca llegó por webhook, el pedido queda "a revisar".
2. **El monto lo decide el servidor.** Se lee `totalOutstandingSet` del pedido en Shopify al crear el cobro. El cliente no manda montos.
3. **Monto exacto al centavo.** Lo demás se registra como `REVIEW` con su motivo y se etiqueta el pedido `codi-revisar`.
4. **Primero el dinero, después Shopify.** El pago se registra en DynamoDB y luego se sincroniza a Shopify. Si Shopify falla, el reconciliador reintenta.
5. **Un comercio por despliegue**, con sus propias credenciales de pey y de Shopify.

## Componentes

```mermaid
flowchart TB
  subgraph Shopify
    EXT["Extensión pago-pedido<br/>ThankYou.jsx"]
    ADMIN[Admin GraphQL 2026-10]
    MAIL[Correo de confirmación]
  end
  subgraph AWS["AWS del comercio"]
    APIGW[API Gateway<br/>límites por ruta]
    API[ApiFn<br/>/charges · /status · /pay]
    WH[WebhookFn<br/>/webhooks/pey]
    EB[EventBridge<br/>cada 5 min]
    RC[ReconcileFn]
    T1[(charges)]
    T2[(payments)]
    T3[(webhook_events)]
    SM[(Secrets Manager)]
  end
  PEY[api.pey.mx]

  EXT -->|session token| APIGW
  MAIL -->|liga| APIGW
  APIGW --> API & WH
  EB --> RC
  API & WH & RC --> T1 & T2
  WH --> T3
  API & WH & RC --> SM
  API -->|POST /codi/qr · /codi/pn| PEY
  RC -->|GET /transaction/codi/qr/id| PEY
  API & WH & RC -->|client credentials| ADMIN
  PEY -->|webhook firmado| APIGW
```

| Módulo | Responsabilidad |
|---|---|
| `src/conciliado/handlers.py` | Entradas de las tres Lambdas y ruteo HTTP. |
| `src/conciliado/service.py` | Reglas de negocio: `create_charge`, `handle_webhook`, sincronización y `reconcile`. |
| `src/conciliado/store.py` | DynamoDB con escrituras condicionales y transacciones. |
| `src/conciliado/webhook_verify.py` | Standard Webhooks (HMAC-SHA256, 300 s). |
| `src/conciliado/shopify.py` | Verificación del session token y cliente Admin GraphQL. |
| `src/conciliado/pey.py` | Cliente de pey. |
| `src/conciliado/status_token.py` | Token `orderId.HMAC` para consultar estado sin enumerar pedidos. |
| `src/conciliado/money.py` | Conversión exacta entre pesos y centavos. |
| `src/conciliado/pay_page.html` | Página "Pagar mi pedido" (es-MX). |
| `extensions/pago-pedido/` | Bloque de la página de agradecimiento (Preact y componentes `s-`). |
| `infra/stack.py` | Stack CDK con todo lo anterior. |

## Flujo de un pago

```mermaid
sequenceDiagram
  autonumber
  actor C as Comprador
  participant X as Extensión (Shopify)
  participant A as ApiFn
  participant S as Shopify Admin
  participant D as DynamoDB
  participant P as pey
  participant W as WebhookFn

  C->>X: Termina el pedido con "CoDi"
  X->>A: POST /charges + session token
  A->>A: Verifica token (HS256, aud, dest)
  A->>S: Lee pedido: método de pago, totalOutstandingSet
  A->>D: lease#pedido (evita cobros duplicados)
  A->>P: POST /codi/qr (monto, metadata)
  P-->>A: id + qrString
  A->>D: charges PENDING
  A-->>X: QR, monto, vencimiento, statusToken
  loop cada 3 s
    X->>A: GET /status/{statusToken}
  end
  C->>P: Paga desde su banco (CoDi)
  P->>W: POST /webhooks/pey (firmado)
  W->>W: Firma, ventana 300 s, dedupe
  W->>D: Transacción: payments + paid#pedido + charge PAID
  W->>S: nota + orderMarkAsPaid + tag codi-pagado
  W->>D: webhook_events (después de procesar)
  W-->>P: 200
  X->>A: GET /status
  A-->>X: PAID → "Pago recibido"
```

Si Shopify falla al marcar el pedido, el pago queda con `sync_pending` y `ReconcileFn` lo reintenta cada 5 minutos.

## Estados de un cobro

```mermaid
stateDiagram-v2
  [*] --> PENDING
  PENDING --> PAID: webhook verificado, monto exacto
  PENDING --> REVIEW: monto distinto, pedido cambiado, mal formado
  PENDING --> EXPIRED: venció sin pago (tag codi-vencido)
  EXPIRED --> PAID: webhook tardío con monto exacto
  EXPIRED --> CANCELLED: CANCEL_AFTER_MINUTES (apagado por defecto)
  PENDING --> SUPERSEDED: cambió el total del pedido
  PAID --> PAID: segundo pago al mismo QR → REVIEW ALREADY_PAID
```

La tabla completa de casos del webhook (firma inválida, duplicados, `LATE_PAYMENT`, `ORDER_CHANGED`, `PAID_WITHOUT_WEBHOOK`, `MALFORMED`) está en [REFERENCIA-TECNICA.md](REFERENCIA-TECNICA.md#arquitectura).

## Modelo de datos

Tres tablas de DynamoDB bajo demanda, con recuperación a un punto en el tiempo en `charges` y `payments`:

| Tabla | Llave | Índices | Para qué |
|---|---|---|---|
| `charges` | `charge_id` | `by_order`, `by_status`, `by_pey_ref` | Cobros, más filas de control `lease#<pedido>` (un cobro a la vez) y `paid#<pedido>` (un solo pago aceptado por pedido). |
| `payments` | `transaction_id` | `by_sync` (disperso) | Un pago por transacción CoDi; `by_sync` lista los que faltan reflejar en Shopify. |
| `webhook_events` | `webhook-id` | — | Deduplicación de entregas, TTL de 30 días. Se escribe después de procesar con éxito. |

## Autenticación entre piezas

| Canal | Mecanismo |
|---|---|
| Extensión → backend | Session token de Shopify: HS256 con el client secret, `aud` = client id, tienda en `dest`, 10 s de tolerancia. Solo pedidos de menos de 60 minutos. |
| Página `/pay` → backend | Número de pedido más correo del comprador. |
| Navegador → `/status` | Token `orderId.HMAC`; no se pueden adivinar pedidos ajenos. |
| pey → backend | Standard Webhooks sobre el cuerpo crudo, 300 s. |
| Backend → Shopify | Token de client credentials grant (24 h, se renueva solo). Scopes `read_orders,write_orders`. |
| Backend → pey | API key desde Secrets Manager, releída cada 5 minutos. |

## Decisiones de diseño

| Decisión | Alternativa descartada | Por qué |
|---|---|---|
| Método de pago manual + extensión de agradecimiento | Payments App de Shopify | Las Payments Apps requieren aprobación de Shopify como socio de pagos; un método manual funciona hoy en cualquier tienda. |
| Nota + tags + `orderMarkAsPaid` | Transacción con referencia | `orderMarkAsPaid` no acepta referencia de pago; la nota conserva `transactionId`, clave de rastreo y banco. |
| Registrar `webhook-id` después de procesar | Antes de procesar | Si la Lambda falla a la mitad, el reintento de pey se procesa completo; las escrituras condicionales evitan el doble efecto. |
| Reconciliador programado | Solo webhooks | Cubre fallas de Shopify, vencimientos y pagos que pey reporta sin webhook (estos van a revisión, nunca a pagado). |
| Un `lease` por pedido de 20 s | Bloqueos optimistas solamente | El índice `by_order` es eventualmente consistente; el lease evita dos QR simultáneos. |
| Python solo con stdlib + boto3 | Frameworks | Arranque en frío corto y nada que parchar en el Lambda. |

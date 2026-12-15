# Operación

Guía para quien opera una tienda Shopify con Conciliado ya desplegado.

## Revisión diaria (2 minutos)

En el admin de Shopify, **Pedidos**, filtra por tag:

| Tag | Significado | Acción |
|---|---|---|
| `codi-pagado` | Pago verificado por webhook. La nota trae `transactionId`, clave de rastreo y banco. | Surtir el pedido. |
| `codi-revisar` | El dinero llegó pero no cuadra (monto, pedido cambiado, pago doble…). La nota trae el motivo y el monto recibido. | Ver [Pagos "a revisar"](#pagos-a-revisar). |
| `codi-vencido` | El QR venció sin pago. | Nada, o recordar al cliente la liga "Pagar mi pedido". Si luego paga, el tag se quita solo. |

Además, en **portal.pey.mx > Webhook Logs**, las entregas recientes deben tener respuesta `200`.

## Puesta en producción

pey no tiene sandbox, así que la primera prueba es con dinero real a tu propia cuenta:

1. Compra el producto de MXN 0.01 con "CoDi (paga desde tu app bancaria)" y paga el QR.
2. En CloudWatch (`WebhookFn`) deben aparecer `payment_accepted` y `shopify_marked_paid`.
3. El pedido debe quedar **Pagado** con `codi-pagado`.
4. **Si queda `codi-revisar` con un monto mayor al del QR**, pey está sumando una comisión al `amount` del webhook. Revisa el payload en Webhook Logs. Conciliado no acepta tolerancias de monto por diseño: decide con el equipo si el precio del producto debe incluir esa comisión, y no anuncies CoDi hasta que el cobro de prueba quede **Pagado** sin intervención.

## Pagos "a revisar"

El dinero **ya está** en la cuenta del comercio. CoDi es definitivo y pey no tiene API de reembolsos.

| Motivo en la nota | Qué pasó | Qué hacer |
|---|---|---|
| Monto distinto | Pagó de más o de menos. | Cobrar la diferencia o devolver el excedente; luego marcar el pedido a mano. |
| `ALREADY_PAID` | Pagó dos veces el mismo QR. | Devolver el segundo pago. |
| `LATE_PAYMENT` | Pagó un QR cancelado o reemplazado (cambió el total). | Confirmar el monto y ajustar el pedido. |
| `ORDER_CHANGED` | El pedido se canceló o cambió antes del pago. | Devolver o rehacer el pedido. |
| `PAID_WITHOUT_WEBHOOK` | pey reporta el pago pero no llegó webhook verificado. | Reenviar la entrega desde Webhook Logs de pey: si llega verificada, el pedido pasa a Pagado y se quita `codi-revisar`. |
| `MALFORMED` | Webhook firmado con datos inválidos. | Comparar con el portal de pey y reportar el `webhook-id` a pey. |

**Cómo devolver dinero:** pide al cliente su CLABE y transfiere por SPEI desde la banca del comercio. Anota el folio en el pedido.

## Reconciliación

`ReconcileFn` corre cada 5 minutos (EventBridge) y hace cuatro cosas:

1. Reintenta en Shopify los pagos aceptados que no se pudieron reflejar (`sync_pending`).
2. Vence cobros y etiqueta `codi-vencido`.
3. Marca "a revisar" lo que pey reporta pagado sin webhook (nunca lo marca pagado).
4. Cancela pedidos sin pago tras `CANCEL_AFTER_MINUTES`, con reabastecimiento. **Apagado por defecto**; actívalo con `-c cancelAfterMinutes=60` al desplegar.

Para correrla a mano: `aws lambda invoke --function-name <ReconcileFunctionName> /dev/stdout`.

## Mensajes en CloudWatch

Cada línea es un JSON. Los más útiles:

| Mensaje | Significado |
|---|---|
| `charge_created` | Se creó un QR (o push) en pey. |
| `payment_accepted` | Webhook verificado con monto exacto. |
| `shopify_marked_paid` | El pedido quedó Pagado en Shopify. |
| `payment_review` / `shopify_tagged_review` | Pago "a revisar" y su tag. |
| `payment_duplicate` / `webhook_duplicate` | Reintento de pey; sin cambios. |
| `webhook_rejected` | Firma inválida o fuera de ventana. Revisa el secreto. |
| `webhook_malformed_body` | Firma válida pero cuerpo inválido. |
| `session_token_rejected` | La extensión mandó un token inválido o de otra app. |
| `shopify_sync_failed` / `reconcile_sync_failed` | Shopify falló; el reconciliador reintenta. |
| `charge_paid_without_webhook` | pey reporta pago sin webhook; queda a revisar. |
| `pey_error` / `shopify_error` / `unhandled_error` | Errores de dependencias o no previstos. |

## Rotación de secretos

Los secretos viven en un solo secreto de Secrets Manager (`SecretArn`). Las Lambdas lo releen cada 5 minutos, así que no hace falta redesplegar.

1. Actualiza el valor en `.env` (`PEY_API_KEY`, `PEY_WEBHOOK_SECRET` o `SHOPIFY_CLIENT_SECRET`; si rotas el client secret en el Dev Dashboard, también cambia la firma del session token).
2. Corre `.venv/bin/python scripts/push_secrets.py` (no imprime valores).
3. Si rotaste el secreto del webhook, hazlo de inmediato después de regenerarlo en el portal: entre ambos pasos pey recibirá 401 y reintentará.

## Solución de problemas

| Síntoma | Causa probable | Arreglo |
|---|---|---|
| El bloque no aparece en la página de agradecimiento | No se agregó en el editor de checkout o falta la `ApiUrl` en sus ajustes. | Configuración > Checkout > Personalizar > Página de agradecimiento. |
| El bloque dice que no hay pago pendiente | El método de pago del pedido no contiene `PAYMENT_METHOD_NAME` (por defecto `CoDi`). | Revisa el nombre del método manual. |
| Error de red en el bloque | Falta aprobar **network access** de la extensión en el Dev Dashboard. | Aprobarlo y volver a desplegar la extensión. |
| `/pay` no encuentra el pedido | Falta el acceso a datos protegidos de clientes (email). | Solicitarlo en la app del Dev Dashboard. |
| Pagos sin webhook | URL del webhook incorrecta en pey o secreto distinto. | Comparar con `WebhookUrl` y volver a subir el secreto. |

## Costos

Lambda, API Gateway y DynamoDB bajo demanda caben en la capa gratuita de AWS para una tienda pequeña. EventBridge invoca la reconciliación 288 veces al día. Secrets Manager cobra por secreto al mes. Revisa la facturación después del primer mes.

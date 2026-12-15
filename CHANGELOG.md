# Changelog

Todos los cambios relevantes de este proyecto. El formato sigue [Keep a Changelog](https://keepachangelog.com/es-ES/1.1.0/) y el proyecto usa [versionado semántico](https://semver.org/lang/es/).

## [Sin publicar]

### Corregido

- La extensión compila con Preact (`@preact/signals`, `tsconfig.json` con `jsxImportSource`).
- El handle de la app ya no contiene "Shopify" (Shopify lo rechaza).

### Agregado

- Video de demostración y `scripts/simulate_payment_for_video.py` (solo para el video, marcado en pantalla).

## [0.1.0] - 2026-12-14

Primera versión pública, entregada al Shopify Bounty del Hackatón México 2026.

### Agregado

- Checkout UI extension para la página de agradecimiento: QR, monto, cuenta regresiva y estado en vivo.
- Página "Pagar mi pedido" (`/pay`) para pago diferido desde el correo de confirmación.
- Backend en AWS (CDK Python): `ApiFn`, `WebhookFn` y `ReconcileFn`, API Gateway con límites por ruta, DynamoDB y EventBridge.
- Verificación Standard Webhooks con deduplicación por `webhook-id` y `transactionId`.
- Aceptación de pagos en una sola transacción condicional; monto exacto o "a revisar".
- Sincronización con Shopify: nota con `transactionId`, clave de rastreo y banco, `orderMarkAsPaid` y tags `codi-pagado`, `codi-revisar`, `codi-vencido`.
- Reconciliación cada 5 minutos: reintentos a Shopify, vencimientos, pagos sin webhook a revisión y cancelación opcional.
- Cobro por notificación push opcional (`-c pushEnabled=true`).
- 99 pruebas automatizadas.
- Documentación: arquitectura, despliegue, operación, referencia técnica y seguridad.

### Conocido

- La extensión aún no se despliega en una tienda y no se ha hecho el primer pago real de punta a punta.

[Sin publicar]: https://github.com/cheree-agent-worker/conciliado-shopify/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/cheree-agent-worker/conciliado-shopify/releases/tag/v0.1.0

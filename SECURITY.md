# Seguridad

## Reportar una vulnerabilidad

**No abras un issue público.** Usa el reporte privado de GitHub: pestaña **Security > Report a vulnerability** de este repositorio. Incluye la versión o el commit, los pasos para reproducirlo y el impacto.

Intentamos responder pronto. Si confirmamos el problema, acordamos contigo una fecha de publicación y te damos crédito si lo deseas.

## Versiones con soporte

| Versión | Soporte |
|---|---|
| 0.1.x | ✅ |

## Modelo de amenazas

| Amenaza | Defensa |
|---|---|
| Marcar un pedido como pagado sin pagar | Solo `WebhookFn`, con firma Standard Webhooks válida, acepta pagos. Ni la extensión, ni `/pay`, ni la consulta a pey pueden marcar pagado. |
| Webhook falsificado o repetido | HMAC-SHA256 sobre el cuerpo crudo, ventana de 300 s, deduplicación por `webhook-id` y por `transactionId` con escrituras condicionales. |
| Pagar de menos o cobrar un monto manipulado | El monto sale de `totalOutstandingSet` leído en el servidor. La comparación es exacta; lo demás queda `REVIEW`. |
| Dos pagos aceptados para un pedido | Fila de control `paid#<pedido>` dentro de la misma transacción que acepta el pago. |
| Crear cobros para pedidos ajenos | La extensión exige session token de Shopify válido (HS256, `aud`, `dest`) y pedidos de menos de 60 minutos. `/pay` exige número de pedido y correo. |
| Enumerar el estado de pedidos | `/status` usa un token `orderId.HMAC`. |
| Fuga de credenciales | Secretos en AWS Secrets Manager; las Lambdas reciben solo el ARN. Logs sin secretos. Nada sensible en el repositorio. |
| Ráfagas que tiren el webhook | Límites por ruta en API Gateway; el webhook tiene el límite más alto. |

## Riesgos conocidos

Documentados en [docs/REFERENCIA-TECNICA.md](docs/REFERENCIA-TECNICA.md#limitaciones-conocidas):

- El session token prueba la tienda, no el pedido. Alguien con un token válido de la tienda que adivine el id de un pedido reciente podría ver su QR, nombre y monto. El dinero siempre va a la cuenta del comercio.
- Un QR vigente puede pagarse más de una vez antes de vencer; el segundo pago queda `REVIEW` y se devuelve a mano.

## Fuera de alcance

- La seguridad de la tienda Shopify, de la cuenta de AWS o del portal de pey.
- Reembolsos: CoDi es definitivo.
- Ataques que requieren el secreto del webhook o el client secret de Shopify (si se filtran, rótalos según [docs/OPERACION.md](docs/OPERACION.md#rotación-de-secretos)).

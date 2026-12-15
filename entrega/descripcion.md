# Conciliado para Shopify

## El problema

Muchas tiendas Shopify en México aceptan transferencias como "método de pago manual". El comprador transfiere y manda la captura por WhatsApp. Luego alguien de la tienda revisa la banca, busca el pedido y lo marca como pagado a mano. Es lento, se presta a errores y a comprobantes falsos, y el envío se retrasa.

## Qué hace

Conciliado es una app autoalojada, de un solo comercio, que cobra pedidos de Shopify con **CoDi** y los concilia sola:

1. Al pagar, el comprador elige "CoDi (paga desde tu app bancaria)".
2. La página de agradecimiento muestra un **QR CoDi** con el monto exacto del pedido, una cuenta regresiva y los pasos. Si el comprador sale sin pagar, la liga "Pagar mi pedido" del correo genera un QR nuevo.
3. El comprador escanea el QR y paga desde la app de su banco.
4. Segundos después, el pedido pasa solo a **Pagado** en Shopify, con el tag `codi-pagado` y una nota con el `transactionId`, la clave de rastreo y el banco emisor. La pantalla del comprador cambia a "Pago recibido".
5. Lo que no cuadra nunca se marca pagado: un monto distinto, un segundo pago, un pago a un cobro reemplazado o datos inválidos. Queda **"a revisar"**, con el tag `codi-revisar` y una nota con el motivo. Los cobros vencidos quedan con el tag `codi-vencido`.

Corre en AWS (CDK en Python, Lambda Python 3.12, API Gateway, DynamoDB, Secrets Manager y EventBridge), más una Checkout UI extension de Shopify.

## Cómo usa el API de pey

Solo el servidor habla con pey. La API key, el secreto del webhook y el `bankAccountId` viven en AWS Secrets Manager y nunca llegan al navegador.

- **`POST /codi/qr`** crea el cobro. El `amount` está en pesos y sale del saldo pendiente del pedido en Shopify, nunca del cliente. También manda `concept` ("Pedido #1042"), `expiration` (600 s), `numRef` (el número de pedido), `bankAccountId` (la CLABE propia del comercio) y `metadata` (`chargeId`, `orderId`). Guarda el `id` y muestra el `qrString`.
- **`POST /codi/pn`** es opcional y viene apagado (`pushEnabled`). Envía la solicitud de cobro directo a la app bancaria del comprador usando su celular.
- **Webhooks `codi.qr.payment_received` y `codi.pn.payment_received`** llegan a `POST /webhooks/pey`, y son **lo único** que marca un pedido como pagado:
  - Se verifica la firma Standard Webhooks (`webhook-id`, `webhook-timestamp`, `webhook-signature`; HMAC-SHA256, 300 s de tolerancia).
  - Se deduplica por `webhook-id` y por `transactionId`.
  - El monto se compara al centavo.
  - Aceptar el pago es una sola transacción condicional de DynamoDB.
- **`GET /transaction/codi/qr/{id}`** lo usa el reconciliador programado. Si pey reporta un pago sin webhook verificado, el pedido va "a revisar", nunca a pagado.

El dinero llega siempre a la cuenta del titular de las credenciales. La app no cobra a nombre de terceros.

Para el comercio, el pedido queda conciliado sin revisar capturas. Para el comprador, pagar es escanear un QR.

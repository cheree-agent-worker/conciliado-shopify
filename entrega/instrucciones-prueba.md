# Instrucciones de prueba

Conciliado cobra pedidos de Shopify con CoDi a través del API de pey y los marca como pagados solo cuando llega el webhook firmado de pey. Todo corre en el **ambiente productivo de pey**, así que **cada pago es dinero real**. pey no tiene API de reembolsos, por eso la tienda de prueba vende un producto de **MXN 0.01**.

## Accesos

| Qué | Valor |
|---|---|
| Tienda de demostración | `https://conciliado-demo.myshopify.com` |
| Contraseña de la tienda (las tiendas de desarrollo están protegidas) | `<CONTRASENA_TIENDA>` |
| Página "Pagar mi pedido" | `<API_URL>pay` |
| Admin de Shopify, cuenta de staff de solo lectura para el jurado | usuario `<CORREO_STAFF>` / contraseña `<CONTRASENA_STAFF>` |
| Repositorio | `<URL_REPOSITORIO>` |
| Video | `<URL_VIDEO>` |

No hace falta ninguna credencial de pey para probar. La API key, el secreto del webhook y el `bankAccountId` viven solo en AWS Secrets Manager.

Necesitas un celular con una app bancaria que tenga CoDi.

## Prueba 1: cobro CoDi de punta a punta (5 minutos)

1. Abre `https://conciliado-demo.myshopify.com` y escribe la contraseña de la tienda.
2. Agrega al carrito el producto **"Producto de prueba MXN 0.01"** y ve a pagar.
3. Usa cualquier correo tuyo y una dirección cualquiera. En métodos de pago elige **"CoDi (paga desde tu app bancaria)"** y confirma el pedido.
4. En la página de agradecimiento aparece el bloque **"Paga tu pedido con CoDi"**, con:
   - el monto (`$0.01`) y el número de pedido,
   - un código QR,
   - una cuenta regresiva de 10 minutos,
   - los pasos para pagar.
5. Abre la app de tu banco, entra a CoDi o "Pagar con QR", escanea el código y confirma el pago de $0.01.
6. Sin recargar la página, en unos segundos el bloque cambia a **"Pago recibido"**. La página consulta el estado cada 3 segundos, pero ese estado solo cambia cuando el servidor recibe y verifica el webhook de pey.
7. En el admin de Shopify (cuenta de staff), abre **Pedidos**. Lo que debes ver:
   - estado de pago **Pagado**,
   - tag `codi-pagado`,
   - una nota `[Conciliado] Pago CoDi recibido vía pey`, con el `transactionId` de CoDi, el monto, el `trackingKey` (clave de rastreo) y el código del banco emisor.

## Prueba 2: pago diferido desde el correo (3 minutos)

1. Repite los pasos 1 a 3 de la Prueba 1, pero **no** pagues. Cierra la página de agradecimiento.
2. Abre la liga "Pagar mi pedido" del correo de confirmación, o ve a `<API_URL>pay`.
3. Escribe el número de pedido (sin `#`) y el mismo correo que usaste. Aparece el mismo QR vigente (no se crea otro si el monto no cambió).
4. Paga $0.01 y verás "Pago recibido".

Si el número de pedido o el correo no coinciden, la página responde "No encontramos un pedido pendiente con esos datos", sin decir cuál de los dos falló.

## Prueba 3: vencimiento (opcional, 12 minutos, sin pagar)

1. Haz un pedido con CoDi y no pagues.
2. Al llegar la cuenta regresiva a 0:00, el bloque muestra **"El cobro venció"** y el botón **"Generar un cobro nuevo"**.
3. Entre 2 y 7 minutos después, el reconciliador programado agrega el tag `codi-vencido` al pedido en el admin. Si luego pagas el cobro nuevo, el pedido pasa a Pagado y se quita `codi-vencido`.

## Prueba 4: seguridad del webhook, sin pagar (2 minutos)

Desde una terminal:

```bash
# Sin firma: debe responder 401 y no escribir nada
curl -i -X POST '<API_URL>webhooks/pey' -H 'Content-Type: application/json' \
  -d '{"type":"codi.qr.payment_received","amount":0.01,"transactionId":"FAKE"}'

# Firma inventada: 401
curl -i -X POST '<API_URL>webhooks/pey' -H 'Content-Type: application/json' \
  -H 'webhook-id: msg_x' -H "webhook-timestamp: $(date +%s)" -H 'webhook-signature: v1,AAAA' \
  -d '{"type":"codi.qr.payment_received","amount":0.01,"transactionId":"FAKE"}'

# Token de estado inventado: 404
curl -i '<API_URL>status/no-existe'
```

Nadie puede marcar un pedido como pagado sin el secreto del webhook de pey. El navegador del comprador tampoco.

## Prueba 5: suite automatizada (sin cuentas)

Requiere Python 3.12 y Node 18 o mayor.

```bash
git clone <URL_REPOSITORIO> && cd bounties/conciliado-shopify   # carpeta del proyecto dentro del repo del equipo
python3.12 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
.venv/bin/pytest              # 98 pruebas, DynamoDB simulado con moto
npx aws-cdk@2 synth -c shop=demo   # genera la plantilla de CloudFormation sin credenciales
```

Las pruebas cubren lo siguiente:
- **Firma:** firma Standard Webhooks (incluido el vector oficial) y tolerancia de 300 s.
- **Duplicados:** deduplicación por `webhook-id` y por `transactionId`.
- **Montos:** de menos, de más, con fracción de centavo y no numéricos.
- **Pagos que van a revisar:**
  - segundo pago al mismo QR,
  - pago a un cobro reemplazado,
  - pedido cancelado antes del pago,
  - webhook firmado pero mal formado (responde 200 y queda "a revisar"),
  - pago que pey lista sin webhook (nunca se marca pagado).
- **Caída de Shopify:** el pago queda guardado y se reintenta.

## Registros esperados (CloudWatch)

En un pago correcto, la función `WebhookFn` debe registrar `payment_accepted` (`"signature":"ok","amount":"ok"`) y `shopify_marked_paid`. Si el monto no coincide, registra `payment_review` (`AMOUNT_MISMATCH`) y el pedido queda con el tag `codi-revisar`. El video muestra estos registros.

## Notas para el jurado

- **Un solo comercio.** El dinero va a la CLABE del titular de las credenciales de pey (`bankAccountId` propio). La app no cobra a nombre de terceros.
- **Sin ruta simulada.** No existe un botón ni un modo "de prueba" que marque pagos. Los dobles de prueba están solo en `tests/`.
- **Alcance.** Solo se construyó el bloque de la página de agradecimiento. El bloque de "Estado del pedido" no está construido.
- **Push opcional.** El cobro push (`POST /codi/pn`) está implementado pero apagado en la demo (`pushEnabled=false`). Si está encendido, el bloque muestra un campo de celular para recibir el cobro en la app bancaria.
- Si tu pago de $0.01 no se refleja en 1 minuto, escríbenos a `<CORREO_CONTACTO>` con el número de pedido. Lo revisamos en los Webhook Logs de pey.

# Guion del video (máximo 3:00)

**Objetivo:** mostrar un cobro CoDi **real** de **$0.01** a través del API de pey, desde que se genera hasta que la app reacciona: el pedido pasa solo a "Pagado" en Shopify, y eso ocurre únicamente por el webhook firmado de pey.

## Antes de grabar

- Producción lista: los secretos están cargados y el primer cobro real de $0.01 ya se probó (ver `docs/OPERACION.md`, «Puesta en producción»).
- **Pantalla A:** navegador con la tienda (checkout y página de agradecimiento).
- **Pantalla B:** pestañas abiertas con el admin de Shopify (Pedidos), portal.pey.mx > Desarrollador > **Webhook Logs** y CloudWatch Logs de `WebhookFn` (Live Tail).
- **Celular:** grabación de pantalla activa y la app bancaria abierta en CoDi.
- Producto "Producto de prueba MXN 0.01" publicado y saldo de al menos $0.02 en la cuenta del celular.
- Grabar en 1080p y hacer zoom (o subir el tamaño de letra) sobre la nota del pedido y los logs.
- **Ninguna API key ni secreto visible en pantalla.** Oculta la sección de llaves del portal de pey y los valores de Secrets Manager.

## Escenas

| Tiempo | Imagen | Narración |
|---|---|---|
| 0:00–0:13 | Un chat de WhatsApp con una captura de transferencia y un pedido de Shopify en "Pago pendiente" | "Muchas tiendas Shopify en México cobran por transferencia: el comprador manda una captura y alguien la busca en la banca para marcar el pedido. Conciliado lo hace solo, con CoDi y el API de pey." |
| 0:13–0:28 | Diagrama de la arquitectura (`docs/ARQUITECTURA.md`) (Shopify → AWS → pey → webhook) | "Corre en AWS con CDK, Lambda en Python, API Gateway y DynamoDB. Solo el servidor habla con pey, y lo único que marca un pedido como pagado es el webhook firmado de pey." |
| 0:30–0:50 | Pantalla A: carrito con el producto de $0.01; en el checkout se elige "CoDi (paga desde tu app bancaria)" y se confirma | "Compro un producto de un centavo y elijo pagar con CoDi." |
| 0:50–1:05 | Página de agradecimiento: bloque con QR, "$0.01", número de pedido y cuenta regresiva de 10:00 | "En ese momento el backend llama a `POST /codi/qr` de pey. El monto sale del pedido en Shopify, no del navegador, y el cobro va a la CLABE del comercio." |
| 1:05–1:15 | Pantalla B: el pedido en el admin, todavía en **Pago pendiente**, sin tags | "En el admin, el pedido sigue pendiente." |
| 1:15–1:40 | Celular: la app bancaria escanea el QR, muestra $0.01 y el concepto "Pedido #…", y se confirma el pago | "Escaneo con la app de mi banco y pago un centavo, dinero real, en el ambiente productivo." |
| 1:40–1:55 | Pantalla A: sin tocar nada, el bloque cambia a **"Pago recibido"** (dejar visible el cambio) | "Unos segundos después, la página cambia sola a 'Pago recibido'." |
| 1:55–2:10 | Pantalla B: Webhook Logs de pey con el evento `codi.qr.payment_received`, respuesta 200 y el `amount` del payload | "pey envió el webhook `codi.qr.payment_received`. Nuestro servidor verificó la firma Standard Webhooks con 300 segundos de tolerancia y comparó el monto al centavo." |
| 2:10–2:25 | CloudWatch: líneas `payment_accepted {"signature":"ok","amount":"ok"}` y `shopify_marked_paid {"orderMarkAsPaid":"ok"}` | "Aceptar el pago es una sola transacción condicional en DynamoDB, deduplicada por `webhook-id` y por `transactionId`." |
| 2:25–2:40 | Admin: recargar el pedido, que ahora está **Pagado**, con el tag `codi-pagado` y la nota con `transactionId`, `trackingKey` y banco (zoom) | "El pedido quedó pagado, con la clave de rastreo y el banco en la nota. Nadie tuvo que conciliar a mano." |
| 2:40–2:48 | Portal de pey: reenvío del mismo webhook desde Webhook Logs (el nombre exacto del botón está sin verificar); CloudWatch muestra `webhook_duplicate` o `payment_duplicate`; el pedido no cambia | "Si pey reenvía el webhook, no pasa nada: está deduplicado. Si el monto no cuadra o pagan dos veces, el pedido queda 'a revisar' y nunca se marca pagado." |
| 2:48–2:55 | Pantalla final: nombre del proyecto, "Usa CoDi a través del API de pey", lista de endpoints (`POST /codi/qr`, webhook firmado, `GET /transaction/codi/qr/{id}`) y URL del repositorio | "Conciliado para Shopify: cobros CoDi conciliados solos, para un solo comercio, en su propia cuenta." |

## Notas de producción

- Si el webhook tarda, corta el tiempo de espera en la edición, pero deja visible el reloj o la marca de tiempo del log para que se vea que es en vivo.
- Si el bloque no cambia porque el monto del webhook trae comisión (ver `docs/OPERACION.md`, «Puesta en producción»), **no grabes** hasta corregirlo. El pedido quedaría en `codi-revisar`, y eso se puede mostrar como caso de seguridad, pero no como el flujo principal.
- No muestres un pago "simulado" ni un botón de prueba: no existen en el producto.
- Duración planeada: 2:55, para dejar 5 s de margen. Revisa que el corte final dure 3:00 o menos.

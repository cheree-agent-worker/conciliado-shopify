# Conciliado para Shopify

**Cobros CoDi para tiendas Shopify en México. El pedido pasa solo a "Pagado" cuando llega el webhook firmado.**

[![Licencia: MIT](https://img.shields.io/badge/licencia-MIT-green.svg)](LICENSE)
![Shopify Checkout UI](https://img.shields.io/badge/Shopify-Checkout%20UI%20extension-7ab55c)
![AWS CDK · Python 3.12](https://img.shields.io/badge/AWS%20CDK-Python%203.12-ff9900)
![Pruebas: 99](https://img.shields.io/badge/pruebas-99-brightgreen)

Conciliado es una app autoalojada de un solo comercio. El comprador termina su pedido en Shopify y, en la página de agradecimiento, ve un QR CoDi con el monto exacto. Paga desde la app de su banco y, segundos después, el pedido pasa de "Pago pendiente" a **Pagado**, con el `transactionId`, la clave de rastreo y el banco emisor en la nota. Los pagos vencidos o que no cuadran quedan etiquetados para revisión. El producto usa CoDi a través del API de pey.

> **English summary.** A self-hosted, single-merchant Shopify app for Mexico's CoDi instant payments, integrated with the pey API. A Checkout UI extension shows the QR on the thank-you page. A serverless backend on the merchant's AWS account (CDK, Lambda, API Gateway, DynamoDB, EventBridge) verifies pey's signed webhooks and marks the order paid through the Admin GraphQL API. Mismatched or late payments are tagged for review, never marked paid. Documentation is in Spanish.

---

## El problema

Las tiendas Shopify en México que aceptan transferencias viven con un método de pago manual: el pedido queda "Pago pendiente", el cliente manda captura por WhatsApp y alguien concilia contra la banca. Se pierden ventas por fricción, se cuelan capturas falsas y el inventario se aparta para pedidos que nunca se pagan.

## La solución

| Para el comercio | Para el comprador |
|---|---|
| El pedido se marca **Pagado** solo, con referencia bancaria en la nota. | Paga desde la app de su banco, sin tarjeta. |
| Tags automáticos: `codi-pagado`, `codi-revisar`, `codi-vencido`. | Ve el QR y el estado en la misma página de agradecimiento. |
| Reconciliador cada 5 minutos que reintenta Shopify y vence cobros. | Si cerró la página, paga después desde la liga "Pagar mi pedido" del correo. |
| Cancelación opcional de pedidos sin pago, con reabastecimiento. | El QR siempre trae el monto pendiente real del pedido. |

## Características

- **Checkout UI extension** (`purchase.thank-you.block.render`) con QR, monto, cuenta regresiva y estado en vivo.
- **Página "Pagar mi pedido"** (`/pay`) para pago diferido, enlazable desde el correo de confirmación.
- **Backend propio en AWS**: CDK (Python), Lambdas Python 3.12 (`ApiFn`, `WebhookFn`, `ReconcileFn`), API Gateway con límites por ruta, DynamoDB bajo demanda y EventBridge.
- **Verificación Standard Webhooks** sobre el cuerpo crudo, ventana de 300 s, deduplicación por `webhook-id` y por `transactionId`.
- **Aceptar un pago es una sola transacción de DynamoDB** con tres condiciones: transacción nueva, cobro vigente y pedido sin otro pago aceptado.
- **Monto leído en el servidor** (`totalOutstandingSet`), nunca del cliente.
- **Session token de Shopify** verificado (HS256, `aud`, `dest`) y token de estado `orderId.HMAC` que impide enumerar pedidos.
- Token de Admin API por **client credentials grant**, renovado solo.

## Arquitectura en una imagen

```mermaid
flowchart LR
  B[Comprador] -->|página de agradecimiento| EXT[Checkout UI<br/>extension]
  B -->|liga del correo| PAY["Página /pay"]
  EXT & PAY -->|POST /charges| API[API Gateway]
  API --> FN[ApiFn · WebhookFn]
  EB[EventBridge 5 min] --> RF[ReconcileFn]
  FN & RF <--> DB[(DynamoDB<br/>charges · payments · webhook_events)]
  FN -->|POST /codi/qr| PEY[pey API]
  FN & RF -->|Admin GraphQL| SH[Shopify]
  BANK[Banco del comprador] -.->|CoDi| PEY
  PEY -->|webhook firmado| API
```

Detalle completo en [docs/ARQUITECTURA.md](docs/ARQUITECTURA.md).

## Inicio rápido

```bash
python3.12 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
.venv/bin/pytest                         # 99 pruebas, sin red ni AWS
npx aws-cdk@2 synth                      # no necesita credenciales
npx aws-cdk@2 deploy -c shop=<tu-tienda> # crea el stack en tu cuenta de AWS
```

La guía paso a paso (pey, app de Shopify, secretos, extensión y correo) está en [docs/DESPLIEGUE.md](docs/DESPLIEGUE.md).

## Documentación

| Documento | Para quién | Contenido |
|---|---|---|
| [docs/ARQUITECTURA.md](docs/ARQUITECTURA.md) | Ingeniería | Componentes, flujo de pago, modelo de datos, estados y decisiones de diseño. |
| [docs/DESPLIEGUE.md](docs/DESPLIEGUE.md) | Quien instala | De cero a producción: pey, Shopify, AWS, extensión y correo. |
| [docs/OPERACION.md](docs/OPERACION.md) | Quien opera la tienda | Tags, pagos "a revisar", reconciliación, rotación de secretos y solución de problemas. |
| [docs/REFERENCIA-TECNICA.md](docs/REFERENCIA-TECNICA.md) | Ingeniería | Rutas, tabla de casos del webhook, qué está verificado contra la documentación de pey y Shopify, limitaciones. |
| [SECURITY.md](SECURITY.md) | Todos | Modelo de amenazas y cómo reportar una vulnerabilidad. |
| [CONTRIBUTING.md](CONTRIBUTING.md) | Colaboradores | Entorno de desarrollo, pruebas y convenciones. |
| [CHANGELOG.md](CHANGELOG.md) | Todos | Historial de versiones. |
| [entrega/](entrega/) | Jurado del hackatón | Plantillas de la entrega (descripción, instrucciones de prueba, guion y declaración). Los `[POR LLENAR…]` se llenan con `node entrega/llenar.mjs`. |

## Estado del proyecto

| Área | Estado |
|---|---|
| Lógica de cobro, webhook, reconciliación y Shopify | ✅ 99 pruebas automatizadas |
| Backend desplegado en AWS con webhook de pey configurado | ✅ 14 dic 2026 |
| Extensión de la página de agradecimiento desplegada en la tienda de demostración | ✅ 15 dic 2026 |
| Flujo completo en la tienda (QR real de pey → webhook firmado → pedido Pagado) | ✅ Con pago simulado en el video |
| Primer pago real de punta a punta | ⏳ Pendiente |
| Bloque en "Estado del pedido" (cuentas de cliente) | 🗺️ Hoja de ruta |

## Alcance

- **Un comercio por despliegue**, sin listado en la App Store de Shopify.
- **Sin reembolsos automáticos.** pey no expone reembolsos; un pago "a revisar" se devuelve por SPEI desde la banca del comercio.
- **No emite CFDI.**

## Licencia

[MIT](LICENSE).

Hecho para el **Shopify Bounty** del Hackatón México 2026.

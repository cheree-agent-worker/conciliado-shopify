# Declaración de trabajo previo y componentes de terceros

Proyecto: **Conciliado para Shopify** (Shopify Bounty, Hackatón México 2026)

## Trabajo previo (antes del 14 de noviembre de 2026)

**Ninguno.** No existía código, diseño ni documento de este proyecto antes del 14 de noviembre de 2026. El repositorio del equipo empieza con un commit del 14 de noviembre de 2026. Todo lo que está en `bounties/conciliado-shopify/` se escribió durante el hackatón, en diciembre de 2026.

## Construido durante el hackatón

| Parte | Archivos |
|---|---|
| Infraestructura AWS CDK (Python) | `infra/app.py`, `infra/stack.py` |
| Lambdas (Python 3.12) | `src/conciliado/*.py`: lógica de negocio, cliente de pey, verificación de webhooks, cliente de Shopify, DynamoDB y entradas HTTP |
| Página "Pagar mi pedido" | `src/conciliado/pay_page.html` |
| Checkout UI extension de Shopify | `extensions/pago-pedido/` |
| Script de secretos | `scripts/push_secrets.py` |
| Pruebas automatizadas (98) | `tests/` |
| Documentación y entrega | `README.md`, `docs/`, `entrega/` |

### Reutilizado del mismo equipo (también escrito durante el hackatón)

La verificación de Standard Webhooks y las reglas de validación del QR (monto, `numRef`, vencimiento y `metadata`) se **portaron a Python** desde el paquete TypeScript `@caja/pey` (`packages/pey`). Ese paquete es del mismo equipo y lo escribimos después del 14 de noviembre de 2026 para el proyecto "Caja que habla". Aquí no se importa código de ese paquete; solo se tradujo la lógica.

## Bibliotecas de terceros

| Componente | Versión | Uso |
|---|---|---|
| `aws-cdk-lib` | 2.x (≥2.170) | Definir la infraestructura |
| `constructs` | 10.x | Base de CDK |
| AWS CDK CLI (`npx aws-cdk@2`) | 2.x | `synth` y `deploy` |
| `boto3` | la que trae el runtime de Lambda (≥1.35 en desarrollo) | DynamoDB y Secrets Manager |
| `moto` | 5.x | Simular DynamoDB y Secrets Manager **solo en las pruebas** |
| `pytest` | ≥8 | Pruebas |
| `@shopify/ui-extensions` | 2026.10.x | Componentes `s-` de la extensión |
| `preact` | ^10.26 | Render de la extensión |
| Shopify CLI (`@shopify/cli`) | la más reciente | Desplegar la app y la extensión |
| `qrcode-generator` | 1.4.4, desde cdnjs con SRI | Dibujar el QR en la página `/pay`. Solo codifica el `qrString` público de pey |

Las Lambdas usan solo la biblioteca estándar de Python más `boto3`. No hay otras dependencias en tiempo de ejecución.

## Especificaciones y material público

- **Standard Webhooks** (standardwebhooks.com): esquema de firma HMAC-SHA256. El vector de prueba de la especificación está en `tests/test_webhook_verify.py`.
- La verificación del session token de Shopify sigue la misma lógica pública que `verify_checkout_ui_ext_req` de `Shopify/shopify-app-python`. Se reescribió aquí; no se importó.
- El flujo *client credentials grant* sigue el ejemplo público `Shopify/example-auth--client-credentials-grant`.
- Documentación de pey: `docs.pey.mx` y `docs.pey.mx/openapi.json`.

## Servicios externos

| Servicio | Uso |
|---|---|
| **API de pey** (producción, `https://api.pey.mx`) | `POST /codi/qr`, `POST /codi/pn` (opcional), `GET /transaction/codi/qr/{id}` y los webhooks firmados `codi.qr.payment_received` y `codi.pn.payment_received`. Usamos credenciales propias del proyecto y la CLABE del titular |
| **CoDi / Banxico** (a través de pey) | Liquidación del pago |
| **Shopify** | Tienda de desarrollo, app del Dev Dashboard, Admin GraphQL API 2026-10 y Checkout UI extensions |
| **AWS** | Lambda, API Gateway, DynamoDB, Secrets Manager, una regla de EventBridge (cada 5 min), CloudWatch Logs y CloudFormation |
| **cdnjs** (Cloudflare) | Sirve `qrcode-generator` a la página `/pay` |

## Herramientas de IA

El código, las pruebas y la documentación se escribieron con asistencia de **Claude Code** (Anthropic), con modelos Claude. El equipo definió el producto, revisó los cambios y es responsable del resultado. El producto entregado no llama a ningún modelo de IA en tiempo de ejecución.

## Nota sobre propiedad intelectual

Las bases del Shopify Bounty indican que ganar implica ceder la propiedad intelectual del entregable al patrocinador. El código se publica bajo licencia MIT (`LICENSE`); la cesión al patrocinador, si aplica, es un acuerdo aparte.

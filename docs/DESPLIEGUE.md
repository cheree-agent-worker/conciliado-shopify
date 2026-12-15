# Despliegue

Cómo poner Conciliado en producción para **una** tienda Shopify: su cuenta de pey, su cuenta de AWS y su app en el Dev Dashboard de Shopify.

```mermaid
flowchart LR
  A[Paso 0 · Requisitos] --> B[Paso 1 · Pruebas locales] --> C[Paso 2 · API key de pey] --> D[Paso 3 · App de Shopify] --> E[Paso 4 · cdk deploy + webhook + secretos] --> F[Paso 5 · Extensión de agradecimiento] --> G[Paso 6 · Liga en el correo] --> H[Primer cobro real]
```

> **Atajo con script.** `scripts/deploy.sh --stage aws --shop <tienda> --yes` hace `cdk bootstrap` y `cdk deploy` (salidas en `cdk-outputs.json`); `--stage secrets --yes` sube `.env` a Secrets Manager; `--stage extension --yes` corre `shopify app deploy`. Ningún paso imprime secretos. Abajo están los mismos pasos a mano.


## 0. Requisitos

- Python 3.12 (o `uv`), Node 18 o mayor (para `npx aws-cdk` y Shopify CLI) y la CLI de AWS configurada.
- Una **cuenta de pey productiva propia del proyecto**: titular persona moral o persona física con actividad empresarial, validado por pey, con CLABE propia. Las credenciales no se comparten con otro proyecto.

## 1. Entorno local y pruebas

```bash
uv venv --python 3.12 .venv          # o: python3.12 -m venv .venv
uv pip install --python .venv/bin/python -r requirements-dev.txt
.venv/bin/pytest
npx aws-cdk@2 synth                  # no necesita credenciales de AWS
```

## 2. pey

1. En [portal.pey.mx](https://portal.pey.mx), sección **Desarrollador**, crea una API key productiva para este proyecto.
2. Al crear la API key en el portal, elige la cuenta CoDi del titular (tiene que estar `Active`). pey cobra a esa cuenta y `PEY_BANK_ACCOUNT_ID` puede quedar vacío. Solo llénalo con el `id` de una CLABE registrada con `POST /bank-account`; el id de la página del portal no sirve ahí (`BANK_ACCOUNT_NOT_FOUND`).
3. El webhook se configura después del deploy (paso 4), porque necesita la URL. Una API key admite un solo webhook.

## 3. Shopify

1. Crea una cuenta en [Shopify Partners](https://partners.shopify.com) y una **tienda de desarrollo** en la misma organización.
2. Crea la app en el **Dev Dashboard**. Desde el 1 de enero de 2026 ya no se pueden crear apps personalizadas heredadas desde el admin. Dale los scopes `read_orders,write_orders` e instálala en tu tienda. Copia el **Client ID** y el **Client secret**. El backend obtiene su token con *client credentials grant*, que solo funciona si la app y la tienda son de la misma organización. El token dura 24 h y se renueva solo.
3. En la app, solicita **acceso a datos protegidos de clientes** (campo email). Sin él, la búsqueda por correo en `/pay` no funciona, pero la extensión y el marcado de pagado sí: esas consultas no piden email ni teléfono.
4. En el admin de la tienda, ve a **Configuración > Pagos > Métodos de pago manuales** y crea uno llamado **"CoDi (paga desde tu app bancaria)"**. El backend solo cobra pedidos cuyo método contenga `PAYMENT_METHOD_NAME` (por omisión `CoDi`).
5. Crea un producto de prueba de **MXN 0.01**.

## 4. Deploy en AWS

```bash
npx aws-cdk@2 bootstrap                        # una vez por cuenta y región
npx aws-cdk@2 deploy -c shop=<subdominio-de-tu-tienda>
#   opcional: -c pushEnabled=true -c cancelAfterMinutes=60 -c paymentMethodName="CoDi"
```

Salidas del stack: `ApiUrl`, `WebhookUrl`, `PayPageUrl`, `SecretArn` y `ReconcileFunctionName`.

1. En portal.pey.mx, sección **Desarrollador**, abre el engrane de tu API key y crea el webhook con la `WebhookUrl`. Copia el secreto `whsec_...` que te muestra.
2. Llena los secretos y súbelos a Secrets Manager:
   ```bash
   cp .env.example .env                       # llena los 5 valores, incluido PEY_WEBHOOK_SECRET (no se commitea)
   .venv/bin/python scripts/push_secrets.py   # no imprime los valores
   ```
3. Para reconciliar a mano: `aws lambda invoke --function-name <ReconcileFunctionName> /dev/stdout`.

Las Lambdas releen el secreto cada 5 minutos, así que una rotación de la API key o del secreto del webhook surte efecto en ese lapso sin redeploy.

**Throttling de API Gateway** (por método, para que una ráfaga en las rutas públicas no deje al webhook de pey con 429): `POST /webhooks/pey` 100 rps (ráfaga 200), `GET /status/{token}` 20 rps (40), `GET /pay` 5 rps (10) y `POST /charges` 3 rps (6), porque esa ruta llama a Shopify y a pey.

## 5. Extensión de la página de agradecimiento

```bash
npm install -g @shopify/cli    # Shopify CLI
npm install                    # dependencias de la extensión
shopify app config link        # escribe client_id en shopify.app.toml
shopify app deploy
```

En el Dev Dashboard, aprueba la capacidad **network access** de la extensión. Después, en el admin, ve a **Configuración > Checkout > Personalizar > Página de agradecimiento**, agrega el bloque "Pago del pedido" y pon la `ApiUrl` en su ajuste **URL del API**.

## 6. Liga de pago diferido en el correo

En **Configuración > Notificaciones > Confirmación de pedido**, agrega esta liga:

```liquid
<a href="<ApiUrl>pay?pedido={{ order_number }}">¿Pagaste con CoDi y no terminaste? Pagar mi pedido</a>
```

Si el pedido no es de CoDi o ya está pagado, la página responde que no hay pago pendiente. Conviene envolver la liga en una condición sobre el método de pago, pero las variables Liquid exactas de la plantilla están sin verificar.

## Primer cobro real

pey no tiene sandbox. Antes de anunciar CoDi en la tienda, haz la [prueba de punta a punta](REFERENCIA-TECNICA.md#prueba-de-punta-a-punta-lo-que-ve-el-jurado) con un producto de MXN 0.01 a tu propia cuenta. El pedido debe quedar **Pagado** con el tag `codi-pagado` sin intervención. Si queda `codi-revisar`, ver [OPERACION.md](OPERACION.md#puesta-en-producción).

## Para quitarlo todo

Borra el bloque de la página de agradecimiento, desinstala la app de la tienda, borra el webhook en el portal de pey y corre `npx aws-cdk@2 destroy`. Las tablas `charges` y `payments` tienen `RemovalPolicy.RETAIN` (guardan el historial de pagos) y sobreviven al `destroy`: bórralas a mano si ya no las necesitas.

# Cómo contribuir

Gracias por tu interés. Este proyecto mueve dinero real, así que las contribuciones se revisan con cuidado.

## Antes de empezar

- Para cambios grandes, abre primero un issue con el problema y la solución propuesta.
- Para vulnerabilidades, **no** abras un issue: sigue [SECURITY.md](SECURITY.md).

## Entorno de desarrollo

Requisitos: Python 3.12, Node 18+ y, para la extensión, Shopify CLI.

```bash
python3.12 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
.venv/bin/pytest              # moto para DynamoDB, HTTP simulado para Shopify y pey
npx aws-cdk@2 synth           # no requiere credenciales
npm install                   # dependencias de la extensión
```

## Verificaciones antes de abrir un PR

```bash
scripts/check.sh              # pytest, node --check, documentos de entrega y escaneo de secretos
```

Todo debe pasar. Un PR que agrega comportamiento debe agregar pruebas en `tests/`.

## Reglas que no se negocian

1. **Ningún camino de pago simulado en el producto.** Los falsos de pey y Shopify viven solo en `tests/`.
2. **Solo un webhook verificado marca un pedido como pagado.** Una consulta a pey puede, como máximo, marcar "a revisar".
3. **El monto siempre se lee en el servidor.**
4. **Cero secretos en el repositorio.** Usa `.env.example` con valores de relleno.
5. **Escrituras condicionales** en DynamoDB para cualquier cambio de estado.
6. Las Lambdas usan solo la biblioteca estándar y `boto3`.

## Convenciones

- **Commits:** [Conventional Commits](https://www.conventionalcommits.org/es/).
- **Python:** PEP 8 y tipos; la lógica de negocio va en `service.py` y recibe sus dependencias (`Deps`) para poder probarse sin red.
- **Documentación:** en español, en `docs/`. Si cambias el flujo o la tabla de casos del webhook, actualiza [docs/ARQUITECTURA.md](docs/ARQUITECTURA.md) y [docs/REFERENCIA-TECNICA.md](docs/REFERENCIA-TECNICA.md).
- **Changelog:** agrega tu cambio en "Sin publicar" de [CHANGELOG.md](CHANGELOG.md).

## Licencia

Al contribuir aceptas que tu código se publique bajo la [licencia MIT](LICENSE).

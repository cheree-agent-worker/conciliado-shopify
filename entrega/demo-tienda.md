# Preparar la tienda de demostración

Estos pasos no se pueden automatizar con los scopes actuales de la app (`read_orders,write_orders`): las cuentas de staff, la contraseña de la tienda y los métodos de pago manuales solo se crean desde el admin. Hecho el 7 dic: tienda `conciliado-demo.myshopify.com`, app instalada, método manual y producto.

1. **Contraseña de la tienda:** Tienda online > Preferencias > Protección con contraseña. Elige una y guárdala en 1Password (no en el repositorio). Al jurado se la das por el canal privado del portal.
2. **Cuenta de staff de solo lectura para el jurado:** Configuración > Usuarios > Agregar personal. Permisos: solo Pedidos (ver). No le des acceso a Aplicaciones ni Configuración.
3. **Datos protegidos de clientes (campo email):** Dev Dashboard > la app > Acceso a datos protegidos. Sin esto `/pay` no puede buscar por correo.
4. **Verifica:** el método de pago manual se llama exacto `CoDi (paga desde tu app bancaria)` y el producto "Producto de prueba MXN 0.01" cuesta $0.01 MXN, sin envío.
5. Anota correo y contraseña de staff en `entrega/valores.env` (ver `valores.example.env`) y corre `node entrega/llenar.mjs`.

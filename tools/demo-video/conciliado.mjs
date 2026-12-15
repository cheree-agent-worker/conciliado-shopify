// Browser part of the Conciliado demo video (see entrega/guion-video.md).
// Drives the dev store checkout with a CoDi manual payment, shows the QR on the thank-you page,
// then waits while a PERSON pays $0.01 from a real bank app, and records the block turning to
// "Pago recibido". The WhatsApp/diagram/portal/CloudWatch scenes are edited in separately.
// Env (see requireEnv): STORE_URL, STORE_PASSWORD, BUYER_EMAIL; optional PRODUCT_PATH, PAY_TIMEOUT_S.
import { startRecording, requireEnv } from "./record.mjs";

const env = requireEnv(["STORE_URL", "STORE_PASSWORD", "BUYER_EMAIL"]);
const store = env.STORE_URL.replace(/\/$/, "");
const productPath = process.env.PRODUCT_PATH || "/products/producto-de-prueba-mxn-0-01";
const payTimeoutMs = Number(process.env.PAY_TIMEOUT_S || 100) * 1000; // keeps screen time under 3:00

const rec = await startRecording("conciliado");
const { page } = rec;

// Text rendered by the thank-you block lives in an extension iframe: search every frame.
const anyFrameHas = async (text) => {
  for (const f of page.frames()) {
    if ((await f.getByText(text, { exact: false }).count().catch(() => 0)) > 0) return true;
  }
  return false;
};

try {
  await page.goto(store);
  await rec.caption("Tienda de demostración (Shopify, MXN)", 1500);
  // Dev stores are password protected.
  const pw = page.locator('input[type="password"]');
  if (await pw.count()) {
    await pw.first().fill(env.STORE_PASSWORD);
    await pw.first().press("Enter");
    await page.waitForLoadState("load");
  }

  await page.goto(store + productPath);
  await rec.caption("Compro un producto de $0.01 MXN", 2000);
  await page.getByRole("button", { name: /agregar al carrito|add to cart/i }).first().click();
  await page.goto(store + "/checkout");
  await rec.caption("Checkout: correo y dirección de prueba", 1500);

  await page.getByLabel(/correo|email/i).first().fill(env.BUYER_EMAIL);
  const fill = async (label, value) => {
    const el = page.getByLabel(label).first();
    if (await el.count()) await el.fill(value).catch(() => {});
  };
  await fill(/nombre|first name/i, "Prueba");
  await fill(/apellido|last name/i, "Jurado");
  await fill(/dirección|address/i, "Calle Prueba 1");
  await fill(/ciudad|city/i, "Ciudad de México");
  await fill(/código postal|postal|zip/i, "06600");

  await rec.caption("Elijo pagar con CoDi (paga desde tu app bancaria)", 2000);
  await page.getByText(/CoDi \(paga desde tu app bancaria\)/i).first().click().catch(() => {});
  await rec.caption("Confirmo el pedido", 1200);
  await page.getByRole("button", { name: /completar pedido|pay now|complete order/i }).first().click().catch(async () => {
    await rec.caption("Completa el pedido a mano si el botón cambió de nombre", 4000);
  });

  await page.waitForURL(/thank[-_]you|thank_you/i, { timeout: 60_000 });
  await rec.caption("Página de agradecimiento: QR CoDi, $0.01 y cuenta regresiva", 3000);
  await rec.caption("Escanea el QR con tu app bancaria y paga $0.01 (dinero real)", 1000);

  await rec.waitFor(() => anyFrameHas("Pago recibido"), { timeoutMs: payTimeoutMs, everyMs: 2000 });
  await rec.caption("Pago recibido: el pedido lo confirmó el webhook firmado de pey", 4000);
} finally {
  await rec.finish();
}

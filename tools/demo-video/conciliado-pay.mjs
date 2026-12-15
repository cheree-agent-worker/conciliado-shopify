// Conciliado demo video through the "Pagar mi pedido" page (/pay), which the backend serves.
// It does not need the thank-you checkout extension (not deployed: Shopify CLI login loop).
// Flow: storefront checkout with the manual "CoDi" method -> /pay?pedido=N -> real QR from pey ->
// payment -> "Pago recibido" -> the order as the Shopify Admin API reports it (Pagado, tags, note).
// VIDEO ONLY: CONCILIADO_SIMULATE_AFTER_S=N sends pey's webhook (signed, labeled on screen) instead
// of waiting for a real bank payment. Env: STORE_URL, STORE_PASSWORD, BUYER_EMAIL, PAY_PAGE_URL.
import { execFile } from "node:child_process";
import { fileURLToPath } from "node:url";
import { startRecording, requireEnv } from "./record.mjs";

const env = requireEnv(["STORE_URL", "STORE_PASSWORD", "BUYER_EMAIL", "PAY_PAGE_URL"]);
const store = env.STORE_URL.replace(/\/$/, "");
const productPath = process.env.PRODUCT_PATH || "/products/producto-de-prueba-mxn-0-01";
const payTimeoutMs = Number(process.env.PAY_TIMEOUT_S || 300) * 1000;
const simulateAfterS = process.env.CONCILIADO_SIMULATE_AFTER_S ? Number(process.env.CONCILIADO_SIMULATE_AFTER_S) : null;
const appDir = fileURLToPath(new URL("../../", import.meta.url));

function py(args) {
  return new Promise((resolve, reject) => {
    execFile(`${appDir}.venv/bin/python`, ["scripts/simulate_payment_for_video.py", ...args],
      { cwd: appDir, env: { ...process.env, AWS_PROFILE: process.env.AWS_PROFILE || "hackaton" } },
      (err, stdout, stderr) => (err ? reject(new Error(stderr || err.message)) : resolve(stdout.trim())));
  });
}

async function simulationBadge(page) {
  await page.evaluate(() => {
    if (document.getElementById("__demo_sim")) return;
    const el = document.createElement("div");
    el.id = "__demo_sim";
    el.textContent = "SIMULACIÓN DEL PAGO (solo para el video)";
    el.style.cssText = "position:fixed;top:44px;right:16px;z-index:2147483647;background:#b45309;color:#fff;" +
      "font:700 14px/1.2 system-ui,sans-serif;padding:6px 10px;border-radius:6px;pointer-events:none";
    document.body.appendChild(el);
  }).catch(() => {});
}

const rec = await startRecording("conciliado");
const { page } = rec;

try {
  await page.goto(store);
  await rec.caption("Tienda de demostración en Shopify (MXN)", 1500);
  const pw = page.locator('input[type="password"]');
  if (await pw.count()) {
    await pw.first().fill(env.STORE_PASSWORD);
    await pw.first().press("Enter");
    await page.waitForLoadState("load");
  }

  await page.goto(store + productPath);
  await rec.caption("El comprador agrega un producto de $0.01 MXN", 1800);
  // Cart permalink (/cart/<variant>:1) goes straight to checkout; the theme's sticky add-to-cart
  // button sits outside the viewport and can't be clicked reliably.
  const variantId = await page.evaluate(async (path) => (await (await fetch(path + ".js")).json()).variants[0].id, productPath);
  await rec.caption("Comprar ahora", 800);
  await page.goto(`${store}/cart/${variantId}:1`);
  await page.waitForLoadState("load");
  await rec.caption("Checkout: correo y dirección de prueba", 1500);

  const fill = async (label, value) => {
    const el = page.getByLabel(label).first();
    if (await el.count()) await el.fill(value).catch(() => {});
  };
  await fill(/correo|email/i, env.BUYER_EMAIL);
  await fill(/^nombre|first name/i, "Prueba");
  await fill(/apellidos?|last name/i, "Jurado");
  await fill(/^dirección|^address/i, "Calle Prueba 1");
  await fill(/ciudad|city/i, "Ciudad de México");
  await fill(/código postal|postal|zip/i, "06600");
  const state = page.getByLabel(/estado|state|province/i).first();
  if (await state.count()) await state.selectOption({ label: "Ciudad de México" }).catch(() => {});

  await rec.caption("Método de pago: CoDi (paga desde tu app bancaria)", 2000);
  await page.getByText(/CoDi \(paga desde tu app bancaria\)/i).first().click().catch(() => {});
  await page.getByRole("button", { name: /completar pedido|realizar pedido|pay now|complete order/i }).first().click();
  await page.waitForURL(/thank[-_]you|orders\//i, { timeout: 90_000 });
  await rec.caption("Pedido creado en Shopify como \"Pago pendiente\"", 2000);

  // The thank-you block renders inside an extension iframe: search every frame.
  const anyFrameHas = async (text) => {
    for (const f of page.frames()) {
      if ((await f.getByText(text, { exact: false }).count().catch(() => 0)) > 0) return true;
    }
    return false;
  };
  const paidVisible = () => anyFrameHas("Pago recibido");

  let onThankYou = false;
  for (let i = 0; i < 25 && !onThankYou; i++) {
    onThankYou = await anyFrameHas("El cobro vence");
    if (!onThankYou) await page.waitForTimeout(1000);
  }

  const latest = JSON.parse(await py(["--latest"]));
  const orderNumber = String(latest.name || "").replace("#", "");
  if (!orderNumber) throw new Error("No se encontró el pedido recién creado");

  if (onThankYou) {
    await rec.caption("En la página de agradecimiento, el bloque de Conciliado muestra el QR CoDi real del API de pey", 4000);
  } else {
    await page.goto(`${env.PAY_PAGE_URL}?pedido=${orderNumber}`);
    await rec.caption("Liga \"Pagar mi pedido\" del correo de confirmación (servida por nuestro backend en AWS)", 2500);
    const orderInput = page.locator("#order");
    if (!(await orderInput.inputValue())) await orderInput.fill(orderNumber);
    await page.locator("#email").fill(env.BUYER_EMAIL);
    await page.locator("#lookup-btn").click();
    await page.locator("#qr").waitFor({ state: "visible", timeout: 30_000 });
    await page.locator("#qr").scrollIntoViewIfNeeded();
    await rec.caption("QR CoDi real creado por el API de pey (producción), monto leído del pedido en el servidor", 3500);
  }

  if (simulateAfterS !== null) {
    await rec.caption("Escanea el QR con tu app bancaria y paga $0.01", simulateAfterS * 1000);
    await simulationBadge(page);
    await rec.caption("Para el video, simulamos el webhook firmado de pey (no hubo app bancaria con CoDi activo)", 2500);
    await py([]);
  } else {
    await rec.caption("Escanea el QR con tu app bancaria y paga $0.01 (dinero real)", 1000);
  }

  await rec.waitFor(paidVisible, { timeoutMs: payTimeoutMs, everyMs: 2000 });
  await rec.caption("Pago recibido: lo confirmó el webhook firmado (firma, deduplicación y monto exacto)", 3500);

  const order = JSON.parse(await py(["--order", orderNumber]));
  await page.setContent(`<!doctype html><meta charset="utf-8"><body style="font:16px system-ui;padding:40px;max-width:820px">
    <p style="color:#555;margin:0">Consulta en vivo al Admin API de Shopify (GraphQL 2026-10)</p>
    <h1 style="margin:8px 0 24px">Pedido ${order.name || ""}</h1>
    <p><b>Estado financiero:</b> <span style="background:#d1fae5;padding:2px 8px;border-radius:6px">${order.displayFinancialStatus || ""}</span></p>
    <p><b>Tags:</b> ${(order.tags || []).join(", ")}</p>
    <p><b>Total:</b> ${order.totalPriceSet?.shopMoney?.amount || ""} ${order.totalPriceSet?.shopMoney?.currencyCode || ""}</p>
    <p><b>Nota del pedido:</b></p><pre style="white-space:pre-wrap;background:#f4f4f5;padding:12px;border-radius:8px">${String(order.note || "").replace(/</g, "&lt;")}</pre>
  </body>`);
  if (simulateAfterS !== null) await simulationBadge(page);
  await rec.caption("En Shopify el pedido quedó Pagado, con tag codi-pagado y el transactionId en la nota", 5000);
} finally {
  await rec.finish();
}

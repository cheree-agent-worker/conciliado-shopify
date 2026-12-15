#!/usr/bin/env node
// Fills the <UPPER_SNAKE> placeholders of the submission docs with values from
// entrega/valores.env and writes the result to entrega/final/ (git-ignored).
// Fails if a placeholder remains, a value looks like a secret, descripcion has
// more than 500 words or instrucciones-prueba more than 1000.
//   node entrega/llenar.mjs           fill and write entrega/final/
//   node entrega/llenar.mjs --check   only word counts + list pending placeholders (no values needed)
import { readFileSync, writeFileSync, mkdirSync, existsSync } from "node:fs";
import { join } from "node:path";

const dir = import.meta.dirname;
const checkOnly = process.argv.includes("--check");
const DOCS = ["descripcion.md", "declaracion-componentes.md", "instrucciones-prueba.md"];
const LIMITS = { "descripcion.md": 500, "instrucciones-prueba.md": 1000 };
const PLACEHOLDER = /<([A-Z][A-Z0-9_]+)>/g;
const SECRET = /sk_live_|sk_test_|whsec_[A-Za-z0-9+/]{10,}/;

const words = (t) => t.split(/\s+/).filter(Boolean).length;

function readEnv(path) {
  const out = {};
  for (const raw of readFileSync(path, "utf8").split("\n")) {
    const line = raw.trim();
    if (!line || line.startsWith("#") || !line.includes("=")) continue;
    const i = line.indexOf("=");
    out[line.slice(0, i).trim()] = line.slice(i + 1).trim().replace(/^["']|["']$/g, "");
  }
  return out;
}

const errors = [];
let values = {};
const envPath = join(dir, "valores.env");
if (existsSync(envPath)) values = readEnv(envPath);
else if (!checkOnly) {
  console.error("Falta entrega/valores.env (copia entrega/valores.example.env y llénalo).");
  process.exit(1);
}

for (const [k, v] of Object.entries(values)) {
  if (SECRET.test(v)) errors.push(`valores.env: ${k} parece un secreto; no lo uses aquí.`);
  if (/REPLACE/.test(v)) errors.push(`valores.env: ${k} sigue con el valor de ejemplo (REPLACE).`);
}
if (values.API_URL && !values.API_URL.endsWith("/")) errors.push("valores.env: API_URL debe terminar en '/'.");

if (!checkOnly) mkdirSync(join(dir, "final"), { recursive: true });
const pending = new Set();
for (const name of DOCS) {
  let text = readFileSync(join(dir, name), "utf8");
  const found = [...new Set([...text.matchAll(PLACEHOLDER)].map((m) => m[1]))];
  for (const key of found) {
    if (values[key]) text = text.split(`<${key}>`).join(values[key]);
    else pending.add(`${name}: <${key}>`);
  }
  const left = [...text.matchAll(PLACEHOLDER)].map((m) => m[0]);
  if (!checkOnly && left.length) errors.push(`${name}: quedan placeholders ${left.join(", ")}`);
  const limit = LIMITS[name];
  const n = words(text);
  console.log(`${name}: ${n} palabras${limit ? ` (límite ${limit})` : ""}`);
  if (limit && n > limit) errors.push(`${name}: ${n} palabras > ${limit}`);
  if (!checkOnly && !errors.length) writeFileSync(join(dir, "final", name), text);
}

if (checkOnly && pending.size) console.log(`Placeholders pendientes (esperado antes del deploy):\n  ${[...pending].join("\n  ")}`);
if (errors.length) {
  console.error("ERRORES:\n  " + errors.join("\n  "));
  process.exit(1);
}
console.log(checkOnly ? "OK (--check)." : "Listo: entrega/final/ generado (no lo subas a git).");

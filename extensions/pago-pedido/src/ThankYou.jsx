// Thank-you page block: shows the CoDi QR for this order, a countdown, and flips to
// "Pago recibido" when the backend reports PAID. The block never decides that an
// order is paid; it only reads GET /status/{token}, which reflects verified pey webhooks.
import '@shopify/ui-extensions/preact';
import {render} from 'preact';
import {useEffect, useState} from 'preact/hooks';

export default async () => {
  render(<PagoPedido />, document.body);
};

const FINAL = ['PAID', 'REVIEW', 'CANCELLED'];

function mmss(seconds) {
  const m = Math.floor(seconds / 60);
  const s = seconds % 60;
  return `${m}:${s < 10 ? '0' : ''}${s}`;
}

function PagoPedido() {
  const rawUrl = shopify.settings.value.api_url || '';
  const apiUrl = rawUrl ? rawUrl.replace(/\/+$/, '') + '/' : '';
  const orderId = shopify.orderConfirmation.value?.order?.id;

  const [view, setViewRaw] = useState(null);
  // Fallback link even when the backend refuses to charge from this page.
  const [payUrl, setPayUrl] = useState(apiUrl ? `${apiUrl}pay` : null);
  // Server time minus device time, so a wrong phone clock can't expire the QR early.
  const [offset, setOffset] = useState(0);
  const [error, setError] = useState(null);
  const [hidden, setHidden] = useState(false);
  const [busy, setBusy] = useState(false);
  const [phone, setPhone] = useState('');
  const [now, setNow] = useState(Math.floor(Date.now() / 1000));

  function setView(body) {
    if (typeof body.serverNow === 'number') setOffset(body.serverNow - Math.floor(Date.now() / 1000));
    setViewRaw(body);
  }

  async function createCharge(extra = {}) {
    setBusy(true);
    setError(null);
    try {
      const token = await shopify.sessionToken.get();
      const res = await fetch(`${apiUrl}charges`, {
        method: 'POST',
        headers: {'Content-Type': 'application/json', Authorization: `Bearer ${token}`},
        body: JSON.stringify({orderId, method: 'qr', ...extra}),
      });
      const body = await res.json().catch(() => ({}));
      if (res.status === 422) {
        setHidden(true); // not a CoDi order: render nothing
        return;
      }
      if (!res.ok) throw new Error(body.message || 'No pudimos generar tu cobro.');
      setView(body);
      if (body.payUrl) setPayUrl(body.payUrl);
    } catch (e) {
      setError(e.message || 'No pudimos generar tu cobro.');
    } finally {
      setBusy(false);
    }
  }

  useEffect(() => {
    if (apiUrl && orderId) createCharge();
    else setHidden(true);
  }, []);

  useEffect(() => {
    const id = setInterval(() => setNow(Math.floor(Date.now() / 1000)), 1000);
    return () => clearInterval(id);
  }, []);

  useEffect(() => {
    if (!view?.statusToken || FINAL.includes(view.status)) return undefined;
    const id = setInterval(async () => {
      try {
        const res = await fetch(`${apiUrl}status/${encodeURIComponent(view.statusToken)}`);
        if (res.ok) {
          const body = await res.json();
          // NONE right after creation is index lag, not a real state: keep the current view.
          if (body.status !== 'NONE') setView(body);
        }
      } catch (e) {
        // transient network error: keep polling
      }
    }, 3000);
    return () => clearInterval(id);
  }, [view?.statusToken, view?.status]);

  if (hidden) return null;

  if (!view || view.status === 'NONE') {
    return (
      <s-section heading="Paga tu pedido con CoDi">
        {error ? (
          <s-stack gap="base">
            <s-banner tone="critical">{error}</s-banner>
            <s-button onClick={() => createCharge()} loading={busy}>Intentar de nuevo</s-button>
            {payUrl && (
              <s-link href={payUrl} target="_blank">Pagar mi pedido desde otra página</s-link>
            )}
          </s-stack>
        ) : (
          <s-spinner accessibilityLabel="Generando tu cobro CoDi" />
        )}
      </s-section>
    );
  }

  const left = Math.max(0, (view.expiresAt || 0) - (now + offset));
  const status = view.status === 'PENDING' && left === 0 ? 'EXPIRED' : view.status;

  return (
    <s-section heading="Paga tu pedido con CoDi">
      <s-stack gap="base">
        <s-text type="strong">{view.amountLabel}</s-text>
        <s-text color="subdued">
          {view.shopName ? `${view.shopName} · ` : ''}Pedido {view.orderName}
        </s-text>

        {status === 'PAID' && (
          <s-banner tone="success" heading="Pago recibido">
            Tu banco confirmó el pago con CoDi. La tienda ya lo ve en tu pedido.
          </s-banner>
        )}

        {status === 'PENDING' && view.method === 'qr' && view.qrString && (
          <s-stack gap="base" alignItems="center">
            <s-qr-code content={view.qrString} size="fill" accessibilityLabel="Código QR de cobro CoDi" />
            <s-text>El cobro vence en {mmss(left)}</s-text>
          </s-stack>
        )}

        {status === 'PENDING' && view.method === 'push' && (
          <s-banner tone="info" heading="Revisa tu app bancaria">
            Te enviamos la solicitud de cobro CoDi. Ábrela y acepta el pago. Vence en {mmss(left)}.
          </s-banner>
        )}

        {status === 'PENDING' && (
          <s-unordered-list>
            <s-list-item>Abre la app de tu banco y busca CoDi o "Pagar con QR".</s-list-item>
            <s-list-item>Escanea el código y confirma el pago.</s-list-item>
            <s-list-item>Esta página cambia sola a "Pago recibido".</s-list-item>
          </s-unordered-list>
        )}

        {status === 'PENDING' && view.pushAvailable && view.method === 'qr' && (
          <s-stack gap="small-200">
            <s-phone-field
              label="¿Compras desde tu celular? Recibe el cobro en tu app bancaria"
              value={phone}
              onInput={(e) => setPhone(e.currentTarget.value)}
            />
            <s-button variant="secondary" loading={busy} onClick={() => createCharge({method: 'push', phone})}>
              Enviar cobro a mi app bancaria
            </s-button>
          </s-stack>
        )}

        {status === 'EXPIRED' && (
          <s-stack gap="base">
            <s-banner tone="warning" heading="El cobro venció">Genera uno nuevo para pagar tu pedido.</s-banner>
            <s-button loading={busy} onClick={() => createCharge()}>Generar un cobro nuevo</s-button>
          </s-stack>
        )}

        {status === 'REVIEW' && (
          <s-banner tone="warning" heading="Pago en revisión">
            Recibimos un pago que no coincide con tu pedido. La tienda lo revisará y te contactará.
          </s-banner>
        )}

        {status === 'CANCELLED' && (
          <s-banner tone="critical" heading="Pedido cancelado">Este pedido se canceló por falta de pago.</s-banner>
        )}

        {error && <s-banner tone="critical">{error}</s-banner>}

        {status !== 'PAID' && payUrl && (
          <s-link href={`${payUrl}?pedido=${encodeURIComponent(String(view.orderName || '').replace('#', ''))}`} target="_blank">
            ¿Prefieres pagar después? Pagar mi pedido
          </s-link>
        )}
      </s-stack>
    </s-section>
  );
}

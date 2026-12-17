#!/usr/bin/env node
/* Market Wire collector: public, free market-data WebSockets from 9 exchanges.
 * Saves exact raw frames (base64 of received bytes) to JSONL. No API keys, no auth.
 * Usage: node scripts/market_wire_capture.mjs --seconds 4 --out results/market_wire/capture.jsonl
 */
import fs from 'node:fs';
import path from 'node:path';

const args = Object.fromEntries(process.argv.slice(2).reduce((acc, cur, i, arr) => {
  if (cur.startsWith('--')) acc.push([cur.slice(2), arr[i + 1] && !arr[i + 1].startsWith('--') ? arr[i + 1] : 'true']);
  return acc;
}, []));
const seconds = Number(args.seconds || 4);
const outPath = args.out || 'results/market_wire/capture.jsonl';
const maxPerExchange = Number(args.max || 5000);

const targets = [
  { name: 'binance', url: 'wss://stream.binance.com:9443/ws/btcusdt@aggTrade' },
  { name: 'coinbase', url: 'wss://ws-feed.exchange.coinbase.com', sub: { type: 'subscribe', product_ids: ['BTC-USD'], channels: ['matches'] } },
  { name: 'kraken', url: 'wss://ws.kraken.com/v2', sub: { method: 'subscribe', params: { channel: 'ticker', symbol: ['BTC/USD'] } } },
  { name: 'bybit', url: 'wss://stream.bybit.com/v5/public/spot', sub: { op: 'subscribe', args: ['publicTrade.BTCUSDT'] } },
  { name: 'okx', url: 'wss://ws.okx.com/ws/v5/public', sub: { op: 'subscribe', args: [{ channel: 'trades', instId: 'BTC-USDT' }] } },
  { name: 'hyperliquid', url: 'wss://api.hyperliquid.xyz/ws', sub: { method: 'subscribe', subscription: { type: 'trades', coin: 'BTC' } } },
  { name: 'bitstamp', url: 'wss://ws.bitstamp.net', sub: { event: 'bts:subscribe', data: { channel: 'live_trades_btcusd' } } },
  { name: 'bitfinex', url: 'wss://api-pub.bitfinex.com/ws/2', sub: { event: 'subscribe', channel: 'trades', symbol: 'tBTCUSD' } },
  { name: 'deribit', url: 'wss://www.deribit.com/ws/api/v2', sub: { jsonrpc: '2.0', id: 1, method: 'public/subscribe', params: { channels: ['trades.BTC_USD.100ms'] } } },
];

fs.mkdirSync(path.dirname(outPath), { recursive: true });
const out = fs.createWriteStream(outPath);
const counts = Object.fromEntries(targets.map(t => [t.name, { opened: false, messages: 0, bytes: 0, errors: 0 }]));
let totalBytes = 0;
const sockets = [];

function rawToBuf(data) {
  if (typeof data === 'string') return Buffer.from(data, 'utf8');
  if (data instanceof ArrayBuffer) return Buffer.from(new Uint8Array(data));
  if (ArrayBuffer.isView(data)) return Buffer.from(data.buffer, data.byteOffset, data.byteLength);
  return Buffer.from(String(data), 'utf8');
}

for (const t of targets) {
  const rec = counts[t.name];
  try {
    const ws = new WebSocket(t.url);
    sockets.push(ws);
    ws.onopen = () => { rec.opened = true; if (t.sub) ws.send(JSON.stringify(t.sub)); };
    ws.onmessage = (ev) => {
      if (rec.messages >= maxPerExchange) return;
      const buf = rawToBuf(ev.data);
      rec.messages += 1;
      rec.bytes += buf.length;
      totalBytes += buf.length;
      out.write(JSON.stringify({ ts_ms: Date.now(), exchange: t.name, bytes: buf.length, raw_b64: buf.toString('base64') }) + '\n');
    };
    ws.onerror = () => { rec.errors += 1; };
    ws.onclose = () => {};
  } catch (e) {
    rec.errors += 1;
  }
}

await new Promise(resolve => {
  setTimeout(() => {
    for (const ws of sockets) { try { ws.close(); } catch {} }
    out.end(() => resolve());
  }, seconds * 1000);
});
console.log(JSON.stringify({ ok: true, seconds, out: outPath, total_bytes: totalBytes, counts }));

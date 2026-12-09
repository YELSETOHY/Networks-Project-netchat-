// Protocol B: JSON over plain HTTP. One GET /lp/poll is always open so the
// server has a request it can answer the moment something arrives.

import { Transport } from './base.js';

const POLL_TIMEOUT_MS = 15000;
const REQUEST_TIMEOUT_MS = 8000;

class HttpError extends Error {
  constructor(status, data) {
    super(data?.error?.message ?? `HTTP ${status}`);
    this.status = status;
    this.code = data?.error?.code;
  }
}

export class HttpTransport extends Transport {
  static id = 'http';
  static label = 'JSON over HTTP long-polling';

  constructor(options) {
    super(options);
    this.generation = 0;
    this.controller = null;
    this.sendChain = Promise.resolve();
    this.handlePageHide = () => {
      if (this.sid) navigator.sendBeacon('/lp/bye', JSON.stringify({ sid: this.sid }));
    };
  }

  start() {
    window.addEventListener('pagehide', this.handlePageHide);
    super.start();
  }

  stop() {
    window.removeEventListener('pagehide', this.handlePageHide);
    if (this.sid) navigator.sendBeacon('/lp/bye', JSON.stringify({ sid: this.sid }));
    super.stop();
  }

  async open() {
    const generation = ++this.generation;
    this.controller = new AbortController();
    this.setStatus(this.attempt === 0 ? 'connecting' : 'reconnecting');
    this.lastHeard = Date.now();

    try {
      const request = { since: this.getCursor() };
      if (this.sid) request.resume = this.sid;
      const data = await this.request('POST', '/lp/connect', request, { auth: true });
      if (generation !== this.generation) return;

      this.sid = data.sid;
      this.lastHeard = Date.now();
      this.on.welcome?.(data.user);
      data.messages.forEach((m) => this.on.message(fromJson(m)));
      this.markReady();
      this.pollLoop(generation);
    } catch (err) {
      if (generation !== this.generation) return;
      if (err.status === 401) {
        this.stop();
        this.on.authFailed?.();
        return;
      }
      this.scheduleReconnect();
    }
  }

  async pollLoop(generation) {
    while (generation === this.generation && !this.stopped) {
      let data;
      try {
        const query = `sid=${encodeURIComponent(this.sid)}&since=${this.getCursor()}`;
        data = await this.request('GET', `/lp/poll?${query}`, undefined, { timeout: POLL_TIMEOUT_MS });
      } catch {
        // Network error, timeout or expired session (410): start a fresh
        // session. It replays everything after our cursor, so nothing is missed.
        if (generation === this.generation) this.scheduleReconnect();
        return;
      }
      if (generation !== this.generation) return;
      this.lastHeard = Date.now();
      data.messages.forEach((m) => this.on.message(fromJson(m)));
      data.events.forEach((e) => this.handleEvent(e));
    }
  }

  close() {
    this.generation += 1;
    this.ready = false;
    this.controller?.abort();
  }

  checkAlive() {
    // A poll answers at least every few seconds (the server pings every 3 s).
    if (this.ready && Date.now() - this.lastHeard > POLL_TIMEOUT_MS) this.reconnectNow();
  }

  send(message) {
    if (!this.ready) return false;
    // Sends are chained so they reach the server in the order they were typed,
    // even though the browser could run several POSTs in parallel.
    this.sendChain = this.sendChain.then(() => this.postMessage(message));
    return true;
  }

  async postMessage({ cid, to, body }) {
    if (!this.ready) return;
    const generation = this.generation;
    try {
      const data = await this.request('POST', '/lp/send', { sid: this.sid, cid, to, body });
      this.on.ack(data.ack);
    } catch (err) {
      if (err.status === 422) {
        this.on.rejected?.({ cid, code: err.code, message: err.message });
      } else if (generation === this.generation) {
        // Expired session (410), timeout or network error. The message is
        // still in the outbox: start a fresh session, which resends the whole
        // outbox once it is ready (the server ignores a cid it already has).
        // If we already reconnected meanwhile, that reconnect resends it.
        this.reconnectNow();
      }
    }
  }

  handleEvent(event) {
    switch (event.type) {
      case 'ping':
        this.request('POST', '/lp/pong', { sid: this.sid, ts: event.ts }).catch(() => {});
        break;
      case 'presence':
        this.on.presence?.(event.user, event.online);
        break;
      case 'group':
        this.on.group?.(event.group);
        break;
      default:
        console.warn('unknown event', event);
    }
  }

  async request(method, path, body, { auth = false, timeout = REQUEST_TIMEOUT_MS } = {}) {
    const headers = {};
    if (body !== undefined) headers['Content-Type'] = 'application/json';
    if (auth) headers.Authorization = `Bearer ${this.token}`;

    const timer = new AbortController();
    const timeoutId = setTimeout(() => timer.abort(), timeout);
    const signal = anySignal([timer.signal, this.controller.signal]);
    try {
      const res = await fetch(path, {
        method,
        headers,
        body: body === undefined ? undefined : JSON.stringify(body),
        signal,
        cache: 'no-store',
      });
      if (res.status === 204) return null;
      const data = await res.json().catch(() => null);
      if (!res.ok) throw new HttpError(res.status, data);
      return data;
    } finally {
      clearTimeout(timeoutId);
    }
  }
}

function fromJson(m) {
  return { id: m.id, cid: m.cid, from: m.from, to: m.to, ts: m.ts, body: m.body };
}

function anySignal(signals) {
  if (AbortSignal.any) return AbortSignal.any(signals);
  const controller = new AbortController();
  for (const s of signals) {
    if (s.aborted) controller.abort();
    else s.addEventListener('abort', () => controller.abort(), { once: true });
  }
  return controller.signal;
}

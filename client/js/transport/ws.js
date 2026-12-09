// Protocol A: CHAT/1 frames over one WebSocket.

import { Transport } from './base.js';
import { decodeFrames, encodeFrame } from './chat1.js';

// The server pings every 3 s, so this much silence means the link is dead
// even if the browser still reports the socket as open (e.g. airplane mode).
const SILENCE_LIMIT_MS = 7000;

export class WsTransport extends Transport {
  static id = 'ws';
  static label = 'CHAT/1 over WebSocket';

  open() {
    this.setStatus(this.attempt === 0 ? 'connecting' : 'reconnecting');
    const scheme = location.protocol === 'https:' ? 'wss' : 'ws';
    const ws = new WebSocket(`${scheme}://${location.host}/ws`);
    ws.binaryType = 'arraybuffer';
    this.ws = ws;
    this.lastHeard = Date.now();

    ws.onopen = () => {
      const hello = { token: this.token, since: this.getCursor() };
      if (this.sid) hello.resume = this.sid;
      ws.send(encodeFrame('HELLO', hello));
    };
    ws.onmessage = (event) => {
      if (ws !== this.ws) return;
      this.lastHeard = Date.now();
      this.receive(new Uint8Array(event.data));
    };
    ws.onclose = () => {
      if (ws !== this.ws) return;
      this.ws = null;
      this.scheduleReconnect();
    };
    ws.onerror = () => ws.close();
  }

  close() {
    const ws = this.ws;
    this.ws = null;
    this.ready = false;
    if (ws) {
      ws.onclose = null;
      ws.close();
    }
  }

  checkAlive() {
    if (this.ws && Date.now() - this.lastHeard > SILENCE_LIMIT_MS) this.reconnectNow();
  }

  send({ cid, to, body }) {
    if (!this.ready || this.ws?.readyState !== WebSocket.OPEN) return false;
    this.ws.send(encodeFrame('SEND', { cid, to }, body));
    return true;
  }

  receive(bytes) {
    let frames;
    try {
      frames = decodeFrames(bytes);
    } catch (err) {
      console.warn(err);
      return;
    }
    for (const frame of frames) this.handleFrame(frame);
  }

  handleFrame({ command, headers, body }) {
    switch (command) {
      case 'WELCOME':
        this.sid = headers.sid;
        this.on.welcome?.(headers.user);
        break;
      case 'MSG':
        this.on.message({
          id: Number(headers.id),
          cid: headers.cid,
          from: headers.from,
          to: headers.to,
          ts: Number(headers.ts),
          body,
        });
        break;
      case 'SYNCED':
        this.markReady();
        break;
      case 'ACK':
        this.on.ack({ cid: headers.cid, id: Number(headers.id), ts: Number(headers.ts) });
        break;
      case 'ERR':
        if (headers.code === 'auth') {
          this.stop();
          this.on.authFailed?.();
        } else if (headers.cid) {
          this.on.rejected?.({ cid: headers.cid, code: headers.code, message: body });
        } else {
          console.warn('server error', headers.code, body);
        }
        break;
      case 'PING':
        this.ws?.send(encodeFrame('PONG', { ts: headers.ts }));
        break;
      case 'PRESENCE':
        this.on.presence?.(headers.user, headers.online === '1');
        break;
      case 'GROUP':
        this.on.group?.({
          id: Number(headers.id),
          name: headers.name,
          members: headers.members ? headers.members.split(',') : [],
        });
        break;
      default:
        console.warn('unknown CHAT/1 command', command);
    }
  }
}

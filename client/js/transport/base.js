// Reconnect logic shared by both transports.
//
// A transport turns network traffic into calls on `handlers`:
//   status(state)            'connecting' | 'online' | 'reconnecting' | 'offline'
//   welcome(username)
//   message(msg)             {id, cid, from, to, ts, body}
//   ready()                  backlog replayed; safe to flush the outbox
//   ack({cid, id, ts})
//   rejected({cid, code, message})
//   presence(username, online)
//   group(group)
//   authFailed()
//
// Subclasses implement open(), close(), send(msg) and checkAlive().

const MAX_RETRY_DELAY_MS = 3000;

export class Transport {
  constructor({ token, getCursor, handlers }) {
    this.token = token;
    this.getCursor = getCursor;
    this.on = handlers;
    this.sid = null;
    this.ready = false;
    this.stopped = true;
    this.attempt = 0;
    this.retryTimer = null;
    this.lastHeard = Date.now();

    this.handleOnline = () => this.reconnectNow();
    this.handleVisibility = () => {
      if (document.visibilityState === 'visible') this.checkAlive();
    };
  }

  start() {
    this.stopped = false;
    window.addEventListener('online', this.handleOnline);
    document.addEventListener('visibilitychange', this.handleVisibility);
    this.watchdog = setInterval(() => this.checkAlive(), 1000);
    this.open();
  }

  stop() {
    this.stopped = true;
    window.removeEventListener('online', this.handleOnline);
    document.removeEventListener('visibilitychange', this.handleVisibility);
    clearInterval(this.watchdog);
    clearTimeout(this.retryTimer);
    this.close();
    this.setStatus('offline');
  }

  setStatus(state) {
    this.status = state;
    this.on.status?.(state);
  }

  markReady() {
    this.attempt = 0;
    this.ready = true;
    this.setStatus('online');
    this.on.ready?.();
  }

  // Called after a failure: try again with a growing delay (0.5 s, 1 s, 2 s, 3 s ...).
  scheduleReconnect() {
    if (this.stopped) return;
    this.ready = false;
    this.setStatus('reconnecting');
    clearTimeout(this.retryTimer);
    const delay = Math.min(500 * 2 ** this.attempt, MAX_RETRY_DELAY_MS);
    this.attempt += 1;
    this.retryTimer = setTimeout(() => this.open(), delay);
  }

  // Called when we have a reason to believe the network just came back.
  reconnectNow() {
    if (this.stopped) return;
    clearTimeout(this.retryTimer);
    this.attempt = 0;
    this.ready = false;
    this.close();
    this.open();
  }
}

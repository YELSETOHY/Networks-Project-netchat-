// Client-side state: users, groups, conversations and the outbox.
//
// Delivery guarantees on the client:
//  * Every outgoing message gets a random client id (cid) and stays in the
//    outbox (saved in localStorage) until the server ACKs it. After any
//    reconnect the whole outbox is sent again; the server ignores a cid it
//    has already stored, so a resend can never create a duplicate.
//  * Every incoming message has a server id. Ids we already hold are
//    dropped, and `cursor` (the highest id seen) tells the server where to
//    resume after a reconnect.

const ID_ALPHABET = 'abcdefghijklmnopqrstuvwxyz0123456789';

export function newClientId() {
  // crypto.randomUUID() needs HTTPS; getRandomValues also works on plain http://<LAN IP>.
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  return Array.from(bytes, (b) => ID_ALPHABET[b % ID_ALPHABET.length]).join('');
}

// Which chat a message belongs to: "g:<id>" for groups, "u:<other user>" for direct messages.
export function conversationKey(message, me) {
  if (message.to.startsWith('g:')) return message.to;
  return message.from === me ? message.to : `u:${message.from}`;
}

export class ChatStore extends EventTarget {
  constructor(me) {
    super();
    this.me = me;
    this.users = new Map();
    this.groups = new Map();
    this.byId = new Map();
    this.conversations = new Map();
    this.failed = new Map();
    this.cursor = 0;
    this.activeKey = null;
    this.countUnread = false;
    this.outboxKey = `outbox:${me}`;
    this.outbox = new Map(JSON.parse(localStorage.getItem(this.outboxKey) || '[]').map((m) => [m.cid, m]));
  }

  conversation(key) {
    let conv = this.conversations.get(key);
    if (!conv) {
      conv = { key, messages: [], unread: 0, lastTs: 0 };
      this.conversations.set(key, conv);
    }
    return conv;
  }

  setUsers(list) {
    this.users = new Map(list.map((u) => [u.username, { username: u.username, online: u.online }]));
    this.changed();
  }

  setPresence(username, online) {
    const user = this.users.get(username) ?? { username };
    user.online = online;
    this.users.set(username, user);
    this.changed();
  }

  setGroups(list) {
    this.groups = new Map(list.map((g) => [g.id, g]));
    this.changed();
  }

  addGroup(group) {
    this.groups.set(group.id, group);
    this.changed();
  }

  addMessage(message) {
    if (this.byId.has(message.id)) return;
    this.byId.set(message.id, message);
    if (message.id > this.cursor) this.cursor = message.id;
    if (message.from === this.me && this.outbox.delete(message.cid)) this.saveOutbox();
    if (message.from !== this.me && message.to.startsWith('u:') && !this.users.has(message.from)) {
      this.users.set(message.from, { username: message.from, online: false });
    }

    const conv = this.conversation(conversationKey(message, this.me));
    insertById(conv.messages, message);
    conv.lastTs = Math.max(conv.lastTs, message.ts);
    if (this.countUnread && message.from !== this.me && conv.key !== this.activeKey) conv.unread += 1;
    this.changed(conv.key);
  }

  queue(to, body) {
    const pending = { cid: newClientId(), from: this.me, to, body, ts: Date.now() };
    this.outbox.set(pending.cid, pending);
    this.saveOutbox();
    this.conversation(to).lastTs = pending.ts;
    this.changed(to);
    return pending;
  }

  acknowledge({ cid, id, ts }) {
    const pending = this.outbox.get(cid);
    if (pending) this.addMessage({ ...pending, id, ts });
  }

  reject({ cid, message }) {
    const pending = this.outbox.get(cid);
    if (!pending) return;
    this.outbox.delete(cid);
    this.saveOutbox();
    this.failed.set(cid, { ...pending, error: message });
    this.changed(conversationKey(pending, this.me));
  }

  pendingFor(key) {
    const items = [];
    for (const m of this.outbox.values()) if (conversationKey(m, this.me) === key) items.push(m);
    for (const m of this.failed.values()) if (conversationKey(m, this.me) === key) items.push(m);
    return items;
  }

  open(key) {
    this.activeKey = key;
    if (key) this.conversation(key).unread = 0;
    this.changed(key);
  }

  saveOutbox() {
    localStorage.setItem(this.outboxKey, JSON.stringify([...this.outbox.values()]));
  }

  changed(key = null) {
    this.dispatchEvent(new CustomEvent('change', { detail: { key } }));
  }
}

function insertById(list, message) {
  let i = list.length;
  while (i > 0 && list[i - 1].id > message.id) i -= 1;
  list.splice(i, 0, message);
}

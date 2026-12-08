// DOM rendering. User-provided text is only ever set through textContent,
// so a message like "<b>hi</b>" shows up literally instead of as HTML.

const timeFormat = new Intl.DateTimeFormat(undefined, { hour: '2-digit', minute: '2-digit' });

function el(tag, props = {}, ...children) {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children);
  return node;
}

export function conversationTitle(store, key) {
  if (key.startsWith('g:')) return store.groups.get(Number(key.slice(2)))?.name ?? 'Group';
  return key.slice(2);
}

export function conversationSubtitle(store, key) {
  if (key.startsWith('g:')) {
    const group = store.groups.get(Number(key.slice(2)));
    return group ? `${group.members.length} members: ${group.members.join(', ')}` : '';
  }
  return store.users.get(key.slice(2))?.online ? 'online' : 'offline';
}

function conversationItems(store) {
  const items = [];
  for (const group of store.groups.values()) {
    items.push({ key: `g:${group.id}`, kind: 'group', name: group.name, online: false });
  }
  for (const user of store.users.values()) {
    if (user.username === store.me) continue;
    items.push({ key: `u:${user.username}`, kind: 'user', name: user.username, online: Boolean(user.online) });
  }
  for (const item of items) {
    const conv = store.conversations.get(item.key);
    const last = conv?.messages.at(-1);
    item.unread = conv?.unread ?? 0;
    item.lastTs = conv?.lastTs ?? 0;
    item.preview = last ? `${last.from === store.me ? 'You: ' : ''}${last.body.split('\n')[0]}` : '';
  }
  return items.sort(
    (a, b) => b.lastTs - a.lastTs || Number(b.online) - Number(a.online) || a.name.localeCompare(b.name),
  );
}

export function renderConversationList(listEl, store) {
  const rows = conversationItems(store).map((item) => {
    const avatar = el('span', {
      className: `avatar ${item.kind}${item.online ? ' online' : ''}`,
      textContent: item.kind === 'group' ? '#' : item.name[0].toUpperCase(),
    });
    const text = el(
      'div',
      { className: 'conv-text' },
      el('span', { className: 'conv-name', textContent: item.name }),
      el('span', { className: 'conv-preview', textContent: item.preview, dir: 'auto' }),
    );
    const row = el('li', { className: `conv-item${item.key === store.activeKey ? ' active' : ''}` }, avatar, text);
    row.dataset.key = item.key;
    if (item.unread) row.append(el('span', { className: 'badge', textContent: String(item.unread) }));
    return row;
  });
  if (rows.length === 0) {
    rows.push(el('li', { className: 'conv-empty', textContent: 'No other users yet. Ask your teammates to register.' }));
  }
  listEl.replaceChildren(...rows);
}

export function renderMessages(listEl, store, key) {
  const isGroup = key.startsWith('g:');
  const confirmed = store.conversations.get(key)?.messages ?? [];
  const items = [...confirmed, ...store.pendingFor(key)].map((m) => messageItem(m, store.me, isGroup));
  listEl.replaceChildren(...items);
}

function messageItem(message, me, isGroup) {
  const mine = message.from === me;
  const item = el('li', { className: `msg ${mine ? 'mine' : 'theirs'}` });
  if (isGroup && !mine) item.append(el('div', { className: 'msg-sender', textContent: message.from }));
  item.append(el('div', { className: 'msg-body', textContent: message.body, dir: 'auto' }));

  let meta = timeFormat.format(message.ts);
  if (message.error) {
    item.classList.add('failed');
    meta += ` · not sent: ${message.error}`;
  } else if (mine && message.id === undefined) {
    item.classList.add('pending');
    meta += ' · sending…';
  } else if (mine) {
    meta += ' ✓';
  }
  item.append(el('div', { className: 'msg-meta', textContent: meta }));
  return item;
}

export function renderStatus(pill, status, label) {
  const text = {
    connecting: 'Connecting…',
    online: label,
    reconnecting: 'Reconnecting…',
    offline: 'Offline',
  }[status] ?? status;
  pill.textContent = text;
  pill.className = `pill ${status}`;
}

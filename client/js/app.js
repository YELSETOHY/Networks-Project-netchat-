// Entry point of the web client: login, wiring the store to a transport, and UI events.

import { api, ApiError } from './api.js';
import { ChatStore } from './store.js';
import { HttpTransport } from './transport/http.js';
import { WsTransport } from './transport/ws.js';
import * as views from './views.js';

const TRANSPORTS = { ws: WsTransport, http: HttpTransport };
const $ = (id) => document.getElementById(id);
const isTouch = matchMedia('(pointer: coarse)').matches;

const state = {
  token: null,
  me: null,
  store: null,
  transport: null,
  protocol: TRANSPORTS[localStorage.getItem('protocol')] ? localStorage.getItem('protocol') : 'ws',
  scrollToEnd: false,
};

// Session

async function boot() {
  bindAuthView();
  bindChatView();
  $('auth-protocol').value = state.protocol;

  const token = localStorage.getItem('token');
  const username = localStorage.getItem('username');
  if (token && username) {
    try {
      await api.me(token);
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        localStorage.removeItem('token');
        return showAuth();
      }
      // Server unreachable right now: open the chat anyway, the transport keeps retrying.
    }
    return enterChat(token, username);
  }
  showAuth();
}

function enterChat(token, username) {
  state.token = token;
  state.me = username;
  localStorage.setItem('token', token);
  localStorage.setItem('username', username);

  state.store = new ChatStore(username);
  state.store.addEventListener('change', scheduleRender);
  $('me-name').textContent = username;
  $('auth-view').hidden = true;
  $('chat-view').hidden = false;

  refreshDirectory();
  startTransport();
  render();
}

function logout() {
  state.transport?.stop();
  if (state.token) api.logout(state.token).catch(() => {});
  localStorage.removeItem('token');
  localStorage.removeItem('username');
  state.transport = null;
  state.store = null;
  state.token = null;
  document.body.classList.remove('in-conversation');
  showAuth();
}

function showAuth() {
  $('chat-view').hidden = true;
  $('auth-view').hidden = false;
}

async function refreshDirectory() {
  const store = state.store;
  try {
    const [users, groups] = await Promise.all([api.users(state.token), api.groups(state.token)]);
    if (store !== state.store) return;
    store.setUsers(users.users);
    store.setGroups(groups.groups);
  } catch (err) {
    if (err instanceof ApiError && err.status === 401) logout();
  }
}

// Transport

function startTransport() {
  const Transport = TRANSPORTS[state.protocol];
  const store = state.store;
  state.transport = new Transport({
    token: state.token,
    getCursor: () => store.cursor,
    handlers: {
      status: (status) => views.renderStatus($('status-pill'), status, Transport.label),
      message: (message) => {
        store.addMessage(message);
        const groupId = message.to.startsWith('g:') ? Number(message.to.slice(2)) : null;
        if (groupId !== null && !store.groups.has(groupId)) refreshDirectory();
      },
      ready: () => {
        store.countUnread = true;
        for (const pending of store.outbox.values()) state.transport.send(pending);
        refreshDirectory();
      },
      ack: (ack) => store.acknowledge(ack),
      rejected: (rejection) => store.reject(rejection),
      presence: (username, online) => store.setPresence(username, online),
      group: (group) => store.addGroup(group),
      authFailed: logout,
    },
  });
  state.transport.start();
}

function switchProtocol() {
  const next = state.protocol === 'ws' ? 'http' : 'ws';
  if (!confirm(`Switch to ${TRANSPORTS[next].label}?`)) return;
  state.protocol = next;
  localStorage.setItem('protocol', next);
  $('auth-protocol').value = next;
  state.transport.stop();
  startTransport();
}

// Rendering

let renderQueued = false;

function scheduleRender() {
  if (renderQueued) return;
  renderQueued = true;
  requestAnimationFrame(() => {
    renderQueued = false;
    render();
  });
}

function render() {
  const store = state.store;
  if (!store) return;
  views.renderConversationList($('conversation-list'), store);

  const key = store.activeKey;
  $('empty-state').hidden = Boolean(key);
  $('message-list').hidden = !key;
  $('composer').hidden = !key;
  if (!key) return;

  $('conv-title').textContent = views.conversationTitle(store, key);
  $('conv-subtitle').textContent = views.conversationSubtitle(store, key);
  const list = $('message-list');
  const nearBottom = list.scrollHeight - list.scrollTop - list.clientHeight < 120;
  views.renderMessages(list, store, key);
  if (nearBottom || state.scrollToEnd) list.scrollTop = list.scrollHeight;
  state.scrollToEnd = false;
}

function openConversation(key) {
  state.store.open(key);
  state.scrollToEnd = true;
  document.body.classList.toggle('in-conversation', Boolean(key));
  if (key && !isTouch) $('composer-input').focus();
}

// UI events

function bindAuthView() {
  $('auth-form').addEventListener('submit', async (event) => {
    event.preventDefault();
    const action = event.submitter?.dataset.action ?? 'login';
    const username = $('auth-username').value.trim();
    const password = $('auth-password').value;
    state.protocol = $('auth-protocol').value;
    localStorage.setItem('protocol', state.protocol);

    $('auth-error').textContent = '';
    setFormBusy($('auth-form'), true);
    try {
      const result = action === 'register'
        ? await api.register(username, password)
        : await api.login(username, password);
      $('auth-password').value = '';
      enterChat(result.token, result.username);
    } catch (err) {
      $('auth-error').textContent = err instanceof ApiError ? err.message : 'Cannot reach the server.';
    } finally {
      setFormBusy($('auth-form'), false);
    }
  });
}

function bindChatView() {
  $('conversation-list').addEventListener('click', (event) => {
    const row = event.target.closest('[data-key]');
    if (row) openConversation(row.dataset.key);
  });
  $('back-btn').addEventListener('click', () => openConversation(null));
  $('status-pill').addEventListener('click', switchProtocol);
  $('logout-btn').addEventListener('click', () => {
    if (confirm('Log out?')) logout();
  });

  const input = $('composer-input');
  $('composer').addEventListener('submit', (event) => {
    event.preventDefault();
    sendCurrent();
  });
  input.addEventListener('keydown', (event) => {
    // Desktop: Enter sends, Shift+Enter adds a line. Phones: Enter adds a line, the button sends.
    if (event.key === 'Enter' && !event.shiftKey && !isTouch && !event.isComposing) {
      event.preventDefault();
      sendCurrent();
    }
  });
  input.addEventListener('input', () => autoGrow(input));
  // Keep the keyboard open on phones when the send button is tapped.
  $('send-btn').addEventListener('pointerdown', (event) => event.preventDefault());

  $('new-group-btn').addEventListener('click', openGroupDialog);
  $('group-form').addEventListener('submit', createGroup);
}

function sendCurrent() {
  const input = $('composer-input');
  const store = state.store;
  const body = input.value;
  if (!body.trim() || !store.activeKey) return;

  const pending = store.queue(store.activeKey, body);
  state.transport.send(pending);
  state.scrollToEnd = true;
  input.value = '';
  autoGrow(input);
}

function autoGrow(textarea) {
  textarea.style.height = 'auto';
  textarea.style.height = `${Math.min(textarea.scrollHeight, 140)}px`;
}

function openGroupDialog() {
  const others = [...state.store.users.values()].filter((u) => u.username !== state.me);
  $('group-members').replaceChildren(
    ...others.map((u) => {
      const box = Object.assign(document.createElement('input'), { type: 'checkbox', value: u.username });
      const label = document.createElement('label');
      label.className = 'check';
      label.append(box, ` ${u.username}`);
      return label;
    }),
  );
  $('group-name').value = '';
  $('group-error').textContent = '';
  $('group-dialog').showModal();
}

async function createGroup(event) {
  if (event.submitter?.value !== 'create') return;
  event.preventDefault();
  const name = $('group-name').value.trim();
  const members = [...$('group-members').querySelectorAll('input:checked')].map((box) => box.value);
  try {
    const group = await api.createGroup(state.token, name, members);
    state.store.addGroup(group);
    $('group-dialog').close();
    openConversation(`g:${group.id}`);
  } catch (err) {
    $('group-error').textContent = err instanceof ApiError ? err.message : 'Cannot reach the server.';
  }
}

function setFormBusy(form, busy) {
  for (const button of form.querySelectorAll('button')) button.disabled = busy;
}

boot();

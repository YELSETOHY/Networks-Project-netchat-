// Server dashboard: subscribes to /api/metrics/stream (Server-Sent Events) and
// redraws the numbers every time a new snapshot arrives (once per second).

const $ = (id) => document.getElementById(id);
const PROTOCOL_NAMES = { ws: 'A · WebSocket', http: 'B · HTTP' };

function formatBytes(n) {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / 1024 / 1024).toFixed(2)} MB`;
}

function formatDuration(seconds) {
  const h = Math.floor(seconds / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  const s = seconds % 60;
  return h ? `${h}h ${m}m` : m ? `${m}m ${s}s` : `${s}s`;
}

function cell(text) {
  const td = document.createElement('td');
  td.textContent = text;
  return td;
}

function render(m) {
  const t = m.totals;
  $('m-active').textContent = m.active_connections;
  $('m-active-split').textContent =
    `${PROTOCOL_NAMES.ws}: ${m.connections_by_protocol.ws} · ${PROTOCOL_NAMES.http}: ${m.connections_by_protocol.http}`;
  $('m-users').textContent = m.online_users.length;
  $('m-users-list').textContent = m.online_users.join(', ') || 'nobody';
  $('m-msg-rate').textContent = `${m.rates.msgs_in_per_s} · ${m.rates.msgs_out_per_s}`;
  $('m-byte-rate').textContent = `${formatBytes(m.rates.bytes_in_per_s)} · ${formatBytes(m.rates.bytes_out_per_s)}`;
  $('m-rtt').textContent = m.latency.avg_rtt_ms === null ? '-' : `${m.latency.avg_rtt_ms} ms`;
  $('m-handling').textContent = m.latency.avg_handling_ms === null ? '-' : `${m.latency.avg_handling_ms} ms`;
  $('m-totals').textContent = `${t.messages_in ?? 0} msgs in · ${t.messages_out ?? 0} delivered`;
  $('m-totals-sub').textContent =
    `${formatBytes(t.bytes_in ?? 0)} in · ${formatBytes(t.bytes_out ?? 0)} out · ` +
    `${t.duplicates_dropped ?? 0} duplicates dropped`;
  $('m-stored').textContent = `${m.stored.messages} msgs · ${m.stored.users} users · ${m.stored.groups} groups`;
  $('m-uptime').textContent = `uptime ${formatDuration(m.uptime_s)}`;

  $('sessions').replaceChildren(...m.sessions.map((s) => {
    const row = document.createElement('tr');
    row.append(
      cell(s.user),
      cell(PROTOCOL_NAMES[s.protocol] ?? s.protocol),
      cell(s.addr),
      cell(formatDuration(s.connected_s)),
      cell(`${s.idle_s}s`),
      cell(s.rtt_ms === null ? '-' : `${s.rtt_ms} ms`),
    );
    return row;
  }));

  $('events').replaceChildren(...m.events.map((e) => {
    const li = document.createElement('li');
    const time = new Date(e.t * 1000).toLocaleTimeString();
    li.textContent = `${time}  ${e.text}`;
    return li;
  }));
}

async function showJoinUrls() {
  const info = await fetch('/api/server-info').then((r) => r.json());
  $('join-urls').replaceChildren(...info.join_urls.map((url) => {
    const li = document.createElement('li');
    li.textContent = url;
    return li;
  }));
}

function connect() {
  const source = new EventSource('/api/metrics/stream');
  source.onopen = () => {
    $('stream-state').textContent = 'live';
    $('stream-state').className = 'state live';
  };
  source.onmessage = (event) => render(JSON.parse(event.data));
  source.onerror = () => {
    $('stream-state').textContent = 'reconnecting…';
    $('stream-state').className = 'state';
  };
}

showJoinUrls();
connect();

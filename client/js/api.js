// REST calls for accounts, users and groups (not used for chat messages).

export class ApiError extends Error {
  constructor(status, code, message) {
    super(message);
    this.status = status;
    this.code = code;
  }
}

async function call(method, path, { token, body } = {}) {
  const headers = {};
  if (body !== undefined) headers['Content-Type'] = 'application/json';
  if (token) headers.Authorization = `Bearer ${token}`;

  const res = await fetch(path, {
    method,
    headers,
    body: body === undefined ? undefined : JSON.stringify(body),
    cache: 'no-store',
  });
  if (res.status === 204) return null;
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new ApiError(res.status, data.error?.code ?? `http_${res.status}`, data.error?.message ?? res.statusText);
  }
  return data;
}

export const api = {
  register: (username, password) => call('POST', '/api/register', { body: { username, password } }),
  login: (username, password) => call('POST', '/api/login', { body: { username, password } }),
  logout: (token) => call('POST', '/api/logout', { token }),
  me: (token) => call('GET', '/api/me', { token }),
  users: (token) => call('GET', '/api/users', { token }),
  groups: (token) => call('GET', '/api/groups', { token }),
  createGroup: (token, name, members) => call('POST', '/api/groups', { token, body: { name, members } }),
};

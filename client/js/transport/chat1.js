// CHAT/1 frame codec, the browser twin of server/protocols/chat1.py.
//
//   COMMAND\n key:value\n ... \n\n <body: exactly `len` bytes of UTF-8>
//
// Header values are percent-encoded. The body is sent as raw UTF-8 bytes, so
// quotes, backslashes, newlines and Arabic text need no escaping at all.

const encoder = new TextEncoder();
const decoder = new TextDecoder('utf-8');
const NEWLINE = 10;

export function encodeFrame(command, headers = {}, body = '') {
  const bodyBytes = encoder.encode(body);
  const lines = [command];
  for (const [key, value] of Object.entries(headers)) {
    lines.push(`${key}:${encodeURIComponent(String(value))}`);
  }
  if (bodyBytes.length > 0) lines.push(`len:${bodyBytes.length}`);

  const head = encoder.encode(lines.join('\n') + '\n\n');
  const frame = new Uint8Array(head.length + bodyBytes.length);
  frame.set(head, 0);
  frame.set(bodyBytes, head.length);
  return frame;
}

export function decodeFrames(bytes) {
  const frames = [];
  let pos = 0;
  while (pos < bytes.length) {
    const headEnd = indexOfBlankLine(bytes, pos);
    if (headEnd < 0) throw new Error('CHAT/1: incomplete frame header');

    const [command, ...lines] = decoder.decode(bytes.subarray(pos, headEnd)).split('\n');
    const headers = {};
    for (const line of lines) {
      const colon = line.indexOf(':');
      if (colon <= 0) throw new Error(`CHAT/1: bad header line "${line}"`);
      headers[line.slice(0, colon)] = decodeURIComponent(line.slice(colon + 1));
    }

    const length = Number(headers.len ?? 0);
    delete headers.len;
    const bodyStart = headEnd + 2;
    if (!Number.isInteger(length) || length < 0 || bodyStart + length > bytes.length) {
      throw new Error('CHAT/1: body is shorter than len');
    }
    const body = decoder.decode(bytes.subarray(bodyStart, bodyStart + length));
    frames.push({ command, headers, body });
    pos = bodyStart + length;
  }
  return frames;
}

function indexOfBlankLine(bytes, from) {
  for (let i = from; i + 1 < bytes.length; i++) {
    if (bytes[i] === NEWLINE && bytes[i + 1] === NEWLINE) return i;
  }
  return -1;
}

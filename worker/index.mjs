import {MAX_BODY, MAX_UPLOAD_AGE, FUTURE_SKEW, isHost, object, validSnapshot,
  hostStatus, dnsStatus} from "./schema.mjs";
import {statusStorage} from "./status-storage.mjs";

const TOKEN = /^[a-f0-9]{64}$/;
const encoder = new TextEncoder();
const challenge = encoder.encode("homelab-sentinel-auth-v1");
const isToken = x => typeof x === "string" && TOKEN.test(x);

function settings(env) {
  const tokens = JSON.parse(env.WRITE_TOKENS);
  if (!object(tokens) || !isToken(env.READ_TOKEN)) throw Error("Configuration");
  const entries = Object.entries(tokens);
  if (!entries.length || entries.length > 32 ||
      !entries.every(([host, token]) => isHost(host) && isToken(token)) ||
      new Set([env.READ_TOKEN, ...entries.map(([,token]) => token)]).size !== entries.length + 1)
    throw Error("Configuration");
  const writers = new Map(entries);
  const dns = JSON.parse(env.DNS_HOSTS ?? "[]");
  if (!Array.isArray(dns) || (dns.length !== 0 && dns.length < 2) ||
      new Set(dns).size !== dns.length || !dns.every(h => writers.has(h))) throw Error("Configuration");
  return {writers, dns, read: env.READ_TOKEN, storage: statusStorage(env)};
}

async function authorized(request, secret) {
  const header = request.headers.get("Authorization");
  if (!isToken(secret) || !header || !header.startsWith("Bearer ") ||
      !isToken(header.slice(7))) return false;
  // Verify a fixed-message HMAC using native WebCrypto rather than comparing secret strings.
  const key = value => crypto.subtle.importKey("raw", encoder.encode(value),
    {name: "HMAC", hash: "SHA-256"}, false, ["sign", "verify"]);
  const [candidate, expected] = await Promise.all([key(header.slice(7)), key(secret)]);
  return crypto.subtle.verify("HMAC", expected,
    await crypto.subtle.sign("HMAC", candidate, challenge), challenge);
}

function response(data, status, extra = {}) {
  const headers = {"Cache-Control": "private, no-store, max-age=0",
    "X-Content-Type-Options": "nosniff", ...extra};
  if (status === 204) return new Response(null, {status, headers});
  return Response.json(data, {status, headers});
}
const error = (code, status, extra) => response({error: code}, status, extra);
const unauthorized = () => error("unauthorized", 401, {"WWW-Authenticate": "Bearer"});

async function readBody(request) {
  const length = request.headers.get("Content-Length");
  if (length !== null && (!/^\d+$/.test(length) || Number(length) > MAX_BODY))
    return {error: 413};
  if (!request.body) return {error: 400};
  const reader = request.body.getReader();
  const chunks = [];
  let size = 0;
  try {
    while (true) {
      const {done, value} = await reader.read();
      if (done) break;
      size += value.byteLength;
      if (size > MAX_BODY) {
        await reader.cancel();
        return {error: 413};
      }
      chunks.push(value);
    }
    const all = new Uint8Array(size);
    let offset = 0;
    for (const chunk of chunks) { all.set(chunk, offset); offset += chunk.byteLength; }
    return {data: JSON.parse(new TextDecoder("utf-8", {fatal: true}).decode(all))};
  } catch {
    return {error: 400};
  } finally {
    reader.releaseLock();
  }
}

export async function handle(request, env, now = Math.floor(Date.now()/1000)) {
  try {
    const url = new URL(request.url);
    if (url.search) return error("not_found", 404);
    const match = /^\/v1\/status\/([A-Za-z0-9][A-Za-z0-9._-]{0,62})$/.exec(url.pathname);
    if (url.pathname !== "/v1/status" && !match) return error("not_found", 404);
    const method = match ? "POST" : "GET";
    if (request.method !== method) return error("method_not_allowed", 405, {"Allow": method});
    const config = settings(env);
    if (match) {
      const host = match[1];
      if (!await authorized(request, config.writers.get(host))) return unauthorized();
      if ((request.headers.get("Content-Type") || "").split(";")[0].trim().toLowerCase() !== "application/json")
        return error("unsupported_media_type", 415);
      const body = await readBody(request);
      if (body.error) return error(body.error === 413 ? "payload_too_large" : "invalid_json", body.error);
      const snapshot = body.data;
      if (!validSnapshot(snapshot, host)) return error("invalid_snapshot", 400);
      if (snapshot.generated_at > now + FUTURE_SKEW || now - snapshot.generated_at > MAX_UPLOAD_AGE)
        return error("snapshot_outside_time_window", 400);
      if (!await config.storage.store(host, snapshot, now))
        return error("snapshot_not_newer", 409);
      return response(null, 204);
    }
    if (!await authorized(request, config.read)) return unauthorized();
    const names = [...config.writers.keys()];
    const stored = await config.storage.load(names);
    const hosts = Object.fromEntries(names.map(host => [host, hostStatus(stored.get(host), host, now)]));
    return response({schema_version: 1, generated_at: now, hosts,
      dns: dnsStatus(hosts, config.dns)}, 200);
  } catch {
    return error("service_unavailable", 503);
  }
}

export default {fetch: (request, env) => handle(request, env)};

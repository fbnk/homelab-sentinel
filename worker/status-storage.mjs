import {MAX_BODY, validEnvelope} from "./schema.mjs";
import {d1Status} from "./d1-status.mjs";

const key = host => "sentinel:v1:" + host;

function decode(raw) {
  if (typeof raw !== "string" || raw.length > MAX_BODY + 256) return null;
  try { return JSON.parse(raw); } catch { return null; }
}

function kvStorage(kv, bulk) {
  if (!kv || typeof kv.get !== "function" || typeof kv.put !== "function")
    throw Error("Invalid KV configuration");
  return {
    async load(hosts) {
      if (bulk && hosts.length > 1) {
        const values = await kv.get(hosts.map(key));
        if (!(values instanceof Map)) throw Error("Invalid KV batch response");
        return new Map(hosts.map(host => [host, decode(values.get(key(host)))]));
      }
      return new Map(await Promise.all(hosts.map(async host => [host, decode(await kv.get(key(host)))])));
    },
    async store(host, snapshot, now) {
      const storageKey = key(host);
      const previous = decode(await kv.get(storageKey));
      if (validEnvelope(previous, host, now) && snapshot.generated_at <= previous.data.generated_at)
        return false;
      // KV remains eventually consistent, even with bulk reads. This is not a CAS.
      await kv.put(storageKey, JSON.stringify({received_at: now, data: snapshot}));
      return true;
    }
  };
}

export function statusStorage(env) {
  if ((env.STATUS_BACKEND ?? "kv") === "kv")
    return kvStorage(env.STATUS_KV, env.KV_BULK_READS === "true");
  if (env.STATUS_BACKEND === "d1") return d1Status(env.STATUS_D1, decode);
  throw Error("Unknown status backend");
}

// Test-only HTTPS bridge. Binds loopback; never uses real Cloudflare resources.
import https from "node:https";
import {readFileSync, writeFileSync} from "node:fs";
import {Readable} from "node:stream";
import {handle} from "./index.mjs";

const [configPath, certPath, keyPath, portPath] = process.argv.slice(2);
const config = JSON.parse(readFileSync(configPath, "utf8"));
const store = new Map();
const env = {...config, STATUS_KV: {
  get: async key => store.get(key) ?? null,
  put: async (key, value) => {store.set(key, value);}
}};
const server = https.createServer({cert: readFileSync(certPath), key: readFileSync(keyPath)},
  async (incoming, outgoing) => {
    try {
      const method = incoming.method;
      const request = new Request("https://127.0.0.1" + incoming.url, {
        method, headers: incoming.headers,
        ...(method === "GET" || method === "HEAD" ? {} :
          {body: Readable.toWeb(incoming), duplex: "half"})
      });
      const result = await handle(request, env);
      outgoing.writeHead(result.status, Object.fromEntries(result.headers));
      outgoing.end(Buffer.from(await result.arrayBuffer()));
    } catch {
      outgoing.writeHead(500);
      outgoing.end();
    }
  });
server.requestTimeout = 10000;
server.listen(0, "127.0.0.1", () => {
  writeFileSync(portPath, String(server.address().port), {mode: 0o600});
});

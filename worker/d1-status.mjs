// Experimental status backend. Host membership, request auth and snapshot validation
// remain in the public Worker, not statements or binding configuration.
export const WRITE = "INSERT INTO sentinel_status(host, generated_at, envelope) VALUES (?, ?, ?) "
  + "ON CONFLICT(host) DO UPDATE SET generated_at=excluded.generated_at, envelope=excluded.envelope "
  + "WHERE excluded.generated_at > sentinel_status.generated_at";

export function d1Status(db, decode) {
  if (!db || typeof db.prepare !== "function") throw Error("Invalid D1 configuration");
  return {
    async load(hosts) {
      const placeholders = hosts.map(() => "?").join(",");
      // No sessions / replica bookmarks: request the normal D1 primary path.
      const result = await db.prepare("SELECT host, envelope FROM sentinel_status WHERE host IN (" + placeholders + ")")
        .bind(...hosts).all();
      if (result?.success !== true || !Array.isArray(result.results)) throw Error("D1 read failed");
      return new Map(result.results.map(row => [row.host, decode(row.envelope)]));
    },
    async store(host, snapshot, now) {
      const result = await db.prepare(WRITE).bind(host, snapshot.generated_at,
        JSON.stringify({received_at: now, data: snapshot})).run();
      const changes = result?.meta?.changes;
      if (result?.success !== true || ![0, 1].includes(changes)) throw Error("D1 write failed");
      return changes === 1;
    }
  };
}

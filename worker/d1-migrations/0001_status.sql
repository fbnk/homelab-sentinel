-- Optional experiment. One ordered envelope per configured host.
CREATE TABLE sentinel_status (
  host TEXT PRIMARY KEY NOT NULL,
  generated_at INTEGER NOT NULL CHECK (generated_at > 0),
  envelope TEXT NOT NULL CHECK (
    json_valid(envelope)
    AND json_extract(envelope, '$.data.host') IS host
    AND json_extract(envelope, '$.data.generated_at') IS generated_at
  )
) STRICT, WITHOUT ROWID;

-- Private owner confirmation (1) and isolated synthetic rehearsal (2).
CREATE TABLE owen_position_confirmation (
  singleton INTEGER PRIMARY KEY CHECK(singleton IN (1,2)),
  version INTEGER NOT NULL,
  journal_revision INTEGER NOT NULL,
  confirmed_at INTEGER NOT NULL,
  positions TEXT NOT NULL
);

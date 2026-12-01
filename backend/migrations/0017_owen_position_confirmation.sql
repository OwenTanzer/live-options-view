-- Singleton private owner confirmation. Every read checks the current journal revision.
CREATE TABLE owen_position_confirmation (
  singleton INTEGER PRIMARY KEY CHECK(singleton = 1),
  version INTEGER NOT NULL,
  journal_revision INTEGER NOT NULL,
  confirmed_at INTEGER NOT NULL,
  positions TEXT NOT NULL
);

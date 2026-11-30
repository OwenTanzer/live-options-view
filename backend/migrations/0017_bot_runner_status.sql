-- One private, bounded snapshot per API deployment. Each runner cycle updates
-- at most one row regardless of the number of configured accounts.
CREATE TABLE IF NOT EXISTS bot_runner_status (
  id INTEGER PRIMARY KEY CHECK (id = 1),
  version INTEGER NOT NULL,
  accounts TEXT NOT NULL
);

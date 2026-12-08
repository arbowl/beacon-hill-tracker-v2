-- One random salt per UTC day for hashing visitors in the traffic log (tracker/traffic.py).
-- Each day's salt is deleted the next day, so a logged visitor hash can no longer be matched
-- to an address.
CREATE TABLE traffic_salts (
  day date PRIMARY KEY,
  salt bytea NOT NULL
);

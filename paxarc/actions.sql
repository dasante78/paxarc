CREATE TABLE action_config (id INTEGER PRIMARY KEY CHECK(id=1), secret BLOB NOT NULL, settings TEXT NOT NULL, last_time INTEGER NOT NULL);
CREATE TABLE approvals (ticket TEXT PRIMARY KEY, binding TEXT NOT NULL, expires INTEGER NOT NULL);
CREATE INDEX approval_expiry ON approvals(expires);
CREATE TABLE charges (receipt TEXT PRIMARY KEY, tenant TEXT NOT NULL, actor TEXT NOT NULL, expires INTEGER NOT NULL, records INTEGER, bytes INTEGER, tokens INTEGER, cost INTEGER, settled INTEGER NOT NULL);
CREATE INDEX charge_expiry ON charges(expires);
CREATE INDEX tenant_usage ON charges(tenant);
CREATE INDEX actor_usage ON charges(actor);
CREATE TABLE resources (receipt TEXT NOT NULL REFERENCES charges(receipt) ON DELETE CASCADE, resource TEXT NOT NULL, PRIMARY KEY(receipt,resource)) WITHOUT ROWID;

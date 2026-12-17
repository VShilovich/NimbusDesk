CREATE TABLE IF NOT EXISTS accounts (
    tenant_id text PRIMARY KEY, data jsonb NOT NULL
);
CREATE TABLE IF NOT EXISTS identities (
    user_id text PRIMARY KEY, tenant_id text REFERENCES accounts, role text NOT NULL
);
CREATE TABLE IF NOT EXISTS service_statuses (
    region text, service_id text, data jsonb NOT NULL, PRIMARY KEY (region, service_id)
);
CREATE TABLE IF NOT EXISTS tickets (
    ticket_id text PRIMARY KEY, user_id text REFERENCES identities,
    tenant_id text REFERENCES accounts, body jsonb NOT NULL,
    status text NOT NULL DEFAULT 'open', proposal_id uuid UNIQUE
);

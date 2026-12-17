CREATE TABLE IF NOT EXISTS dialogs (
    owner text, dialog text, PRIMARY KEY (owner, dialog)
);
ALTER TABLE dialogs ADD COLUMN IF NOT EXISTS context_after timestamptz;
CREATE TABLE IF NOT EXISTS agent_requests (
    request_id uuid PRIMARY KEY, owner text, dialog text,
    state text NOT NULL, config jsonb NOT NULL, trace jsonb NOT NULL DEFAULT '[]',
    started timestamptz NOT NULL DEFAULT now(), duration_ms float, first_text_ms float,
    FOREIGN KEY(owner,dialog) REFERENCES dialogs
);
ALTER TABLE agent_requests ADD COLUMN IF NOT EXISTS message_key text;
ALTER TABLE agent_requests ADD COLUMN IF NOT EXISTS message_digest text;
CREATE UNIQUE INDEX IF NOT EXISTS unique_message_key ON agent_requests(owner, message_key);
CREATE TABLE IF NOT EXISTS messages (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    owner text, dialog text, request_id uuid UNIQUE REFERENCES agent_requests,
    question text NOT NULL, answer text NOT NULL,
    FOREIGN KEY(owner,dialog) REFERENCES dialogs
);
CREATE INDEX IF NOT EXISTS by_dialog ON messages(owner,dialog,id DESC);
CREATE TABLE IF NOT EXISTS memory_facts (
    owner text, name text, value text, version integer NOT NULL,
    PRIMARY KEY(owner,name)
);
CREATE TABLE IF NOT EXISTS memory_index (
    owner text, name text, version integer NOT NULL, embedding vector(768) NOT NULL,
    PRIMARY KEY(owner,name), FOREIGN KEY(owner,name) REFERENCES memory_facts
);
CREATE TABLE IF NOT EXISTS proposals (
    id uuid PRIMARY KEY, owner text, dialog text, body jsonb NOT NULL,
    state text NOT NULL, confirmation_key text, ticket_id text,
    UNIQUE (owner, confirmation_key), FOREIGN KEY(owner,dialog) REFERENCES dialogs
);

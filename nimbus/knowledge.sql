CREATE TABLE IF NOT EXISTS knowledge_documents (
    document_id text PRIMARY KEY,
    version integer NOT NULL,
    title text NOT NULL,
    source_kind text NOT NULL,
    body text NOT NULL,
    model_revision text NOT NULL,
    UNIQUE (document_id, version)
);

CREATE TABLE IF NOT EXISTS knowledge_chunks (
    document_id text NOT NULL,
    version integer NOT NULL,
    chunk_id integer NOT NULL,
    start_char integer NOT NULL CHECK (start_char >= 0),
    end_char integer NOT NULL CHECK (end_char > start_char),
    embedding vector(768) NOT NULL,
    PRIMARY KEY (document_id, version, chunk_id),
    FOREIGN KEY (document_id, version)
        REFERENCES knowledge_documents (document_id, version) ON DELETE CASCADE
);

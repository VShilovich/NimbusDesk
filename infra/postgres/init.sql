\set ON_ERROR_STOP on
\getenv agent_password AGENT_DB_PASSWORD
\getenv domain_password DOMAIN_DB_PASSWORD

BEGIN;
CREATE EXTENSION IF NOT EXISTS vector;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;

CREATE ROLE nimbus_agent LOGIN PASSWORD :'agent_password';
CREATE ROLE nimbus_domain LOGIN PASSWORD :'domain_password';
CREATE SCHEMA agent AUTHORIZATION nimbus_agent;
CREATE SCHEMA domain AUTHORIZATION nimbus_domain;
ALTER ROLE nimbus_agent SET search_path = agent, public;
ALTER ROLE nimbus_domain SET search_path = domain, public;
COMMIT;

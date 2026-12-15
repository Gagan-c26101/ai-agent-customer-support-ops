-- Local development only. Production must provision a dedicated NOSUPERUSER,
-- NOBYPASSRLS application role and rotate credentials through a secret manager.
CREATE ROLE agentops_app
    LOGIN
    PASSWORD 'agentops_app_local_only'
    NOSUPERUSER
    NOCREATEDB
    NOCREATEROLE
    NOINHERIT
    NOBYPASSRLS;

GRANT CONNECT ON DATABASE agentops TO agentops_app;
GRANT USAGE ON SCHEMA public TO agentops_app;

-- Alembic runs as the database owner; grant the runtime role access to
-- subsequently created application tables and sequences.
ALTER DEFAULT PRIVILEGES FOR ROLE agentops IN SCHEMA public
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO agentops_app;
ALTER DEFAULT PRIVILEGES FOR ROLE agentops IN SCHEMA public
    GRANT USAGE, SELECT ON SEQUENCES TO agentops_app;

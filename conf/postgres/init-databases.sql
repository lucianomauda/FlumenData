-- Run by the postgres-init one-shot on EVERY `up`, as the superuser, over TCP.
-- Idempotent: creates what is missing and converges the rest. Passwords are read
-- from the environment with \getenv; they are never on a command line.

-- Keep passwords out of the server logs: never log statements, and never
-- include the statement text in an error report.
SET log_statement = 'none';
SET log_min_error_statement = 'panic';

-- Service passwords (compose requires them to be non-empty).
\getenv metastore_pw METASTORE_DB_PASSWORD
\getenv superset_pw SUPERSET_DB_PASSWORD
\getenv airflow_pw AIRFLOW_DB_PASSWORD
\getenv uc_pw UC_DB_PASSWORD

-- Fail (division by zero, ON_ERROR_STOP) if any password is empty. An unset
-- variable is a syntax error here, which also aborts.
SELECT 1 / (CASE WHEN length(:'metastore_pw') > 0
                  AND length(:'superset_pw') > 0
                  AND length(:'airflow_pw') > 0
                  AND length(:'uc_pw') > 0 THEN 1 ELSE 0 END) AS passwords_present;

-- The services: role name = database name. `unitycatalog` belongs to the proof of
-- concept of the `uc` profile (an empty database when it is not used).
CREATE TEMP TABLE svc (name text PRIMARY KEY, pw text NOT NULL);
INSERT INTO svc VALUES ('metastore',    :'metastore_pw'),
                       ('superset',     :'superset_pw'),
                       ('airflow',      :'airflow_pw'),
                       ('unitycatalog', :'uc_pw');

-- Create missing roles, then set every password (converges with .env).
SELECT format('CREATE ROLE %I LOGIN', name) FROM svc
 WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = svc.name) \gexec
SELECT format('ALTER ROLE %I WITH LOGIN PASSWORD %L', name, pw) FROM svc \gexec

-- Create missing databases, make sure each role owns its own.
SELECT format('CREATE DATABASE %I OWNER %I', name, name) FROM svc
 WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = svc.name) \gexec
SELECT format('ALTER DATABASE %I OWNER TO %I', name, name) FROM svc \gexec

-- Only the owner (and superusers) may connect to a service database.
SELECT format('REVOKE ALL ON DATABASE %I FROM PUBLIC', name) FROM svc \gexec
SELECT format('GRANT ALL ON DATABASE %I TO %I', name, name) FROM svc \gexec

-- Service roles must not wander into the maintenance databases either.
REVOKE CONNECT ON DATABASE postgres, template1 FROM PUBLIC;

\echo 'postgres-init: roles and databases are in place'

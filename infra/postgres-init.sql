-- Arcwell Health: one database and one owner role per service.
-- The postgres container runs this file once, when it makes a new data volume (/docker-entrypoint-initdb.d).
-- The services make their own tables at start. Idempotent, so it is safe to run again by hand.
SELECT 'CREATE ROLE arcwell_member LOGIN PASSWORD ''arcwell_member''' WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'arcwell_member')\gexec
SELECT 'CREATE DATABASE arcwell_member OWNER arcwell_member' WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'arcwell_member')\gexec
SELECT 'CREATE ROLE arcwell_network LOGIN PASSWORD ''arcwell_network''' WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'arcwell_network')\gexec
SELECT 'CREATE DATABASE arcwell_network OWNER arcwell_network' WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'arcwell_network')\gexec
SELECT 'CREATE ROLE arcwell_claims LOGIN PASSWORD ''arcwell_claims''' WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'arcwell_claims')\gexec
SELECT 'CREATE DATABASE arcwell_claims OWNER arcwell_claims' WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'arcwell_claims')\gexec
SELECT 'CREATE ROLE arcwell_payments LOGIN PASSWORD ''arcwell_payments''' WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'arcwell_payments')\gexec
SELECT 'CREATE DATABASE arcwell_payments OWNER arcwell_payments' WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'arcwell_payments')\gexec
REVOKE CONNECT ON DATABASE arcwell_member, arcwell_network, arcwell_claims, arcwell_payments FROM PUBLIC;

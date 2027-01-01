-- Create the Kamailio database and grant the shared demo user access.
--
-- The MySQL official image already created MYSQL_DATABASE (freeswitch) and
-- MYSQL_USER before running this script.  The Kamailio service uses the same
-- user (default: voip) but a separate schema, so both stacks are isolated.
--
-- If you change FS_DB_USER in .env you must update the grant below to match.

CREATE DATABASE IF NOT EXISTS kamailio
  CHARACTER SET utf8mb4
  COLLATE utf8mb4_unicode_ci;

GRANT ALL PRIVILEGES ON kamailio.* TO 'voip'@'%';
FLUSH PRIVILEGES;

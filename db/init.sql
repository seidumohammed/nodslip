-- Two database users and one database. Run once, as the superuser.
--
-- nodslip      owns the tables and runs migrations
-- nodslip_app  is what the website uses. It owns nothing, so it cannot
--              switch a protection off.
--
-- These passwords are for local development only.
CREATE ROLE nodslip LOGIN PASSWORD 'dev_nodslip'
    NOSUPERUSER CREATEDB NOCREATEROLE;
CREATE ROLE nodslip_app LOGIN PASSWORD 'dev_nodslip_app'
    NOSUPERUSER NOCREATEDB NOCREATEROLE;
CREATE DATABASE nodslip OWNER nodslip;

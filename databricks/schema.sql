CREATE SCHEMA IF NOT EXISTS charlestms;

CREATE TABLE IF NOT EXISTS charlestms.carriers (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name text NOT NULL CHECK (length(trim(name)) BETWEEN 1 AND 100)
);

CREATE TABLE IF NOT EXISTS charlestms.loads (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    reference text NOT NULL UNIQUE CHECK (length(trim(reference)) BETWEEN 1 AND 100),
    origin text NOT NULL CHECK (length(trim(origin)) BETWEEN 1 AND 100),
    destination text NOT NULL CHECK (length(trim(destination)) BETWEEN 1 AND 100),
    carrier_id bigint NOT NULL REFERENCES charlestms.carriers (id)
);

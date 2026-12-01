CREATE DATABASE auth;
CREATE DATABASE dados;

\c auth

CREATE TABLE usuarios (
    id SERIAL PRIMARY KEY,
    login TEXT UNIQUE NOT NULL,
    senha_hash TEXT NOT NULL,
    papel TEXT NOT NULL CHECK (papel IN ('cliente', 'administrador'))
);

\c dados

CREATE TABLE fotos (
    id SERIAL PRIMARY KEY,
    chave_s3 TEXT NOT NULL,
    capturada_em TIMESTAMPTZ NOT NULL,
    status TEXT NOT NULL DEFAULT 'pendente'
);

CREATE INDEX idx_fotos_capturada_em ON fotos (capturada_em);

CREATE TABLE deteccoes (
    id SERIAL PRIMARY KEY,
    foto_id INT NOT NULL REFERENCES fotos(id) ON DELETE CASCADE,
    classe TEXT NOT NULL,
    confianca REAL NOT NULL,
    texto_lido TEXT
);

CREATE INDEX idx_deteccoes_foto_id ON deteccoes (foto_id);


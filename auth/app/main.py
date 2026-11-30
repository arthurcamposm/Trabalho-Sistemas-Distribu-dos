from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
import logging
import os
import time
from typing import Literal

import bcrypt
import jwt
import psycopg
from fastapi import FastAPI, HTTPException, status
from pydantic import BaseModel, Field, field_validator

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("auth")

AUTH_DB_URL = os.environ.get("AUTH_DB_URL", "")
JWT_SECRET = os.environ.get("JWT_SECRET", "")
JWT_ALGORITHM = os.environ.get("JWT_ALGORITHM", "HS256")
JWT_EXPIRE_MINUTES = int(os.environ.get("JWT_EXPIRE_MINUTES", "480"))

MAX_BCRYPT_BYTES = 72
DB_RETRY_ATTEMPTS = 15
DB_RETRY_DELAY_SECONDS = 2.0


def _validate_config() -> None:
    """Garante que as variáveis obrigatórias de banco e JWT estão definidas."""
    if not AUTH_DB_URL:
        raise RuntimeError("Variável de ambiente AUTH_DB_URL não configurada.")
    if not JWT_SECRET:
        raise RuntimeError("Variável de ambiente JWT_SECRET não configurada.")


def wait_for_db(
    attempts: int = DB_RETRY_ATTEMPTS,
    delay: float = DB_RETRY_DELAY_SECONDS,
) -> None:
    """Aguarda o PostgreSQL aceitar conexões com retentativas na inicialização."""
    last_error: Exception | None = None
    for attempt in range(1, attempts + 1):
        try:
            with psycopg.connect(AUTH_DB_URL, connect_timeout=3) as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT 1;")
            logger.info("Conexão com o banco de dados 'auth' estabelecida na tentativa %d.", attempt)
            return
        except psycopg.Error as exc:
            last_error = exc
            logger.warning(
                "Banco 'auth' indisponível (tentativa %d/%d): %s",
                attempt,
                attempts,
                exc,
            )
            if attempt < attempts:
                time.sleep(delay)

    raise RuntimeError(
        f"Não foi possível conectar ao banco 'auth' após {attempts} tentativas."
    ) from last_error


@asynccontextmanager
async def lifespan(_: FastAPI):
    _validate_config()
    wait_for_db()
    yield


app = FastAPI(
    title="Serviço de Autenticação",
    description="Cadastro e autenticação JWT para o Sistema de Monitoramento Agrícola.",
    version="1.0.0",
    lifespan=lifespan,
)


class RegisterRequest(BaseModel):
    login: str = Field(..., min_length=3, max_length=100)
    senha: str = Field(..., min_length=4)
    papel: Literal["cliente", "administrador"]

    @field_validator("login")
    @classmethod
    def sanitize_login(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 3:
            raise ValueError("O login deve ter pelo menos 3 caracteres válidos.")
        return cleaned

    @field_validator("senha")
    @classmethod
    def validate_password_bytes(cls, value: str) -> str:
        if len(value.encode("utf-8")) > MAX_BCRYPT_BYTES:
            raise ValueError("A senha excede o limite de 72 bytes do bcrypt.")
        return value


class RegisterResponse(BaseModel):
    id: int
    login: str
    papel: str


class LoginRequest(BaseModel):
    login: str = Field(..., min_length=1)
    senha: str = Field(..., min_length=1)

    @field_validator("login")
    @classmethod
    def sanitize_login(cls, value: str) -> str:
        return value.strip()


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    papel: str


def _hash_password(password: str) -> str:
    hashed = bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt())
    return hashed.decode("utf-8")


def _verify_password(password: str, password_hash: str) -> bool:
    password_bytes = password.encode("utf-8")
    if len(password_bytes) > MAX_BCRYPT_BYTES:
        return False
    return bcrypt.checkpw(password_bytes, password_hash.encode("utf-8"))


def _create_access_token(user_id: int, login: str, papel: str) -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "sub": login,
        "uid": user_id,
        "papel": papel,
        "iat": now,
        "exp": now + timedelta(minutes=JWT_EXPIRE_MINUTES),
    }
    return jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALGORITHM)


@app.get("/health")
def health() -> dict[str, str]:
    """Verifica a saúde do serviço e a conectividade com o banco PostgreSQL."""
    try:
        with psycopg.connect(AUTH_DB_URL, connect_timeout=3) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1;")
        return {"status": "ok", "service": "auth", "database": "connected"}
    except psycopg.Error as exc:
        logger.error("Falha no healthcheck do banco 'auth': %s", exc)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Banco de dados indisponível.",
        ) from exc


@app.post(
    "/register",
    response_model=RegisterResponse,
    status_code=status.HTTP_201_CREATED,
)
def register(payload: RegisterRequest) -> RegisterResponse:
    """Registra um novo usuário com papel 'cliente' ou 'administrador'."""
    senha_hash = _hash_password(payload.senha)
    try:
        with psycopg.connect(AUTH_DB_URL) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO usuarios (login, senha_hash, papel)
                    VALUES (%s, %s, %s)
                    RETURNING id, login, papel;
                    """,
                    (payload.login, senha_hash, payload.papel),
                )
                row = cur.fetchone()
    except psycopg.errors.UniqueViolation as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Login já cadastrado.",
        ) from exc
    except psycopg.Error as exc:
        logger.error("Erro ao cadastrar usuário '%s': %s", payload.login, exc)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Erro ao acessar o banco de dados.",
        ) from exc

    return RegisterResponse(id=row[0], login=row[1], papel=row[2])


@app.post("/login", response_model=TokenResponse)
def login(payload: LoginRequest) -> TokenResponse:
    """Autentica um usuário e retorna um JWT assinado."""
    try:
        with psycopg.connect(AUTH_DB_URL) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT id, login, senha_hash, papel
                    FROM usuarios
                    WHERE login = %s;
                    """,
                    (payload.login,),
                )
                row = cur.fetchone()
    except psycopg.Error as exc:
        logger.error("Erro ao consultar usuário '%s': %s", payload.login, exc)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Erro ao acessar o banco de dados.",
        ) from exc

    if row is None or not _verify_password(payload.senha, row[2]):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Credenciais inválidas.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    token = _create_access_token(user_id=row[0], login=row[1], papel=row[3])
    return TokenResponse(access_token=token, papel=row[3])

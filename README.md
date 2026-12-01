# Sistema Distribuído de Monitoramento Agrícola

Repositório do trabalho de **Sistemas Distribuídos** — arquitetura em microsserviços conteinerizados (**Docker Compose**) para monitoramento de estufa/horticultura com controle de acesso via **JWT**, séries temporais no **InfluxDB 2**, armazenamento de imagens em **SeaweedFS (S3)** e processamento assíncrono de visão computacional (**YOLOv8 + Tesseract OCR**).

> Para detalhes completos das regras de negócio, EXIF/UTC e requisitos de avaliação, consulte o [CONTEXTO.md](./CONTEXTO.md).

---

## 1. Arquitetura e Isolamento de Rede

```text
[ Navegador / Bruno ]
         │
         ▼ (Porta 80 - Única porta pública em produção)
   [ Nginx Gateway ]
    ├── /            ──► Frontend estático (web/)
    ├── /api/auth/   ──► [ auth:8000 ]   ──► PostgreSQL 17 (banco: auth)
    └── /api/dados/  ──► [ dados:8000 ]  ──► PostgreSQL 17 (banco: dados)
                              │   │   │
                              │   │   └────► InfluxDB 2 OSS (influx-dev ou VPS Professor)
                              │   └────────► SeaweedFS S3 (:8333, bucket: fotos)
                              └────────────► [ visao:8000 ] (apenas rede interna)
```

- Todos os contêineres operam na rede bridge isolada `interna`.
- **Apenas o `nginx` (`80:80`)** expõe porta pública por padrão (`client_max_body_size 20M`).
- `postgres`, `seaweedfs`, `auth`, `dados` e `visao` **não expõem portas** para o host.
- `influx-dev` (`127.0.0.1:8086:8086`) só sobe quando o perfil `dev` é ativado (`--profile dev`).

---

## 2. Setup Rápido (Desenvolvimento Local)

### 2.1. Configurar variáveis de ambiente
```bash
cp .env.example .env
```
*(O arquivo `.env` já está no `.gitignore` e nunca deve ser commitado.)*

### 2.2. Subir todos os serviços (incluindo InfluxDB local de testes)
```bash
docker compose --profile dev up --build -d
docker compose ps
```
> **Nota:** Se a porta `80` do seu Linux já estiver ocupada por Apache, Nginx local ou outro container Docker, pare o serviço conflitante antes de subir (`sudo ss -tulpn | grep :80`).

### 2.3. Criar o bucket `fotos` no SeaweedFS (necessário na primeira vez)
```bash
echo "s3.bucket.create -name fotos" | docker compose exec -T seaweedfs weed shell
echo "s3.bucket.list" | docker compose exec -T seaweedfs weed shell
```

### 2.4. Testar os healthchecks pelo Gateway
```bash
curl -i http://localhost/api/auth/health
curl -i http://localhost/api/dados/health
```

---

## 3. Contrato do Microsserviço `auth` (Para integração com `dados`, `web` e `bruno`)

Todas as chamadas externas passam pelo Nginx com o prefixo `/api/auth/`:

| Método e Rota Externa | Rota Interna (`auth:8000`) | Descrição |
| :--- | :--- | :--- |
| `GET /api/auth/health` | `GET /health` | Verifica saúde da API e conexão com o banco `auth` (`200` ou `503`). |
| `POST /api/auth/register` | `POST /register` | Cadastra usuário (`201 Created`, `409 Conflict` se login já existir). |
| `POST /api/auth/login` | `POST /login` | Valida credenciais e emite o token JWT (`200 OK` ou `401 Unauthorized`). |

### Exemplos de Requisição

**Cadastro (`POST /api/auth/register`):**
```bash
curl -X POST http://localhost/api/auth/register \
  -H "Content-Type: application/json" \
  -d '{"login": "admin1", "senha": "senha123", "papel": "administrador"}'
```
*(Valores aceitos para `papel`: `"cliente"` ou `"administrador"`.)*

**Login (`POST /api/auth/login`):**
```bash
curl -X POST http://localhost/api/auth/login \
  -H "Content-Type: application/json" \
  -d '{"login": "admin1", "senha": "senha123"}'
```

**Resposta do Login:**
```json
{
  "access_token": "<TOKEN_JWT>",
  "token_type": "bearer",
  "papel": "administrador"
}
```

### Formato do Payload JWT (Validação no serviço `dados`)
- **Algoritmo:** `HS256`
- **Segredo:** variável de ambiente `JWT_SECRET` (já injetada em `dados` via `env_file: .env`)
- **Header esperado nas requisições autenticadas:** `Authorization: Bearer <access_token>`
- **Claims assinados no token:**
  ```json
  {
    "sub": "admin1",
    "uid": 1,
    "papel": "administrador",
    "iat": 1796076000,
    "exp": 1796104800
  }
  ```

---

## 4. Referência Rápida da Infraestrutura Interna

Para o desenvolvimento dos serviços `dados` e `visao`:

- **PostgreSQL (`postgres:5432`):**
  - `AUTH_DB_URL`: banco `auth` -> tabela `usuarios`
  - `DADOS_DB_URL`: banco `dados` -> tabelas `fotos` e `deteccoes` (esquema em [`postgres/init.sql`](./postgres/init.sql))
  - *Importante:* mantenha retentativa (*retry*) na conexão inicial com o banco (veja exemplo em [`auth/app/main.py`](./auth/app/main.py)).
- **SeaweedFS S3 (`http://seaweedfs:8333`, bucket `fotos`):**
  - Upload (`administrador`): usar `S3_WRITE_KEY` e `S3_WRITE_SECRET` (permissão exclusiva `Write:fotos`).
  - Consulta/Download (`cliente`/`administrador`): usar `S3_READ_KEY` e `S3_READ_SECRET` (permissões `Read:fotos` e `List:fotos`).
- **InfluxDB 2:**
  - Parametrizado por `INFLUX_URL`, `INFLUX_ORG`, `INFLUX_BUCKET` e `INFLUX_TOKEN`.
- **Serviço `visao`:**
  - Acessível internamente pelo serviço `dados` em `http://visao:8000` (sem rota externa no Nginx).

---

## 5. Transição para Avaliação (InfluxDB Real na VPS do Professor)

Na demonstração/avaliação oficial, o sistema **não deve subir o `influx-dev`** e deve apontar para a instância real do InfluxDB fornecida pelo professor:

1. Edite o arquivo `.env` local atualizando:
   ```env
   INFLUX_URL=http://<IP_OU_DOMINIO_VPS>:8086
   INFLUX_ORG=<ORG_DO_PROFESSOR>
   INFLUX_BUCKET=horticultura
   INFLUX_TOKEN=<TOKEN_SOMENTE_LEITURA>
   ```
   *(Recomendado também definir senhas/segredos fortes em `POSTGRES_PASSWORD` e `JWT_SECRET`.)*

2. Derrube o ambiente de desenvolvimento e suba **sem `--profile dev`**:
   ```bash
   docker compose --profile dev down
   docker compose up --build -d
   ```

3. Caso o volume `swdata` tenha sido recriado do zero, recrie o bucket `fotos`:
   ```bash
   echo "s3.bucket.create -name fotos" | docker compose exec -T seaweedfs weed shell
   ```

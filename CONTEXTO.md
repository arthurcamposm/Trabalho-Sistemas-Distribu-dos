# Contexto Técnico: Sistema Distribuído de Monitoramento Agrícola

Este documento consolida todos os requisitos oficiais, decisões arquiteturais, contratos de dados e correções técnicas do trabalho de **Sistemas Distribuídos**. Ele serve como referência única para toda a equipe e para assistentes de desenvolvimento no workspace.

---

## 1. Objetivo e Prazos
* **Domínio:** Sistema distribuído de monitoramento voltado para agricultura (estufa/horticultura), executado integralmente em contêineres **Docker**.
* **Avaliação Final:** **08/12/2026** (com possibilidade de apresentação antecipada avisando o professor com 3 dias de antecedência para reunir a banca).
* **Critério Principal de Avaliação:** Arquitetura distribuída, isolamento de rede, controle de acesso por papel e integração funcional entre os microsserviços usando **dados reais** do sensor na demonstração final (nunca simulados).

---

## 2. Perfis de Usuário e Controle de Acesso
A autenticação é baseada em **JWT** com senhas armazenadas em hash (`bcrypt`) e separação estrita de permissões:

| Perfil (`papel`) | Permissões | Restrições |
| :--- | :--- | :--- |
| **`cliente`** | Consulta leituras do sensor, fotos do período e detecções (objetos e textos lidos). | Não pode enviar fotos nem alterar dados no servidor (recebe `HTTP 403`). |
| **`administrador`** | Tudo que o cliente faz + envio de fotos originais em JPEG para o sistema. | Representa os próprios integrantes do grupo. |

---

## 3. Arquitetura e Componentes do Sistema

Toda a stack dos microsserviços é unificada em **Python 3.12 (FastAPI)**, orquestrada via **Docker Compose** atrás de um proxy reverso **Nginx**.

```text
[ Navegador / Bruno ]
         │
         ▼ (Porta 80 - Única entrada pública)
   [ Nginx Gateway ]
    ├── /            ──► Arquivos estáticos (web/index.html, web/app.js)
    ├── /api/auth/   ──► [ auth (FastAPI) ]   ──► PostgreSQL (banco: auth)
    └── /api/dados/  ──► [ dados (FastAPI) ]  ──► PostgreSQL (banco: dados)
                              │   │   │
                              │   │   └────────► InfluxDB 2 OSS (VPS Professor - Somente Leitura)
                              │   └────────────► SeaweedFS S3 (Escrita: admin / Leitura: cliente)
                              └────────────────► [ visao (FastAPI - Interno) ]
                                                      └── YOLOv8 (COCO) + Tesseract OCR (por)
```

### Detalhamento das Peças
1. **Nginx (`nginx:stable`):** Proxy reverso na porta `80` (`client_max_body_size 20M`). Única porta exposta externamente na avaliação. O serviço `visao`, bancos e storage permanecem isolados na rede interna do Docker.
2. **Microsserviço `auth` (Python/FastAPI):** Cadastro e login (`POST /login`) emitindo JWT com `sub`, `papel` (`cliente` ou `administrador`) e `exp`.
3. **Microsserviço `dados` (Python/FastAPI):**
   * Valida o JWT em todas as rotas.
   * **Upload (`administrador`):** Recebe foto **JPEG original**, extrai data/hora dos metadados EXIF, converte o fuso para **UTC**, grava o arquivo no SeaweedFS usando a credencial de **escrita**, registra no PostgreSQL e dispara o processamento assíncrono em segundo plano (`BackgroundTasks`) para o serviço `visao`.
   * **Consulta (`cliente` e `administrador`):** Recebe data/período, busca fotos e resultados já processados no PostgreSQL, consulta as leituras correspondentes no InfluxDB e entrega os arquivos de imagem utilizando a credencial de **leitura** do SeaweedFS.
4. **Microsserviço `visao` (Python/FastAPI):**
   * Serviço interno (sem rota externa no Nginx).
   * Roda o modelo pré-treinado **YOLOv8** (`yolov8n.pt`, conjunto COCO) filtrando exclusivamente três classes:
     * `41`: `cup` (copo)
     * `58`: `potted plant` (vaso com planta)
     * `75`: `vase` (vaso)
   * **Regra de Pipeline:** O **Tesseract OCR** (`lang="por"`) é executado **apenas** quando o YOLOv8 detecta pelo menos um desses três objetos, recortando a região detectada para leitura do texto escrito no objeto.
   * O processamento ocorre **uma única vez** após o upload; os resultados ficam salvos no PostgreSQL para consultas rápidas.
5. **PostgreSQL 17 (`postgres:17`):** Dois bancos isolados na mesma instância (`auth` e `dados`).
6. **SeaweedFS (`chrislusf/seaweedfs:latest`):** Armazenamento S3 local em contêiner para o bucket `fotos`, com duas identidades separadas em `seaweedfs/s3.json` (uma exclusiva de escrita e outra de leitura/listagem).
7. **InfluxDB 2 OSS:**
   * **Desenvolvimento:** Contêiner local `influx-dev` ativado apenas com `--profile dev`.
   * **Avaliação:** Instância na VPS do professor (acesso de saída, somente leitura), parametrizada integralmente via `.env`.

---

## 4. Contratos de Dados e Esquemas

### 4.1. InfluxDB 2 OSS (Sensores da Estufa)
* **Bucket:** `horticultura` (configurável via `INFLUX_BUCKET` no `.env`)
* **Measurement:** `measurements`
* **Frequência:** 1 leitura a cada 10 minutos (timestamps em **UTC**)
* **Campos:**
  * `temperature`: temperatura em graus Celsius ($^{\circ}\text{C}$)
  * `humidity`: umidade relativa do ar em porcentagem ($\%$)
  * `pressure`: pressão atmosférica em pascals ($\text{Pa}$)
  * `rssi`: intensidade do sinal do sensor

### 4.2. PostgreSQL (`postgres/init.sql`)
* **Banco `auth`:**
  * `usuarios (id SERIAL PRIMARY KEY, login TEXT UNIQUE NOT NULL, senha_hash TEXT NOT NULL, papel TEXT NOT NULL CHECK (papel IN ('cliente', 'administrador')))`
* **Banco `dados`:**
  * `fotos (id SERIAL PRIMARY KEY, chave_s3 TEXT NOT NULL, capturada_em TIMESTAMPTZ NOT NULL, status TEXT NOT NULL DEFAULT 'pendente')` — com índice em `capturada_em`.
  * `deteccoes (id SERIAL PRIMARY KEY, foto_id INT NOT NULL REFERENCES fotos(id), classe TEXT NOT NULL, confianca REAL NOT NULL, texto_lido TEXT)`

---

## 5. Regras Críticas e Correções Técnicas

1. **Metadados EXIF e Fuso Horário:**
   * Usar **apenas arquivos JPEG originais da câmera** (prints, PNG ou fotos enviadas como imagem comum pelo WhatsApp perdem o EXIF).
   * Ler a tag `DateTimeOriginal` (`36867`) no formato `"%Y:%m:%d %H:%M:%S"`, aplicar o fuso `America/Sao_Paulo` e converter explicitamente para **UTC** antes de salvar no PostgreSQL e cruzar com o InfluxDB (evitando defasagem de 3 horas).
2. **Correções de Sintaxe do Roteiro Base:**
   * `docker-compose.yml`: usar `env_file: .env`, `-s3.config=/etc/seaweedfs/s3.json` e `docker compose --profile dev up -d`.
   * `seaweedfs/s3.json`: JSON estrito sem vírgula final na lista e ação `"Read:fotos"` sem espaço.
   * `visao/Dockerfile`: instalar `tesseract-ocr`, `tesseract-ocr-por`, `libgl1` (número `1`) e `libglib2.0-0`, pré-baixando `yolov8n.pt` no build.
   * **Resiliência de Inicialização:** `depends_on` no Docker Compose não aguarda o PostgreSQL ficar pronto para conexões; os serviços `auth` e `dados` devem implementar retentativa (*retry*) na conexão inicial.
3. **Variáveis de Ambiente (`.env`):**
   * Nunca versionar o arquivo `.env` no Git; manter apenas `.env.example` no repositório.

---

## 6. Estrutura de Diretórios do Repositório

```text
monitoramento-agricola/
├── docker-compose.yml
├── .env                  # Ignorado pelo Git
├── .env.example          # Modelo versionado
├── .gitignore
├── CONTEXTO.md           # Este documento de referência
├── nginx/
│   └── nginx.conf
├── postgres/
│   └── init.sql
├── seaweedfs/
│   └── s3.json
├── auth/
│   ├── Dockerfile
│   ├── requirements.txt
│   └── app/
│       └── main.py
├── dados/
│   ├── Dockerfile
│   ├── requirements.txt
│   └── app/
│       └── main.py
├── visao/
│   ├── Dockerfile
│   ├── requirements.txt
│   └── app/
│       └── main.py
├── web/
│   ├── index.html
│   └── app.js
└── bruno/                # Coleção de testes de endpoints
```

---

## 7. Checklist de Entrega e Demonstração
* [ ] Receber do professor: URL da VPS do InfluxDB, organização, bucket e token de leitura.
* [ ] Validar com o professor se a versão do `tesseract-ocr` do pacote Debian (`apt-get`) é aceita.
* [ ] Testar todo o fluxo no **Bruno** (login, acesso sem token, `cliente` bloqueado no upload com `403`, foto sem EXIF retornando `422` e consulta por período).
* [ ] Capturar fotos reais em JPEG original de copos, vasos e vasos com planta contendo textos legíveis em português.
* [ ] Subir o sistema sem `--profile dev` apontando para o InfluxDB real da VPS e ensaiar a demonstração em um segundo computador antes de **08/12/2026**.
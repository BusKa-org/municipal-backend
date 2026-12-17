# Buska Backend

API Flask para gerenciamento de rotas e viagens de transporte escolar.

## Setup Local

### Pré-requisitos
- Python 3.12+
- Docker + Docker Compose
- Ansible (para automação)

### Opção 1: Setup Automatizado (Recomendado)

```bash
# Clone o repositório e entre no diretório
git clone https://github.com/BusKa-org/municipal-backend.git
cd municipal-backend

# O Makefile lê o .env: crie antes de qualquer `make`
cp .env.example .env

# Setup completo (venv + dependências + banco) e sobe o servidor
chmod +x setup.sh
./setup.sh

# Para reinicializar o banco de dados
./setup.sh -e clean_database=true
```

A API estará disponível em: **http://localhost:5000/docs**

---

### Opção 2: Setup Manual

```bash
# 1. Criar ambiente virtual
python3 -m venv .venv
source .venv/bin/activate
cp .env.example .env   # o Makefile lê o .env

# 2. Instalar dependências (baixa antes o wheel do buska-core da versão em
#    .buska-core-version para vendor/; precisa de `gh auth login` uma vez)
make install

# 3. Subir o banco e aplicar as migrações
make db-create

# 4. Popular banco de dados
make seed

# 5. Rodar servidor
make run
```

A API estará em: **http://localhost:5000** | Swagger: **http://localhost:5000/docs**

#### Verificar Instalação

```bash
# Verificar dependências
pip list | grep -E "python-json-logger"

# Verificar security headers
curl -I http://localhost:5000/v1/auth/login | grep -E "X-Content-Type|X-Frame|X-XSS|X-Request-ID"
```

---

## Comandos Disponíveis

### Desenvolvimento Local

```bash
make install        # Instalar dependências
make run            # Subir o banco e rodar o servidor (porta 5000)
make scheduler      # Rodar os jobs em outro processo (como em produção)
make db-create      # Subir o banco e aplicar as migrações
make seed           # Popular o banco (seed.py)
make db-reset       # Apagar o banco e recriar pelas migrações
make db-shell       # Conectar ao banco via psql
make docs-openapi   # Regenerar docs/openapi.json
make help           # Lista completa
```

### Testes

```bash
make test               # Suíte completa
make test-unit          # Só testes unitários
make test-integration   # Só testes de integração (precisa do Postgres)
make db-test-create     # Criar o banco buska_test num volume já existente
```

Os testes de integração rodam contra o banco `buska_test`, separado do
`buska_db` de desenvolvimento. O `database/init.sql` cria os dois, e o Postgres
só executa esse script quando o volume é criado do zero. Se o seu volume é
anterior à criação do `buska_test`, os testes falham na conexão. Rode
`make db-test-create` para criar o banco que falta sem perder os dados de
desenvolvimento. O alvo é idempotente e pode ser rodado sempre.

### Docker (Produção)

```bash
make docker-build   # Buildar imagem
make docker-up      # Subir containers (porta 5000)
make docker-down    # Parar containers
make docker-logs    # Ver logs em tempo real
make docker-clean   # Limpar tudo (volumes + imagens)
```

## Convidar alunos por CSV

`scripts/convidar_csv.py` lê um CSV e cria os convites pela API (`POST /v1/convites/`, lotes de até 500). O e-mail com link e PIN sai pelo job de envio.

```bash
export BUSKA_API_URL=http://localhost:5000
export BUSKA_EMAIL=gestor@exemplo.test
export BUSKA_SENHA=...        # fica só no ambiente, nunca em arquivo
uv run python scripts/convidar_csv.py scripts/exemplo_convites.csv --dry-run   # só valida
uv run python scripts/convidar_csv.py scripts/exemplo_convites.csv             # cria os convites
```

Colunas: `nome` e `email` (obrigatórias), `telefone`, `instituicao` (nome) e `rota` (nome). O resultado sai por linha: CRIADO, RENOVADO, PULADO ou INVALIDO. Veja `scripts/exemplo_convites.csv`.

## 📁 Estrutura do Projeto

```
municipal-backend/
├── app/                    # Código da aplicação
│   ├── api/
│   │   ├── controllers/    # Endpoints (namespaces flask-restx)
│   │   └── contracts/      # Modelos do Swagger (api.model)
│   ├── core/
│   │   ├── authz.py        # Checagens de papel e prefeitura
│   │   ├── config.py       # Configurações
│   │   └── sessao_cookie.py # Sessão do site por cookie httpOnly
│   ├── models/             # Modelos SQLAlchemy
│   ├── schemas/            # Validação e serialização (marshmallow)
│   ├── services/           # Serviços de negócio
│   └── tasks/              # Jobs do scheduler
├── database/               # Scripts SQL
│   ├── init.sql            # Schema e extensões
│   └── populate.sql        # Dados iniciais
├── docs/                   # Documentação
│   ├── openapi.json        # Spec gerada (make docs-openapi)
│   └── adr/                # Decisões de arquitetura
├── infra/
│   ├── database.yml        # Docker Compose (dev)
│   └── terraform/          # Infraestrutura (OpenStack)
├── ansible/                # Playbooks de automação
│   ├── setup-dev.yml       # Setup local
│   ├── run-docker.yml      # Deploy Docker
│   └── deploy-prod.yml     # Deploy OpenStack
├── tests/                  # Testes automatizados
├── Dockerfile              # Build de produção
├── docker-compose.prod.yml # Orquestração (prod)
├── Makefile                # Automação de comandos
├── setup.sh                # Setup automatizado
└── pyproject.toml          # Dependências Python
```

## Variáveis de Ambiente

Copie o `.env.example` para `.env.prod` e configure:

```bash
# Database
DB_USER=buska_user
DB_PASSWORD=senha_segura_aqui
DB_NAME=buska_db

# API
API_PORT=5000
FLASK_ENV=production
JWT_SECRET_KEY=chave_jwt_longa_e_aleatoria
JWT_EXPIRES_HOURS=2

# Site (obrigatório em produção: links dos e-mails)
FRONTEND_URL=https://app.exemplo.com
CORS_ORIGINS=https://app.exemplo.com

# E-mail
MAIL_SERVER=smtp.exemplo.com
MAIL_USERNAME=...
MAIL_PASSWORD=...
```

Rate limit (`RATELIMIT_*`), convites (`INVITE_SEND_BATCH_SIZE`) e duração padrão
de viagem (`VIAGEM_DURACAO_PADRAO_MINUTOS`, 60 min, usada na rota sem
`duracao_estimada_minutos` para saber quando motorista e ônibus ficam livres): veja o
`.env.example` e o [`docs/api_contracts.md`](docs/api_contracts.md).

## 📚 Documentação

### Documentação da API
A documentação completa e interativa da API está disponível em:
- **Swagger UI**: http://localhost:5000/docs
- **OpenAPI JSON**: http://localhost:5000/openapi.json (cópia versionada em [`docs/openapi.json`](docs/openapi.json))

Principais endpoints:
- `POST /v1/auth/login` - Autenticar
- `POST /v1/alunos/signup` - Cadastro de aluno
- `GET /v1/rotas` - Listar rotas
- `GET /v1/viagens` - Listar viagens
- `GET /v1/users/me` - Dados do usuário autenticado

## 🔒 Segurança

O backend implementa múltiplas camadas de segurança:

### Autenticação & Autorização
- **JWT** com expiração configurável (padrão: 2 horas)
- **RBAC** (Role-Based Access Control): ALUNO, MOTORISTA, GESTOR
- **Isolamento por Prefeitura** (tenant isolation)

### Proteções Implementadas
- ✅ **Security Headers**: CSP, XSS Protection, HSTS, etc.
- ✅ **Audit Logging**: Registro de todas operações sensíveis
- ✅ **Request ID Tracking**: Rastreamento de requisições

## 🚢 Deployment

### OpenStack (Terraform + Ansible)

```bash
cd infra/terraform
terraform init
terraform plan
terraform apply

# Depois, deploy via Ansible
ansible-playbook ansible/deploy-prod.yml
```

### Docker Local

```bash
make docker-build   # gera a imagem buska-backend:latest
# o docker-compose.prod.yml usa ${API_IMAGE}: ponha API_IMAGE=buska-backend:latest no .env.prod
make docker-up
```

Containers iniciados:
- `buska_api` - Flask API com Gunicorn (porta 5000)
- `buska_scheduler` - Jobs em segundo plano (mesma imagem, `RUN_SCHEDULER=true`)
- `buska_db_prod` - PostgreSQL + PostGIS (porta 5432)

## 🐛 Troubleshooting

### Erro: Import errors para utilitários novos
```bash
# Reinstalar dependências (o buska-core vem do wheel em vendor/)
make install-dev
```

### Logs não estão em formato legível
```bash
# Adicionar DEBUG=true no .env
echo "DEBUG=true" >> .env

# Limpar cache e reiniciar
find . -type d -name "__pycache__" -exec rm -r {} +
make run
```

### Type checking errors (mypy)
```bash
# Rodar com configurações menos estritas
mypy app --no-strict-optional --ignore-missing-imports
```

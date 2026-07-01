# 🏛️ Stratura Agent — Agente de Governança de Pendências

Sistema de gestão de execução via linguagem natural. Transforma comunicação narrativa em execução estruturada e rastreável.

## 🚀 Início Rápido

### 1. Instalar dependências

```bash
pip install -r requirements.txt
```

### 2. Configurar (opcional — para usar IA com Gemini)

Copie o arquivo de exemplo e adicione sua chave:

```bash
copy .env.example .env
```

Edite o `.env` e adicione sua chave do Google Gemini (gratuita):
- Acesse: https://aistudio.google.com/apikey
- Gere uma API key
- Cole em `GEMINI_API_KEY=`

> **Nota:** O sistema funciona sem a chave Gemini, usando o motor de regex como fallback. Porém, o Gemini melhora significativamente a extração de pendências.

### 3. Iniciar o servidor

```bash
uvicorn app.main:app --reload
```

### 4. Acessar

- **Dashboard:** http://localhost:8000
- **API Docs:** http://localhost:8000/docs

## 📋 Como Usar

### Chat do Agente
Cole mensagens em linguagem natural no chat do dashboard. O agente irá:
- ✅ Extrair pendências automaticamente
- ✅ Validar prazos (rejeita "agosto", "em breve", etc.)
- ✅ Cobrar dados faltantes
- ✅ Detectar duplicidades

### Comandos Rápidos
| Comando | Ação |
|---|---|
| `RESUMO` | Resumo executivo |
| `MINHAS` | Pendências do autor |
| `DETALHAR \| PEN-001` | Detalhes da pendência |
| `UPDATE \| ID: PEN-001 \| status: em andamento \| atualização: texto` | Atualizar pendência |
| `PRAZO PEN-001: 15/06` | Definir prazo |
| `PROXIMO_PASSO PEN-001: ação` | Definir próximo passo |

## 🏗️ Arquitetura

```
stratura-agent/
├── app/
│   ├── main.py          # FastAPI app + rotas
│   ├── config.py        # Configurações
│   ├── database.py      # SQLAlchemy setup
│   ├── models.py        # Tabelas SQLite
│   ├── schemas.py       # Pydantic DTOs
│   ├── services.py      # Lógica de negócio
│   ├── nlp_engine.py    # Motor Gemini
│   ├── nlp_fallback.py  # Fallback regex
│   ├── governance.py    # Regras de governança
│   └── scheduler.py     # APScheduler
├── dashboard/
│   ├── index.html       # Layout
│   ├── index.css        # Design system
│   └── app.js           # Interatividade
├── requirements.txt
├── .env.example
└── README.md
```

## 👥 Responsáveis Cadastrados
- Carlos (Diretoria)
- Thiago (Diretoria)
- Ivaldo (Diretoria)
- Neto (Diretoria)
- Nikola (Conselho)

## 📌 Regras de Governança
1. Toda pendência tem **dono único**
2. Toda pendência tem **prazo validado** (dd/mm)
3. Toda pendência tem **próximo passo**
4. Pendência vencida muda para **"Em risco"**
5. Histórico **nunca pode ser apagado**

"""
Configurações centrais do Stratura Agent.
Carrega variáveis de ambiente e define constantes do sistema.
"""

import os
from pathlib import Path
from dotenv import load_dotenv

# Localiza a raiz do projeto (pasta pai de /app) e carrega o arquivo .env
BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")  # Lê variáveis como GEMINI_API_KEY, MS_CLIENT_ID, etc.


# ─── API Keys ────────────────────────────────────────────────────────────────

# Chave de acesso ao Google Gemini — usada pelo nlp_engine.py e email_processor.py
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")

# ─── Microsoft Graph ─────────────────────────────────────────────────────────

# Credenciais do aplicativo Azure registrado para acessar o Outlook via API
MS_CLIENT_ID     = os.getenv("MS_CLIENT_ID", "")      # ID do aplicativo no Azure
MS_TENANT_ID     = os.getenv("MS_TENANT_ID", "")      # ID do tenant (empresa) no Azure
MS_CLIENT_SECRET = os.getenv("MS_CLIENT_SECRET", "")  # Senha do aplicativo (não o ID do segredo!)
MS_MAILBOX       = os.getenv("MS_MAILBOX", "")        # Caixa de email a ser lida (ex: conselho@stratura.com.br)

# ─── Banco de Dados ──────────────────────────────────────────────────────────

# URL de conexão com o banco — por padrão usa SQLite local (arquivo stratura.db)
DATABASE_URL = os.getenv("DATABASE_URL", f"sqlite:///{BASE_DIR / 'stratura.db'}")

# ─── Servidor ────────────────────────────────────────────────────────────────

# Endereço e porta onde o servidor FastAPI será iniciado
HOST = os.getenv("HOST", "127.0.0.1")  # 127.0.0.1 = só acesso local
PORT = int(os.getenv("PORT", "8000"))   # Porta padrão: 8000

# ─── Responsáveis Iniciais ───────────────────────────────────────────────────

# Lista de pessoas cadastradas no sistema como responsáveis de pendências.
# Esses dados são inseridos automaticamente no banco ao iniciar o servidor.
RESPONSAVEIS_INICIAIS = [
    {"nome": "Carlos", "cargo": "Diretoria"},
    {"nome": "Thiago", "cargo": "Diretoria"},
    {"nome": "Ivaldo", "cargo": "Diretoria"},
    {"nome": "Neto",   "cargo": "Diretoria"},
    {"nome": "Nikola", "cargo": "Conselho"},
]

# ─── Status Permitidos ───────────────────────────────────────────────────────

# Constantes para os status do Kanban — evita typos no código
STATUS_NOVA      = "nova_pendencia"      # Card acabou de ser criado, ainda sem validação
STATUS_VALIDADA  = "validada_atribuida"  # Tem responsável, prazo e próximo passo definidos
STATUS_ANDAMENTO = "em_andamento"        # Trabalho em execução
STATUS_AGUARDANDO = "aguardando_terceiro" # Bloqueado esperando ação de terceiro
STATUS_RISCO     = "em_risco_atrasada"   # Prazo vencido ou situação crítica
STATUS_CONCLUIDA = "concluida"           # Entrega realizada
STATUS_CANCELADA = "cancelada"           # Cancelado — mantido no banco por auditoria

# Lista completa de status válidos — usada para validação nos models e endpoints
STATUS_PERMITIDOS = [
    STATUS_NOVA,
    STATUS_VALIDADA,
    STATUS_ANDAMENTO,
    STATUS_AGUARDANDO,
    STATUS_RISCO,
    STATUS_CONCLUIDA,
    STATUS_CANCELADA,
]

# Labels legíveis para exibição na interface — mapeamento interno → texto humano
STATUS_LABELS = {
    STATUS_NOVA:       "Nova pendência",
    STATUS_VALIDADA:   "Validada / atribuída",
    STATUS_ANDAMENTO:  "Em andamento",
    STATUS_AGUARDANDO: "Aguardando terceiro",
    STATUS_RISCO:      "Em risco / atrasada",
    STATUS_CONCLUIDA:  "Concluída",
    STATUS_CANCELADA:  "Cancelada",
}

# ─── Prioridades ──────────────────────────────────────────────────────────────

# Níveis de prioridade em ordem crescente de urgência
PRIORIDADES = ["baixa", "media", "alta", "critica"]

# ─── Riscos ───────────────────────────────────────────────────────────────────

# Nível de risco associado à pendência
RISCOS = ["baixo", "medio", "alto"]

# ─── Origens ──────────────────────────────────────────────────────────────────

# De onde veio a demanda que gerou a pendência
ORIGENS = ["conselho", "diretoria"]

# ─── Prazos Vagos (rejeitados automaticamente) ───────────────────────────────

# Textos que parecem prazos mas são vagos demais para serem aceitos.
# O sistema exige datas no formato dd/mm ou dd/mm/yyyy.
PRAZOS_VAGOS = [
    "em breve",
    "em breve.",
    "semana que vem",
    "próxima semana",
    "mês que vem",
    "próximo mês",
    # Nomes de meses sem dia — não são prazos válidos
    "janeiro", "fevereiro", "março", "abril", "maio", "junho",
    "julho", "agosto", "setembro", "outubro", "novembro", "dezembro",
    "jan", "fev", "mar", "abr", "mai", "jun",
    "jul", "ago", "set", "out", "nov", "dez",
    # Expressões informais que não indicam data real
    "em andamento",
    "a definir",
    "tbd",
    "asap",
    "urgente",
    "logo",
    "depois",
]

# ─── Scheduler ────────────────────────────────────────────────────────────────

# A cada quantas horas o sistema verifica pendências com prazo vencido
SCHEDULER_CHECK_INTERVAL_HOURS = 6

# ─── NLP ──────────────────────────────────────────────────────────────────────

# Limiar de similaridade para considerar duas pendências como duplicadas (0.0 a 1.0)
SIMILARIDADE_DUPLICIDADE_THRESHOLD = 0.70

# Modelo do Gemini utilizado — gemini-2.5-flash = mais rápido e econômico
GEMINI_MODEL = "gemini-2.5-flash"

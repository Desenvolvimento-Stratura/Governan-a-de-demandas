"""
Configuração do banco de dados SQLite via SQLAlchemy.
Gerencia conexão, sessões e criação de tabelas.
"""

from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker, declarative_base

from app.config import DATABASE_URL

# ─── Engine ───────────────────────────────────────────────────────────────────

# Cria o motor de banco de dados usando a URL configurada no .env.
# check_same_thread=False é necessário para SQLite funcionar com FastAPI (múltiplas threads).
engine = create_engine(
    DATABASE_URL,
    connect_args={"check_same_thread": False},
    echo=False,  # echo=True imprimiria todo SQL executado — útil para debug
)


# Habilita o suporte a foreign keys no SQLite.
# Por padrão o SQLite ignora restrições de chave estrangeira — este hook força a ativação.
@event.listens_for(engine, "connect")
def set_sqlite_pragma(dbapi_connection, connection_record):
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")  # Garante integridade referencial
    cursor.close()


# ─── Session ──────────────────────────────────────────────────────────────────

# Fábrica de sessões — cada request FastAPI recebe sua própria sessão de banco.
# autocommit=False: as alterações só são salvas quando chamamos db.commit() explicitamente.
# autoflush=False: não envia SQL automaticamente antes de cada query.
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

# ─── Base ─────────────────────────────────────────────────────────────────────

# Classe base que todos os models herdam — registra as tabelas para o SQLAlchemy
Base = declarative_base()


# ─── Dependency para FastAPI ──────────────────────────────────────────────────

def get_db():
    """
    Gera uma sessão de banco por request HTTP e garante que ela seja fechada.
    Usado como dependência nos endpoints: db: Session = Depends(get_db)
    """
    db = SessionLocal()
    try:
        yield db  # Entrega a sessão para o endpoint
    finally:
        db.close()  # Sempre fecha a sessão ao final, mesmo se der erro


# ─── Criação de Tabelas ──────────────────────────────────────────────────────

def criar_tabelas():
    """
    Cria todas as tabelas definidas nos models se ainda não existirem.
    Chamado uma vez ao iniciar o servidor (no lifespan do main.py).
    """
    from app import models  # noqa: F401 — importa para que os models sejam registrados na Base
    Base.metadata.create_all(bind=engine)  # Cria as tabelas no banco

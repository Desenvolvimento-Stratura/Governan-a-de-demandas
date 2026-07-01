"""
Modelos SQLAlchemy — Tabelas do banco de dados.
Pendências, Histórico e Responsáveis.
"""

from datetime import datetime, date

from sqlalchemy import (
    Column, String, Text, Boolean, Date, DateTime,
    Integer, ForeignKey, Enum
)
from sqlalchemy.orm import relationship

from app.database import Base
from app.config import STATUS_PERMITIDOS, PRIORIDADES, RISCOS, ORIGENS


class Pendencia(Base):
    """
    Modelo principal — representa um card de pendência (estilo Trello).
    Toda pendência precisa de: responsável + prazo + próximo passo.
    """
    __tablename__ = "pendencias"

    id = Column(String(10), primary_key=True, index=True)  # PEN-001
    titulo = Column(String(200), nullable=False)
    descricao = Column(Text, nullable=False)
    responsavel = Column(String(100), nullable=False)
    tema = Column(String(100), nullable=False)
    prioridade = Column(
        Enum(*PRIORIDADES, name="prioridade_enum"),
        nullable=False,
        default="media"
    )
    prazo = Column(Date, nullable=True)  # Nullable porque pode estar incompleta
    prazo_texto_original = Column(String(100), nullable=True)  # Guarda o texto original
    status = Column(
        Enum(*STATUS_PERMITIDOS, name="status_enum"),
        nullable=False,
        default="nova_pendencia"
    )
    dependencias = Column(Text, nullable=True)  # JSON com IDs
    proximo_passo = Column(Text, nullable=True)  # Nullable porque pode estar incompleta
    data_criacao = Column(DateTime, nullable=False, default=datetime.now)
    ultima_atualizacao = Column(
        DateTime,
        nullable=False,
        default=datetime.now,
        onupdate=datetime.now,
    )

    # Campos opcionais
    origem = Column(
        Enum(*ORIGENS, name="origem_enum"),
        nullable=True
    )
    impacto_financeiro = Column(Text, nullable=True)
    risco = Column(
        Enum(*RISCOS, name="risco_enum"),
        nullable=True
    )
    precisa_decisao_conselho = Column(Boolean, nullable=True, default=False)

    # Controle de completude
    completa = Column(Boolean, nullable=False, default=False)
    campos_faltantes = Column(Text, nullable=True)  # JSON com campos que faltam

    # Relacionamento
    historico = relationship(
        "Historico",
        back_populates="pendencia",
        order_by="Historico.data",
        cascade="all, delete-orphan",
    )

    def __repr__(self):
        return f"<Pendencia {self.id}: {self.titulo} [{self.status}]>"

    def to_dict(self):
        """Converte para dicionário (para histórico)."""
        return {
            "id": self.id,
            "titulo": self.titulo,
            "descricao": self.descricao,
            "responsavel": self.responsavel,
            "tema": self.tema,
            "prioridade": self.prioridade,
            "prazo": self.prazo.isoformat() if self.prazo else None,
            "status": self.status,
            "proximo_passo": self.proximo_passo,
            "completa": self.completa,
        }


class Historico(Base):
    """
    Registro imutável de eventos.
    Nunca pode ser apagado — regra de governança.
    """
    __tablename__ = "historico"

    id = Column(Integer, primary_key=True, autoincrement=True)
    pendencia_id = Column(
        String(10),
        ForeignKey("pendencias.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    tipo_evento = Column(
        String(50),
        nullable=False,
    )  # criacao, atualizacao, status, comentario, cobranca, validacao
    descricao = Column(Text, nullable=False)
    autor = Column(String(100), nullable=True, default="sistema")
    data = Column(DateTime, nullable=False, default=datetime.now)
    dados_anteriores = Column(Text, nullable=True)  # JSON
    dados_novos = Column(Text, nullable=True)  # JSON

    # Relacionamento
    pendencia = relationship("Pendencia", back_populates="historico")

    def __repr__(self):
        return f"<Historico {self.pendencia_id}: {self.tipo_evento} em {self.data}>"


class EmailProcessado(Base):
    """
    Registro de emails já processados pelo agente.
    Evita reprocessar o mesmo email em execuções futuras.
    """
    __tablename__ = "emails_processados"

    id = Column(Integer, primary_key=True, autoincrement=True)
    email_id = Column(String(500), nullable=False, unique=True, index=True)
    assunto = Column(String(300), nullable=True)
    remetente = Column(String(200), nullable=True)
    data_email = Column(String(50), nullable=True)
    data_processamento = Column(DateTime, nullable=False, default=datetime.now)
    cards_atualizados = Column(Text, nullable=True)  # JSON com IDs dos cards

    def __repr__(self):
        return f"<EmailProcessado {self.email_id[:30]}>"


class Responsavel(Base):
    """
    Cadastro de responsáveis válidos.
    Apenas pessoas cadastradas podem ser atribuídas a pendências.
    """
    __tablename__ = "responsaveis"

    id = Column(Integer, primary_key=True, autoincrement=True)
    nome = Column(String(100), nullable=False, unique=True)
    cargo = Column(String(100), nullable=True)
    telefone_whatsapp = Column(String(20), nullable=True)
    ativo = Column(Boolean, nullable=False, default=True)

    def __repr__(self):
        return f"<Responsavel {self.nome} ({self.cargo})>"

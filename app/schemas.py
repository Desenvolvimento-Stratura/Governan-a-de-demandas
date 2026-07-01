"""
Pydantic schemas — DTOs para validação de request/response.
"""

from datetime import date, datetime
from typing import Optional
from pydantic import BaseModel, Field


# ─── Mensagem de Entrada ─────────────────────────────────────────────────────

class MensagemInput(BaseModel):
    """Mensagem em linguagem natural para ser processada pelo agente."""
    texto: str = Field(..., min_length=1, description="Texto da mensagem")
    autor: Optional[str] = Field(None, description="Nome do autor da mensagem")


# ─── Pendência ────────────────────────────────────────────────────────────────

class PendenciaBase(BaseModel):
    titulo: str
    descricao: str
    responsavel: str
    tema: str
    prioridade: str = "media"
    proximo_passo: Optional[str] = None
    origem: Optional[str] = None
    impacto_financeiro: Optional[str] = None
    risco: Optional[str] = None
    precisa_decisao_conselho: Optional[bool] = False
    dependencias: Optional[str] = None


class PendenciaCreate(PendenciaBase):
    prazo: Optional[date] = None
    prazo_texto_original: Optional[str] = None


class PendenciaUpdate(BaseModel):
    """Atualização parcial — todos os campos são opcionais."""
    titulo: Optional[str] = None
    descricao: Optional[str] = None
    responsavel: Optional[str] = None
    tema: Optional[str] = None
    prioridade: Optional[str] = None
    prazo: Optional[date] = None
    status: Optional[str] = None
    proximo_passo: Optional[str] = None
    origem: Optional[str] = None
    impacto_financeiro: Optional[str] = None
    risco: Optional[str] = None
    precisa_decisao_conselho: Optional[bool] = None
    dependencias: Optional[str] = None


class CompletarPendencia(BaseModel):
    """Fornece dados faltantes para completar uma pendência."""
    prazo: Optional[str] = Field(None, description="Prazo no formato dd/mm ou dd/mm/yyyy")
    proximo_passo: Optional[str] = Field(None, description="Próxima ação objetiva")
    responsavel: Optional[str] = None


class HistoricoResponse(BaseModel):
    id: int
    pendencia_id: str
    tipo_evento: str
    descricao: str
    autor: Optional[str] = None
    data: datetime
    dados_anteriores: Optional[str] = None
    dados_novos: Optional[str] = None

    class Config:
        from_attributes = True


class PendenciaResponse(BaseModel):
    id: str
    titulo: str
    descricao: str
    responsavel: str
    tema: str
    prioridade: str
    prazo: Optional[date] = None
    prazo_texto_original: Optional[str] = None
    status: str
    dependencias: Optional[str] = None
    proximo_passo: Optional[str] = None
    data_criacao: datetime
    ultima_atualizacao: datetime
    origem: Optional[str] = None
    impacto_financeiro: Optional[str] = None
    risco: Optional[str] = None
    precisa_decisao_conselho: Optional[bool] = None
    completa: bool
    campos_faltantes: Optional[str] = None
    historico: list[HistoricoResponse] = []

    class Config:
        from_attributes = True


# ─── Resumo Executivo ─────────────────────────────────────────────────────────

class ResumoResponse(BaseModel):
    total_abertas: int
    total_criticas: int
    total_atrasadas: int
    total_concluidas: int
    total_incompletas: int
    por_status: dict[str, int]
    por_responsavel: dict[str, int]
    por_tema: dict[str, int]


# ─── Resposta do Agente ───────────────────────────────────────────────────────

class ItemProcessado(BaseModel):
    """Um item extraído da mensagem."""
    tipo: str  # pendencia, atualizacao, contexto, consulta
    titulo: Optional[str] = None
    pendencia_id: Optional[str] = None
    status_resultado: str  # criada, atualizada, incompleta, contexto, ignorada
    mensagem: str
    campos_faltantes: list[str] = []


class RespostaAgente(BaseModel):
    """Resposta completa do agente após processar uma mensagem."""
    sucesso: bool
    mensagem_resumo: str
    itens_processados: list[ItemProcessado] = []
    pendencias_criadas: int = 0
    pendencias_atualizadas: int = 0
    contextos_salvos: int = 0
    pendencias_incompletas: int = 0
    mensagem_formatada: str = ""  # Mensagem formatada para exibir no chat


# ─── Responsável ──────────────────────────────────────────────────────────────

class ResponsavelResponse(BaseModel):
    id: int
    nome: str
    cargo: Optional[str] = None
    ativo: bool

    class Config:
        from_attributes = True

"""
Stratura Agent — FastAPI Application.
Agente de Governança de Pendências.
"""

import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, Depends, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.config import (
    STATUS_PERMITIDOS, STATUS_LABELS, STATUS_CONCLUIDA, STATUS_CANCELADA,
    RESPONSAVEIS_INICIAIS,
)
from app.database import get_db, criar_tabelas, SessionLocal
from app.models import Pendencia, Historico, Responsavel
from app.schemas import (
    MensagemInput, RespostaAgente, PendenciaResponse,
    PendenciaUpdate, CompletarPendencia, ResumoResponse,
    ResponsavelResponse,
)
from app.services import processar_mensagem_completa, gerar_resumo
from app.governance import (
    atualizar_pendencia, completar_pendencia,
    validar_prazo, registrar_historico,
    verificar_prazos_vencidos,
)
from app.scheduler import iniciar_scheduler, parar_scheduler

# ─── Logging ──────────────────────────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger(__name__)


# ─── Lifespan ─────────────────────────────────────────────────────────────────

@asynccontextmanager
async def lifespan(app: FastAPI):
    """Startup e shutdown do app."""
    logger.info("🚀 Iniciando Stratura Agent...")

    # Criar tabelas
    criar_tabelas()
    logger.info("💾 Banco de dados inicializado")

    # Popular responsáveis iniciais
    db = SessionLocal()
    try:
        for resp_data in RESPONSAVEIS_INICIAIS:
            existente = db.query(Responsavel).filter(
                Responsavel.nome == resp_data["nome"]
            ).first()
            if not existente:
                db.add(Responsavel(
                    nome=resp_data["nome"],
                    cargo=resp_data["cargo"],
                    ativo=True,
                ))
        db.commit()
        logger.info(f"👥 Responsáveis cadastrados: {', '.join(r['nome'] for r in RESPONSAVEIS_INICIAIS)}")
    finally:
        db.close()

    # Iniciar scheduler
    iniciar_scheduler()

    # Verificar prazos imediatamente
    db = SessionLocal()
    try:
        verificar_prazos_vencidos(db)
    finally:
        db.close()

    yield

    # Shutdown
    parar_scheduler()
    logger.info("🛑 Stratura Agent encerrado")


# ─── App ──────────────────────────────────────────────────────────────────────

app = FastAPI(
    title="Stratura Agent",
    description="Agente de Governança de Pendências — Gestão de execução via linguagem natural",
    version="1.0.0",
    lifespan=lifespan,
)

# CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Dashboard estático
DASHBOARD_DIR = Path(__file__).resolve().parent.parent / "dashboard"
if DASHBOARD_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(DASHBOARD_DIR)), name="static")


# ─── Rotas: Dashboard ────────────────────────────────────────────────────────

@app.get("/", include_in_schema=False)
async def dashboard():
    """Serve o dashboard."""
    index_path = DASHBOARD_DIR / "index.html"
    if index_path.exists():
        return FileResponse(str(index_path))
    return {"message": "Dashboard não encontrado. Verifique a pasta /dashboard"}


# ─── Rotas: Core ──────────────────────────────────────────────────────────────

@app.post("/api/processar-mensagem", response_model=RespostaAgente)
async def processar_mensagem_endpoint(
    mensagem: MensagemInput,
    db: Session = Depends(get_db),
):
    """
    🧠 CORE: Processa mensagem em linguagem natural.
    Extrai pendências, atualizações e contextos automaticamente.
    """
    resultado = await processar_mensagem_completa(
        db=db,
        texto=mensagem.texto,
        autor=mensagem.autor,
    )
    return resultado


# ─── Rotas: Pendências ───────────────────────────────────────────────────────

@app.get("/api/pendencias", response_model=list[PendenciaResponse])
async def listar_pendencias(
    status: Optional[str] = Query(None, description="Filtrar por status"),
    responsavel: Optional[str] = Query(None, description="Filtrar por responsável"),
    tema: Optional[str] = Query(None, description="Filtrar por tema"),
    completa: Optional[bool] = Query(None, description="Filtrar por completude"),
    db: Session = Depends(get_db),
):
    """Lista todas as pendências com filtros opcionais."""
    query = db.query(Pendencia)

    if status:
        query = query.filter(Pendencia.status == status)
    if responsavel:
        query = query.filter(Pendencia.responsavel.ilike(f"%{responsavel}%"))
    if tema:
        query = query.filter(Pendencia.tema.ilike(f"%{tema}%"))
    if completa is not None:
        query = query.filter(Pendencia.completa == completa)

    pendencias = query.order_by(Pendencia.data_criacao.desc()).all()
    return pendencias


@app.get("/api/pendencias/atrasadas", response_model=list[PendenciaResponse])
async def listar_atrasadas(db: Session = Depends(get_db)):
    """Lista pendências em risco ou atrasadas."""
    from app.config import STATUS_RISCO
    pendencias = (
        db.query(Pendencia)
        .filter(Pendencia.status == STATUS_RISCO)
        .order_by(Pendencia.prazo)
        .all()
    )
    return pendencias


@app.get("/api/pendencias/{pendencia_id}", response_model=PendenciaResponse)
async def detalhar_pendencia(
    pendencia_id: str,
    db: Session = Depends(get_db),
):
    """Detalha uma pendência com histórico completo."""
    pendencia = db.query(Pendencia).filter(Pendencia.id == pendencia_id).first()
    if not pendencia:
        raise HTTPException(status_code=404, detail=f"Pendência {pendencia_id} não encontrada")
    return pendencia


@app.put("/api/pendencias/{pendencia_id}", response_model=PendenciaResponse)
async def atualizar_pendencia_endpoint(
    pendencia_id: str,
    dados: PendenciaUpdate,
    db: Session = Depends(get_db),
):
    """Atualiza campos de uma pendência."""
    atualizacoes = dados.model_dump(exclude_unset=True, exclude_none=True)
    if not atualizacoes:
        raise HTTPException(status_code=400, detail="Nenhum campo para atualizar")

    pendencia = atualizar_pendencia(db, pendencia_id, atualizacoes)
    if not pendencia:
        raise HTTPException(status_code=404, detail=f"Pendência {pendencia_id} não encontrada")

    return pendencia


@app.post("/api/pendencias/{pendencia_id}/completar")
async def completar_pendencia_endpoint(
    pendencia_id: str,
    dados: CompletarPendencia,
    db: Session = Depends(get_db),
):
    """Fornece dados faltantes para completar uma pendência."""
    pendencia, mensagem = completar_pendencia(
        db=db,
        pendencia_id=pendencia_id,
        prazo_texto=dados.prazo,
        proximo_passo=dados.proximo_passo,
        responsavel=dados.responsavel,
    )

    if not pendencia:
        raise HTTPException(status_code=404, detail=mensagem)

    return {
        "pendencia_id": pendencia.id,
        "completa": pendencia.completa,
        "mensagem": mensagem,
        "status": pendencia.status,
    }


@app.delete("/api/pendencias/{pendencia_id}/cancelar")
async def cancelar_pendencia(
    pendencia_id: str,
    db: Session = Depends(get_db),
):
    """Cancela uma pendência (não apaga — muda status)."""
    pendencia = db.query(Pendencia).filter(Pendencia.id == pendencia_id).first()
    if not pendencia:
        raise HTTPException(status_code=404, detail=f"Pendência {pendencia_id} não encontrada")

    dados_antes = pendencia.to_dict()
    pendencia.status = STATUS_CANCELADA

    registrar_historico(
        db=db,
        pendencia_id=pendencia_id,
        tipo_evento="status",
        descricao="Pendência cancelada",
        dados_anteriores=dados_antes,
        dados_novos=pendencia.to_dict(),
    )
    db.commit()

    return {"mensagem": f"Pendência {pendencia_id} cancelada", "status": STATUS_CANCELADA}


# ─── Rotas: Resumo ───────────────────────────────────────────────────────────

@app.get("/api/resumo", response_model=ResumoResponse)
async def resumo_executivo(db: Session = Depends(get_db)):
    """Retorna resumo executivo das pendências."""
    return gerar_resumo(db)


# ─── Rotas: Responsáveis ─────────────────────────────────────────────────────

@app.get("/api/responsaveis", response_model=list[ResponsavelResponse])
async def listar_responsaveis(db: Session = Depends(get_db)):
    """Lista responsáveis cadastrados."""
    return db.query(Responsavel).filter(Responsavel.ativo == True).all()


# ─── Rotas: Status ───────────────────────────────────────────────────────────

@app.get("/api/status-permitidos")
async def listar_status():
    """Lista status permitidos com labels."""
    return STATUS_LABELS


# ─── Rotas: Processar Emails ─────────────────────────────────────────────────

@app.post("/api/processar-emails")
async def processar_emails_endpoint(
    data_inicio: str = Query(..., description="Data início dd/mm/yyyy"),
    data_fim: str = Query(..., description="Data fim dd/mm/yyyy"),
    db: Session = Depends(get_db),
):
    """Busca emails da caixa do conselho e atualiza os cards via Gemini."""
    from app.email_processor import processar_emails_com_gemini
    resultado = await processar_emails_com_gemini(db, data_inicio, data_fim)
    return resultado


# ─── Rotas: Verificação Manual de Prazos ──────────────────────────────────────

@app.post("/api/verificar-prazos")
async def verificar_prazos_manual(db: Session = Depends(get_db)):
    """Executa verificação manual de prazos vencidos."""
    alteradas = verificar_prazos_vencidos(db)
    return {
        "verificadas": True,
        "alteradas": len(alteradas),
        "pendencias": [p.id for p in alteradas],
    }

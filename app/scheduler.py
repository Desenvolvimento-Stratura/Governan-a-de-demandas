"""
Scheduler — Agendamento de tarefas periódicas em background.
Executa a verificação de prazos vencidos a cada 6 horas automaticamente,
sem precisar de intervenção manual.
"""

import logging
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.interval import IntervalTrigger

from app.config import SCHEDULER_CHECK_INTERVAL_HOURS
from app.database import SessionLocal

logger = logging.getLogger(__name__)

# Instância do scheduler que roda em background (thread separada do FastAPI)
scheduler = BackgroundScheduler()


def job_verificar_prazos():
    """
    Job periódico executado pelo scheduler.
    Abre uma sessão de banco, verifica prazos vencidos e fecha a sessão.
    Chamado automaticamente a cada SCHEDULER_CHECK_INTERVAL_HOURS (6h).
    """
    from app.governance import verificar_prazos_vencidos  # Import aqui evita import circular

    logger.info("⏰ Executando verificação de prazos...")
    db = SessionLocal()  # Abre nova sessão — o scheduler não usa o get_db() do FastAPI
    try:
        alteradas = verificar_prazos_vencidos(db)
        if alteradas:
            logger.warning(
                f"⚠️ {len(alteradas)} pendência(s) marcada(s) como 'Em risco / atrasada': "
                + ", ".join([p.id for p in alteradas])
            )
        else:
            logger.info("✅ Nenhuma pendência vencida encontrada")
    except Exception as e:
        logger.error(f"❌ Erro na verificação de prazos: {e}", exc_info=True)
    finally:
        db.close()  # Sempre fecha a sessão, mesmo se der erro


def iniciar_scheduler():
    """
    Registra o job de verificação de prazos e inicia o scheduler.
    Chamado uma vez no startup do servidor (lifespan do main.py).
    """
    if not scheduler.running:
        scheduler.add_job(
            job_verificar_prazos,                                         # Função a executar
            trigger=IntervalTrigger(hours=SCHEDULER_CHECK_INTERVAL_HOURS), # A cada 6 horas
            id="verificar_prazos",                                         # ID único do job
            name="Verificar prazos vencidos",                              # Nome legível
            replace_existing=True,                                         # Substitui se já existir
        )
        scheduler.start()
        logger.info(
            f"⏰ Scheduler iniciado — verificação de prazos a cada "
            f"{SCHEDULER_CHECK_INTERVAL_HOURS} horas"
        )


def parar_scheduler():
    """
    Para o scheduler de forma limpa.
    Chamado no shutdown do servidor (lifespan do main.py).
    """
    if scheduler.running:
        scheduler.shutdown()
        logger.info("⏰ Scheduler parado")

"""
Serviço de orquestração — conecta NLP, Governança e Banco.
Ponto central de processamento de mensagens.
"""

import json
import logging
from datetime import date, datetime
from difflib import SequenceMatcher
from typing import Optional

from sqlalchemy.orm import Session

from app.config import (
    STATUS_NOVA, STATUS_VALIDADA, STATUS_ANDAMENTO,
    STATUS_AGUARDANDO, STATUS_RISCO, STATUS_CONCLUIDA, STATUS_CANCELADA,
    STATUS_LABELS,
)
from app.models import Pendencia, Historico, Responsavel
from app.schemas import (
    MensagemInput, RespostaAgente, ItemProcessado,
    ResumoResponse, PendenciaResponse,
)
from app.nlp_engine import processar_mensagem
from app.governance import (
    criar_pendencia, atualizar_pendencia, completar_pendencia,
    verificar_duplicidade, validar_prazo, registrar_historico,
    gerar_mensagem_solicitacao,
)

logger = logging.getLogger(__name__)


# ─── Processar Mensagem Completa ──────────────────────────────────────────────

async def processar_mensagem_completa(
    db: Session,
    texto: str,
    autor: Optional[str] = None,
) -> RespostaAgente:
    """
    Pipeline completo: Mensagem → NLP → Governança → Banco → Resposta.
    """
    try:
        # 1. Buscar pendências ativas para dar contexto ao NLP
        pendencias_db = db.query(Pendencia).filter(
            Pendencia.status.notin_([STATUS_CONCLUIDA, STATUS_CANCELADA])
        ).order_by(Pendencia.data_criacao.desc()).all()

        pendencias_ativas = [
            {
                "id": p.id,
                "titulo": p.titulo,
                "responsavel": p.responsavel or "",
                "tema": p.tema or "",
                "status": p.status,
                "prazo": p.prazo.strftime("%d/%m/%Y") if p.prazo else None,
            }
            for p in pendencias_db
        ]

        # 2. Processar com NLP passando contexto das pendências abertas
        resultado_nlp = await processar_mensagem(texto, autor, pendencias_ativas)
        itens_nlp = resultado_nlp.get("itens", [])

        if not itens_nlp:
            return RespostaAgente(
                sucesso=True,
                mensagem_resumo="Nenhum item identificado na mensagem.",
                mensagem_formatada="📝 Mensagem recebida, mas nenhuma pendência, atualização ou consulta foi identificada.",
            )

        # 3. Processar cada item
        itens_processados = []
        pendencias_criadas = 0
        pendencias_atualizadas = 0
        contextos_salvos = 0
        pendencias_incompletas = 0

        for item in itens_nlp:
            tipo = item.get("tipo", "contexto")

            if tipo == "consulta":
                resultado = _processar_consulta(db, item, autor)
                itens_processados.append(resultado)

            elif tipo == "pendencia":
                resultado = _processar_nova_pendencia(db, item, autor)
                itens_processados.append(resultado)
                if resultado.status_resultado == "criada":
                    pendencias_criadas += 1
                elif resultado.status_resultado == "incompleta":
                    pendencias_criadas += 1
                    pendencias_incompletas += 1
                elif resultado.status_resultado == "duplicada":
                    pendencias_atualizadas += 1

            elif tipo == "atualizacao":
                resultado = _processar_atualizacao(db, item, autor)
                itens_processados.append(resultado)
                if resultado.status_resultado in ("atualizada", "completada"):
                    pendencias_atualizadas += 1

            elif tipo == "contexto":
                resultado = _processar_contexto(db, item, autor)
                itens_processados.append(resultado)
                contextos_salvos += 1

        # 4. Gerar resposta formatada
        mensagem_formatada = _formatar_resposta(
            itens_processados,
            pendencias_criadas,
            pendencias_atualizadas,
            contextos_salvos,
            pendencias_incompletas,
        )

        return RespostaAgente(
            sucesso=True,
            mensagem_resumo=f"{pendencias_criadas} pendências criadas, {pendencias_atualizadas} atualizadas, {contextos_salvos} contextos salvos",
            itens_processados=itens_processados,
            pendencias_criadas=pendencias_criadas,
            pendencias_atualizadas=pendencias_atualizadas,
            contextos_salvos=contextos_salvos,
            pendencias_incompletas=pendencias_incompletas,
            mensagem_formatada=mensagem_formatada,
        )

    except Exception as e:
        logger.error(f"❌ Erro ao processar mensagem: {e}", exc_info=True)
        return RespostaAgente(
            sucesso=False,
            mensagem_resumo=f"Erro ao processar mensagem: {str(e)}",
            mensagem_formatada=f"❌ Erro interno ao processar a mensagem. Tente novamente.\nDetalhes: {str(e)}",
        )


# ─── Processar Nova Pendência ─────────────────────────────────────────────────

def _processar_nova_pendencia(
    db: Session,
    item: dict,
    autor: Optional[str],
) -> ItemProcessado:
    """Processa um item classificado como nova pendência."""

    titulo = item.get("titulo", "Sem título")
    descricao = item.get("descricao", "")
    responsavel = item.get("responsavel", autor)
    tema = item.get("tema", "Geral")
    prioridade = item.get("prioridade", "media")
    proximo_passo = item.get("proximo_passo")
    impacto = item.get("impacto_financeiro")
    risco = item.get("risco")
    precisa_conselho = item.get("precisa_decisao_conselho", False)

    # Validar prazo
    prazo_texto = item.get("prazo")
    prazo_valido = item.get("prazo_valido", False)
    prazo_date = None

    if prazo_texto and prazo_valido:
        prazo_date, prazo_valido, msg = validar_prazo(prazo_texto)

    # Verificar duplicidade
    pendencia_similar = verificar_duplicidade(titulo, responsavel, tema, db)
    if pendencia_similar:
        # Registrar como atualização da existente
        registrar_historico(
            db=db,
            pendencia_id=pendencia_similar.id,
            tipo_evento="atualizacao",
            descricao=f"Nova menção identificada (possível duplicidade): {descricao[:200]}",
            autor=autor or "sistema",
        )
        db.commit()

        return ItemProcessado(
            tipo="pendencia",
            titulo=titulo,
            pendencia_id=pendencia_similar.id,
            status_resultado="duplicada",
            mensagem=f"Pendência semelhante encontrada: {pendencia_similar.id} — {pendencia_similar.titulo}. Registrado como atualização.",
            campos_faltantes=[],
        )

    # Criar nova pendência
    pendencia, campos_faltantes = criar_pendencia(
        db=db,
        titulo=titulo,
        descricao=descricao,
        responsavel=responsavel,
        tema=tema,
        prioridade=prioridade,
        prazo=prazo_date,
        prazo_texto_original=item.get("prazo_original", prazo_texto),
        prazo_valido=prazo_valido,
        proximo_passo=proximo_passo,
        impacto_financeiro=impacto,
        risco=risco,
        precisa_decisao_conselho=precisa_conselho,
        autor=autor or "sistema",
    )

    if campos_faltantes:
        mensagem_solicitacao = gerar_mensagem_solicitacao(pendencia, campos_faltantes)
        return ItemProcessado(
            tipo="pendencia",
            titulo=titulo,
            pendencia_id=pendencia.id,
            status_resultado="incompleta",
            mensagem=mensagem_solicitacao,
            campos_faltantes=campos_faltantes,
        )
    else:
        return ItemProcessado(
            tipo="pendencia",
            titulo=titulo,
            pendencia_id=pendencia.id,
            status_resultado="criada",
            mensagem=f"✅ {pendencia.id} — {titulo} — prazo: {pendencia.prazo.strftime('%d/%m') if pendencia.prazo else 'N/A'} — resp: {pendencia.responsavel}",
            campos_faltantes=[],
        )


# ─── Processar Atualização ────────────────────────────────────────────────────

def _processar_atualizacao(
    db: Session,
    item: dict,
    autor: Optional[str],
) -> ItemProcessado:
    """Processa um item classificado como atualização."""

    # Verificar se tem referência direta a uma pendência
    pendencia_ref = item.get("_pendencia_ref")
    completar = item.get("_completar", False)

    if pendencia_ref:
        pendencia = db.query(Pendencia).filter(Pendencia.id == pendencia_ref).first()

        if not pendencia:
            return ItemProcessado(
                tipo="atualizacao",
                titulo=item.get("titulo", ""),
                pendencia_id=pendencia_ref,
                status_resultado="erro",
                mensagem=f"❌ Pendência {pendencia_ref} não encontrada",
            )

        if completar:
            # Completar pendência com dados faltantes
            pend, msg = completar_pendencia(
                db=db,
                pendencia_id=pendencia_ref,
                prazo_texto=item.get("prazo"),
                proximo_passo=item.get("proximo_passo"),
                responsavel=item.get("responsavel"),
                autor=autor or "sistema",
            )
            return ItemProcessado(
                tipo="atualizacao",
                titulo=f"Completar {pendencia_ref}",
                pendencia_id=pendencia_ref,
                status_resultado="completada" if pend and pend.completa else "incompleta",
                mensagem=msg,
            )

        # Atualização normal
        atualizacoes = {}
        novo_status = item.get("_novo_status")
        if novo_status:
            status_enum = _mapear_status(novo_status) or novo_status
            atualizacoes["status"] = status_enum

        descricao = item.get("descricao", "")
        if descricao:
            registrar_historico(
                db=db,
                pendencia_id=pendencia_ref,
                tipo_evento="atualizacao",
                descricao=descricao,
                autor=autor or "sistema",
            )

        if atualizacoes:
            atualizar_pendencia(db, pendencia_ref, atualizacoes, autor or "sistema")

        db.commit()

        return ItemProcessado(
            tipo="atualizacao",
            titulo=item.get("titulo", ""),
            pendencia_id=pendencia_ref,
            status_resultado="atualizada",
            mensagem=f"🔄 {pendencia_ref} atualizada: {descricao[:100]}",
        )

    # Sem referência direta — busca fuzzy por título, responsável e tema
    pendencia_encontrada = _buscar_pendencia_fuzzy(db, item)

    if pendencia_encontrada:
        atualizacoes = {}
        novo_status = item.get("_novo_status")
        if novo_status:
            status_enum = _mapear_status(novo_status)
            if status_enum:
                atualizacoes["status"] = status_enum

        descricao = item.get("descricao", "")
        if descricao:
            registrar_historico(
                db=db,
                pendencia_id=pendencia_encontrada.id,
                tipo_evento="atualizacao",
                descricao=descricao,
                autor=autor or "sistema",
            )

        if atualizacoes:
            atualizar_pendencia(db, pendencia_encontrada.id, atualizacoes, autor or "sistema")

        db.commit()

        status_msg = f" → {STATUS_LABELS.get(atualizacoes.get('status', ''), '')}" if atualizacoes.get("status") else ""
        return ItemProcessado(
            tipo="atualizacao",
            titulo=item.get("titulo", ""),
            pendencia_id=pendencia_encontrada.id,
            status_resultado="atualizada",
            mensagem=f"🔄 {pendencia_encontrada.id} — {pendencia_encontrada.titulo}{status_msg}",
        )

    return ItemProcessado(
        tipo="atualizacao",
        titulo=item.get("titulo", ""),
        status_resultado="contexto",
        mensagem=f"📝 Atualização registrada como contexto: {item.get('descricao', '')[:100]}",
    )


# ─── Busca Fuzzy de Pendência ────────────────────────────────────────────────

def _buscar_pendencia_fuzzy(db: Session, item: dict) -> Optional[Pendencia]:
    """
    Busca a pendência mais provável para um item de atualização sem ID explícito.
    Combina similaridade de título, responsável e tema.
    """
    titulo = (item.get("titulo") or "").lower()
    descricao = (item.get("descricao") or "").lower()
    responsavel = (item.get("responsavel") or "").lower()
    tema = (item.get("tema") or "").lower()

    candidatos = db.query(Pendencia).filter(
        Pendencia.status.notin_([STATUS_CONCLUIDA, STATUS_CANCELADA])
    ).all()

    if not candidatos:
        return None

    melhor = None
    melhor_score = 0.35  # Limiar mínimo

    texto_busca = f"{titulo} {descricao}".strip()

    for p in candidatos:
        score = 0.0

        # Similaridade com título (peso 50%)
        sim_titulo = SequenceMatcher(None, texto_busca, p.titulo.lower()).ratio()
        score += sim_titulo * 0.50

        # Responsável bate (peso 25%)
        if responsavel and p.responsavel and responsavel in p.responsavel.lower():
            score += 0.25

        # Tema bate (peso 15%)
        if tema and p.tema and tema in p.tema.lower():
            score += 0.15

        # Palavras-chave do título da pendência aparecem na mensagem (peso 10%)
        palavras_pen = set(p.titulo.lower().split())
        palavras_busca = set(texto_busca.split())
        palavras_comuns = palavras_pen & palavras_busca - {"de", "do", "da", "o", "a", "e", "para", "com"}
        if palavras_pen and palavras_comuns:
            score += (len(palavras_comuns) / len(palavras_pen)) * 0.10

        if score > melhor_score:
            melhor_score = score
            melhor = p

    if melhor:
        logger.info(f"🔍 Pendência identificada por fuzzy: {melhor.id} (score={melhor_score:.2f})")

    return melhor


def _mapear_status(novo_status: str) -> Optional[str]:
    """Converte texto livre de status para o enum interno."""
    mapa = {
        "em andamento": STATUS_ANDAMENTO,
        "andamento": STATUS_ANDAMENTO,
        "iniciado": STATUS_ANDAMENTO,
        "aguardando": STATUS_AGUARDANDO,
        "aguardando terceiro": STATUS_AGUARDANDO,
        "esperando": STATUS_AGUARDANDO,
        "concluida": STATUS_CONCLUIDA,
        "concluído": STATUS_CONCLUIDA,
        "concluída": STATUS_CONCLUIDA,
        "finalizado": STATUS_CONCLUIDA,
        "entregue": STATUS_CONCLUIDA,
        "risco": STATUS_RISCO,
        "atrasada": STATUS_RISCO,
        "atrasado": STATUS_RISCO,
        "cancelada": STATUS_CANCELADA,
        "cancelado": STATUS_CANCELADA,
        "nova": STATUS_NOVA,
        "validada": STATUS_VALIDADA,
    }
    return mapa.get(novo_status.lower().strip())


# ─── Processar Consulta ──────────────────────────────────────────────────────

def _processar_consulta(
    db: Session,
    item: dict,
    autor: Optional[str],
) -> ItemProcessado:
    """Processa consultas (MINHAS, RESUMO, DETALHAR, etc.)."""

    titulo = item.get("titulo", "").upper()

    if "MINHAS" in titulo:
        # Pendências do autor
        nome = autor or "desconhecido"
        pendencias = (
            db.query(Pendencia)
            .filter(Pendencia.responsavel.ilike(f"%{nome}%"))
            .filter(Pendencia.status.notin_([STATUS_CONCLUIDA, STATUS_CANCELADA]))
            .order_by(Pendencia.prazo)
            .all()
        )

        if not pendencias:
            msg = f"📋 Nenhuma pendência aberta encontrada para {nome}."
        else:
            linhas = [f"📋 Pendências abertas — {nome} ({len(pendencias)})"]
            linhas.append("")
            for p in pendencias:
                prazo_str = p.prazo.strftime("%d/%m") if p.prazo else "sem prazo"
                status_label = STATUS_LABELS.get(p.status, p.status)
                linhas.append(f"• {p.id} — {p.titulo} — prazo: {prazo_str} [{status_label}]")
            msg = "\n".join(linhas)

        return ItemProcessado(
            tipo="consulta",
            titulo="MINHAS",
            status_resultado="consulta",
            mensagem=msg,
        )

    elif "RESUMO" in titulo:
        resumo = gerar_resumo(db)
        linhas = [
            "📊 Resumo Executivo",
            "",
            f"Pendências abertas: {resumo.total_abertas}",
            f"Críticas: {resumo.total_criticas}",
            f"Atrasadas: {resumo.total_atrasadas}",
            f"Incompletas: {resumo.total_incompletas}",
            f"Concluídas: {resumo.total_concluidas}",
            "",
            "Por responsável:",
        ]
        for nome, qtd in resumo.por_responsavel.items():
            linhas.append(f"  • {nome}: {qtd}")

        return ItemProcessado(
            tipo="consulta",
            titulo="RESUMO",
            status_resultado="consulta",
            mensagem="\n".join(linhas),
        )

    elif "DETALHAR" in titulo:
        # Extrair ID
        import re
        match = re.search(r'PEN-\d+', titulo)
        if match:
            pen_id = match.group(0)
            pendencia = db.query(Pendencia).filter(Pendencia.id == pen_id).first()
            if pendencia:
                linhas = [
                    f"📋 {pendencia.id} — {pendencia.titulo}",
                    "",
                    f"Responsável: {pendencia.responsavel}",
                    f"Tema: {pendencia.tema}",
                    f"Prioridade: {pendencia.prioridade}",
                    f"Prazo: {pendencia.prazo.strftime('%d/%m/%Y') if pendencia.prazo else 'Não definido'}",
                    f"Status: {STATUS_LABELS.get(pendencia.status, pendencia.status)}",
                    f"Próximo passo: {pendencia.proximo_passo or 'Não definido'}",
                    f"Completa: {'✅ Sim' if pendencia.completa else '❌ Não'}",
                    "",
                    "Histórico:",
                ]
                historicos = (
                    db.query(Historico)
                    .filter(Historico.pendencia_id == pen_id)
                    .order_by(Historico.data)
                    .all()
                )
                for h in historicos:
                    linhas.append(f"  [{h.data.strftime('%d/%m')}] {h.descricao}")

                msg = "\n".join(linhas)
            else:
                msg = f"❌ Pendência {pen_id} não encontrada"
        else:
            msg = "❌ Formato inválido. Use: DETALHAR | PEN-001"

        return ItemProcessado(
            tipo="consulta",
            titulo=titulo,
            status_resultado="consulta",
            mensagem=msg,
        )

    return ItemProcessado(
        tipo="consulta",
        titulo=titulo,
        status_resultado="consulta",
        mensagem="Consulta não reconhecida.",
    )


# ─── Processar Contexto ──────────────────────────────────────────────────────

def _processar_contexto(
    db: Session,
    item: dict,
    autor: Optional[str],
) -> ItemProcessado:
    """Registra contexto/informação sem criar pendência."""

    descricao = item.get("descricao", "")
    tema = item.get("tema", "Geral")

    # Procurar pendências do mesmo tema para anexar o contexto
    pendencias_tema = (
        db.query(Pendencia)
        .filter(Pendencia.tema.ilike(f"%{tema}%"))
        .filter(Pendencia.status.notin_([STATUS_CONCLUIDA, STATUS_CANCELADA]))
        .all()
    )

    if pendencias_tema:
        for p in pendencias_tema:
            registrar_historico(
                db=db,
                pendencia_id=p.id,
                tipo_evento="contexto",
                descricao=f"Contexto registrado: {descricao[:500]}",
                autor=autor or "sistema",
            )
        db.commit()

        ids = ", ".join([p.id for p in pendencias_tema])
        return ItemProcessado(
            tipo="contexto",
            titulo=item.get("titulo", tema),
            status_resultado="contexto",
            mensagem=f"📝 Contexto registrado no histórico de: {ids}",
        )

    return ItemProcessado(
        tipo="contexto",
        titulo=item.get("titulo", tema),
        status_resultado="contexto",
        mensagem=f"📝 Contexto registrado: {descricao[:100]}",
    )


# ─── Gerar Resumo Executivo ──────────────────────────────────────────────────

def gerar_resumo(db: Session) -> ResumoResponse:
    """Gera resumo executivo com totais e agrupamentos."""

    todas = db.query(Pendencia).all()

    abertas = [p for p in todas if p.status not in (STATUS_CONCLUIDA, STATUS_CANCELADA)]
    criticas = [p for p in abertas if p.prioridade == "critica"]
    atrasadas = [p for p in abertas if p.status == STATUS_RISCO]
    concluidas = [p for p in todas if p.status == STATUS_CONCLUIDA]
    incompletas = [p for p in abertas if not p.completa]

    # Por status
    por_status = {}
    for p in todas:
        label = STATUS_LABELS.get(p.status, p.status)
        por_status[label] = por_status.get(label, 0) + 1

    # Por responsável
    por_responsavel = {}
    for p in abertas:
        por_responsavel[p.responsavel] = por_responsavel.get(p.responsavel, 0) + 1

    # Por tema
    por_tema = {}
    for p in abertas:
        por_tema[p.tema] = por_tema.get(p.tema, 0) + 1

    return ResumoResponse(
        total_abertas=len(abertas),
        total_criticas=len(criticas),
        total_atrasadas=len(atrasadas),
        total_concluidas=len(concluidas),
        total_incompletas=len(incompletas),
        por_status=por_status,
        por_responsavel=por_responsavel,
        por_tema=por_tema,
    )


# ─── Formatar Resposta para Chat ──────────────────────────────────────────────

def _formatar_resposta(
    itens: list[ItemProcessado],
    criadas: int,
    atualizadas: int,
    contextos: int,
    incompletas: int,
) -> str:
    """Formata resposta completa para exibir no chat."""

    linhas = []

    # Header
    total = criadas + atualizadas + contextos
    linhas.append(f"📋 Processamento concluído — {total} itens identificados")
    linhas.append("")

    # Pendências validadas
    validadas = [i for i in itens if i.tipo == "pendencia" and i.status_resultado == "criada"]
    if validadas:
        linhas.append("✅ Pendências validadas:")
        for item in validadas:
            linhas.append(f"  {item.mensagem}")
        linhas.append("")

    # Pendências duplicadas
    duplicadas = [i for i in itens if i.tipo == "pendencia" and i.status_resultado == "duplicada"]
    if duplicadas:
        linhas.append("🔄 Atualizações (pendências existentes):")
        for item in duplicadas:
            linhas.append(f"  {item.mensagem}")
        linhas.append("")

    # Pendências incompletas
    incompletas_itens = [i for i in itens if i.status_resultado == "incompleta"]
    if incompletas_itens:
        linhas.append("⚠️ Pendências incompletas (informe os dados faltantes):")
        for item in incompletas_itens:
            linhas.append(f"  {item.mensagem}")
        linhas.append("")

    # Contextos
    contextos_itens = [i for i in itens if i.tipo == "contexto"]
    if contextos_itens:
        linhas.append("📝 Contextos registrados:")
        for item in contextos_itens:
            linhas.append(f"  {item.mensagem}")
        linhas.append("")

    # Consultas
    consultas = [i for i in itens if i.tipo == "consulta"]
    if consultas:
        for item in consultas:
            linhas.append(item.mensagem)
            linhas.append("")

    # Atualizações
    atualizacoes = [i for i in itens if i.tipo == "atualizacao"]
    if atualizacoes:
        linhas.append("🔄 Atualizações processadas:")
        for item in atualizacoes:
            linhas.append(f"  {item.mensagem}")
        linhas.append("")

    return "\n".join(linhas)

"""
Motor de Governança — Regras de negócio do Stratura Agent.
Contém toda a lógica de validação, criação, atualização e monitoramento de pendências.
Este arquivo é a "lei" do sistema — define o que é válido e o que não é.
"""

import json
import logging
from datetime import date, datetime, timedelta
from difflib import SequenceMatcher
from typing import Optional

from sqlalchemy.orm import Session

from app.config import (
    STATUS_NOVA, STATUS_VALIDADA, STATUS_ANDAMENTO,
    STATUS_RISCO, STATUS_CONCLUIDA, STATUS_CANCELADA,
    SIMILARIDADE_DUPLICIDADE_THRESHOLD,
    PRAZOS_VAGOS,
)
from app.models import Pendencia, Historico, Responsavel

logger = logging.getLogger(__name__)


# ─── Geração de ID ────────────────────────────────────────────────────────────

def gerar_proximo_id(db: Session) -> str:
    """
    Gera o próximo ID sequencial no formato PEN-001, PEN-002, etc.
    Busca o maior ID existente no banco e incrementa em 1.
    Se não houver nenhum, começa em PEN-001.
    """
    ultima = (
        db.query(Pendencia)
        .order_by(Pendencia.id.desc())  # Ordena desc para pegar o maior
        .first()
    )
    if ultima:
        # Extrai o número do ID (ex: "PEN-005" → 5) e incrementa
        num = int(ultima.id.split("-")[1]) + 1
    else:
        num = 1  # Primeiro card do sistema
    return f"PEN-{num:03d}"  # Formata com 3 dígitos: 001, 002, etc.


# ─── Validação de Prazo ──────────────────────────────────────────────────────

def validar_prazo(prazo_texto: Optional[str]) -> tuple[Optional[date], bool, str]:
    """
    Valida e converte um texto de prazo em objeto date do Python.

    Aceita: dd/mm ou dd/mm/yyyy
    Rejeita: prazos vagos como "em breve", "agosto", "semana que vem"

    Retorna: (date_convertida, eh_valido, mensagem_de_erro)
    """
    if not prazo_texto:
        return None, False, "Prazo não informado"

    prazo_lower = prazo_texto.strip().lower()

    # Verifica se o texto bate com qualquer prazo vago da lista de config
    for vago in PRAZOS_VAGOS:
        if vago in prazo_lower:
            return None, False, f'"{prazo_texto}" não é um prazo válido. Informe data exata (dd/mm)'

    import re

    # Tenta parsear formato completo: dd/mm/yyyy ou dd/mm/yy
    match_completo = re.match(r'^(\d{1,2})/(\d{1,2})/(\d{2,4})$', prazo_texto.strip())
    if match_completo:
        dia, mes, ano = int(match_completo.group(1)), int(match_completo.group(2)), int(match_completo.group(3))
        if ano < 100:
            ano += 2000  # Converte 26 → 2026
        try:
            return date(ano, mes, dia), True, "OK"
        except ValueError:
            return None, False, f'Data "{prazo_texto}" inválida'

    # Tenta parsear formato curto: dd/mm (sem ano)
    match_curto = re.match(r'^(\d{1,2})/(\d{1,2})$', prazo_texto.strip())
    if match_curto:
        dia, mes = int(match_curto.group(1)), int(match_curto.group(2))
        ano = date.today().year
        try:
            data = date(ano, mes, dia)
            # Se a data já passou este ano, assume que é do próximo ano
            if data < date.today():
                data = date(ano + 1, mes, dia)
            return data, True, "OK"
        except ValueError:
            return None, False, f'Data "{prazo_texto}" inválida'

    return None, False, f'"{prazo_texto}" não é um formato válido. Use dd/mm ou dd/mm/yyyy'


# ─── Validação de Completude ─────────────────────────────────────────────────

def verificar_completude(
    responsavel: Optional[str],
    prazo: Optional[date],
    proximo_passo: Optional[str],
    prazo_valido: bool = True,
) -> tuple[bool, list[str]]:
    """
    Verifica se uma pendência tem todos os campos obrigatórios preenchidos.

    Campos obrigatórios: responsável, prazo válido, próximo passo.
    Uma pendência incompleta fica com status "nova_pendencia" até ser completada.

    Retorna: (esta_completa, lista_de_campos_faltantes)
    """
    faltantes = []

    if not responsavel:
        faltantes.append("responsavel")

    if not prazo or not prazo_valido:
        faltantes.append("prazo")

    # Próximo passo precisa ter pelo menos 3 caracteres para ser válido
    if not proximo_passo or len(proximo_passo.strip()) < 3:
        faltantes.append("proximo_passo")

    return len(faltantes) == 0, faltantes  # completa = nenhum campo faltando


# ─── Validação de Responsável ─────────────────────────────────────────────────

def validar_responsavel(nome: Optional[str], db: Session) -> tuple[bool, Optional[str]]:
    """
    Verifica se o nome informado corresponde a um responsável cadastrado no sistema.
    Usa busca parcial case-insensitive — ex: "carlos" encontra "Carlos".

    Retorna: (encontrado_no_banco, nome_normalizado)
    Se não encontrar, retorna (False, nome_com_inicial_maiúscula) para não perder o dado.
    """
    if not nome:
        return False, None

    # Busca case-insensitive com match parcial (ILIKE = case insensitive LIKE)
    responsavel = (
        db.query(Responsavel)
        .filter(Responsavel.nome.ilike(f"%{nome.strip()}%"))
        .filter(Responsavel.ativo == True)  # Só responsáveis ativos
        .first()
    )

    if responsavel:
        return True, responsavel.nome  # Retorna o nome exato do cadastro

    # Não encontrado — normaliza capitalização mas não rejeita
    return False, nome.strip().capitalize()


# ─── Detecção de Duplicidade ─────────────────────────────────────────────────

def verificar_duplicidade(
    titulo: str,
    responsavel: Optional[str],
    tema: str,
    db: Session,
) -> Optional[Pendencia]:
    """
    Verifica se já existe uma pendência similar aberta no sistema.
    Usa comparação de similaridade textual (SequenceMatcher) para evitar duplicatas.

    Score composto:
    - 50% similaridade do título
    - 30% similaridade do tema
    - 20% bônus se for o mesmo responsável

    Se score >= SIMILARIDADE_DUPLICIDADE_THRESHOLD (0.70), considera duplicata.
    Retorna a pendência similar ou None se não encontrar.
    """
    # Busca apenas pendências abertas — concluídas/canceladas não contam
    pendencias_ativas = (
        db.query(Pendencia)
        .filter(Pendencia.status.notin_([STATUS_CONCLUIDA, STATUS_CANCELADA]))
        .all()
    )

    for p in pendencias_ativas:
        # Calcula similaridade do título (0.0 a 1.0)
        sim_titulo = SequenceMatcher(None, titulo.lower(), p.titulo.lower()).ratio()

        # Calcula similaridade do tema
        sim_tema = SequenceMatcher(None, tema.lower(), p.tema.lower()).ratio()

        # Score ponderado
        score = (sim_titulo * 0.5) + (sim_tema * 0.3)

        # Bônus se for o mesmo responsável
        if responsavel and p.responsavel and responsavel.lower() == p.responsavel.lower():
            score += 0.2

        if score >= SIMILARIDADE_DUPLICIDADE_THRESHOLD:
            logger.info(
                f"🔍 Duplicidade detectada: '{titulo}' similar a '{p.titulo}' "
                f"(score: {score:.2f})"
            )
            return p  # Retorna a pendência existente

    return None  # Sem duplicata


# ─── Registrar Histórico ─────────────────────────────────────────────────────

def registrar_historico(
    db: Session,
    pendencia_id: str,
    tipo_evento: str,
    descricao: str,
    autor: str = "sistema",
    dados_anteriores: Optional[dict] = None,
    dados_novos: Optional[dict] = None,
):
    """
    Registra um evento imutável no histórico de uma pendência.
    Nunca apaga ou edita — apenas adiciona.

    Tipos de evento: criacao, atualizacao, status, comentario, cobranca, validacao, email, contexto
    Os snapshots dados_anteriores/dados_novos permitem ver exatamente o que mudou.
    """
    historico = Historico(
        pendencia_id=pendencia_id,
        tipo_evento=tipo_evento,
        descricao=descricao,
        autor=autor,
        data=datetime.now(),
        # Serializa dicts para JSON — default=str garante que dates sejam convertidas
        dados_anteriores=json.dumps(dados_anteriores, default=str) if dados_anteriores else None,
        dados_novos=json.dumps(dados_novos, default=str) if dados_novos else None,
    )
    db.add(historico)  # Não faz commit aqui — o chamador decide quando commitar


# ─── Criar Pendência ─────────────────────────────────────────────────────────

def criar_pendencia(
    db: Session,
    titulo: str,
    descricao: str,
    responsavel: Optional[str],
    tema: str,
    prioridade: str = "media",
    prazo: Optional[date] = None,
    prazo_texto_original: Optional[str] = None,
    prazo_valido: bool = True,
    proximo_passo: Optional[str] = None,
    origem: Optional[str] = None,
    impacto_financeiro: Optional[str] = None,
    risco: Optional[str] = None,
    precisa_decisao_conselho: bool = False,
    autor: str = "sistema",
) -> tuple[Pendencia, list[str]]:
    """
    Cria uma nova pendência com validação completa.

    Fluxo:
    1. Gera ID sequencial
    2. Valida responsável no cadastro
    3. Verifica completude (responsável + prazo + próximo passo)
    4. Define status inicial: "validada_atribuida" se completa, "nova_pendencia" se não
    5. Salva no banco e registra no histórico

    Retorna: (pendencia_criada, lista_de_campos_faltantes)
    """
    # Gera o próximo ID disponível (PEN-001, PEN-002, etc.)
    novo_id = gerar_proximo_id(db)

    # Verifica se o responsável está cadastrado
    resp_valido, resp_nome = validar_responsavel(responsavel, db)

    # Verifica se todos os campos obrigatórios estão presentes
    completa, campos_faltantes = verificar_completude(
        resp_nome if resp_valido else responsavel,
        prazo,
        proximo_passo,
        prazo_valido,
    )

    # Status inicial: se completa vai direto para validada, senão fica nova
    status = STATUS_VALIDADA if completa else STATUS_NOVA

    # Cria o objeto da pendência
    pendencia = Pendencia(
        id=novo_id,
        titulo=titulo,
        descricao=descricao,
        responsavel=resp_nome or responsavel or "Não definido",
        tema=tema,
        prioridade=prioridade,
        prazo=prazo if prazo_valido else None,  # Só salva prazo se for válido
        prazo_texto_original=prazo_texto_original,
        status=status,
        proximo_passo=proximo_passo,
        data_criacao=datetime.now(),
        ultima_atualizacao=datetime.now(),
        origem=origem,
        impacto_financeiro=impacto_financeiro,
        risco=risco,
        precisa_decisao_conselho=precisa_decisao_conselho,
        completa=completa,
        campos_faltantes=json.dumps(campos_faltantes) if campos_faltantes else None,
    )

    db.add(pendencia)

    # Registra a criação no histórico com snapshot do estado inicial
    registrar_historico(
        db=db,
        pendencia_id=novo_id,
        tipo_evento="criacao",
        descricao=f"Pendência criada: {titulo}" + (
            f" (incompleta — faltam: {', '.join(campos_faltantes)})"
            if campos_faltantes else " (validada)"
        ),
        autor=autor,
        dados_novos=pendencia.to_dict(),
    )

    db.commit()
    db.refresh(pendencia)  # Atualiza o objeto com os dados do banco após o commit

    return pendencia, campos_faltantes


# ─── Atualizar Pendência ─────────────────────────────────────────────────────

def atualizar_pendencia(
    db: Session,
    pendencia_id: str,
    atualizacoes: dict,
    autor: str = "sistema",
) -> Optional[Pendencia]:
    """
    Atualiza campos de uma pendência existente.
    Registra automaticamente o histórico com snapshots antes/depois.
    Reavalia a completude após a atualização.

    Retorna a pendência atualizada ou None se não encontrar.
    """
    pendencia = db.query(Pendencia).filter(Pendencia.id == pendencia_id).first()
    if not pendencia:
        return None

    # Salva estado antes da mudança para o histórico
    dados_anteriores = pendencia.to_dict()

    # Aplica cada campo da atualização dinamicamente
    for campo, valor in atualizacoes.items():
        if hasattr(pendencia, campo) and valor is not None:
            setattr(pendencia, campo, valor)

    pendencia.ultima_atualizacao = datetime.now()

    # Reavalia se a pendência ficou completa após a atualização
    completa, campos_faltantes = verificar_completude(
        pendencia.responsavel,
        pendencia.prazo,
        pendencia.proximo_passo,
    )
    pendencia.completa = completa
    pendencia.campos_faltantes = json.dumps(campos_faltantes) if campos_faltantes else None

    # Se ficou completa e ainda estava como "nova", promove para "validada"
    if completa and pendencia.status == STATUS_NOVA:
        pendencia.status = STATUS_VALIDADA

    # Registra a atualização com os campos que mudaram
    registrar_historico(
        db=db,
        pendencia_id=pendencia_id,
        tipo_evento="atualizacao",
        descricao=f"Atualização: {', '.join(atualizacoes.keys())}",
        autor=autor,
        dados_anteriores=dados_anteriores,
        dados_novos=pendencia.to_dict(),
    )

    db.commit()
    db.refresh(pendencia)

    return pendencia


# ─── Completar Pendência ─────────────────────────────────────────────────────

def completar_pendencia(
    db: Session,
    pendencia_id: str,
    prazo_texto: Optional[str] = None,
    proximo_passo: Optional[str] = None,
    responsavel: Optional[str] = None,
    autor: str = "sistema",
) -> tuple[Optional[Pendencia], str]:
    """
    Fornece dados faltantes para uma pendência incompleta.
    Chamado quando o usuário responde ao pedido de completar dados.

    Retorna: (pendencia, mensagem_de_feedback)
    """
    pendencia = db.query(Pendencia).filter(Pendencia.id == pendencia_id).first()
    if not pendencia:
        return None, f"Pendência {pendencia_id} não encontrada"

    atualizacoes = {}

    # Valida e aplica o prazo se fornecido
    if prazo_texto:
        prazo_date, valido, msg_prazo = validar_prazo(prazo_texto)
        if valido:
            atualizacoes["prazo"] = prazo_date
            atualizacoes["prazo_texto_original"] = prazo_texto
        else:
            return pendencia, f"Prazo inválido: {msg_prazo}"

    if proximo_passo:
        atualizacoes["proximo_passo"] = proximo_passo

    if responsavel:
        resp_valido, resp_nome = validar_responsavel(responsavel, db)
        atualizacoes["responsavel"] = resp_nome or responsavel

    if not atualizacoes:
        return pendencia, "Nenhum dado fornecido para atualização"

    # Aplica as atualizações e reavalia completude
    pendencia = atualizar_pendencia(db, pendencia_id, atualizacoes, autor)

    if pendencia.completa:
        return pendencia, f"✅ {pendencia_id} validada com sucesso!"
    else:
        faltantes = json.loads(pendencia.campos_faltantes) if pendencia.campos_faltantes else []
        return pendencia, f"⚠️ {pendencia_id} ainda incompleta. Faltam: {', '.join(faltantes)}"


# ─── Verificar Prazos Vencidos ────────────────────────────────────────────────

def verificar_prazos_vencidos(db: Session) -> list[Pendencia]:
    """
    Verifica todas as pendências abertas com prazo anterior a hoje.
    Muda o status para "em_risco_atrasada" e registra no histórico.
    Executado automaticamente pelo scheduler a cada 6 horas.

    Retorna lista das pendências que foram alteradas.
    """
    hoje = date.today()
    alteradas = []

    # Busca pendências: com prazo definido, prazo já passou, ainda não estão em risco/concluídas
    pendencias = (
        db.query(Pendencia)
        .filter(Pendencia.prazo != None)
        .filter(Pendencia.prazo < hoje)           # Prazo anterior a hoje = vencido
        .filter(Pendencia.status.notin_([
            STATUS_CONCLUIDA, STATUS_CANCELADA, STATUS_RISCO  # Já nestes status não precisa mudar
        ]))
        .all()
    )

    for p in pendencias:
        dados_antes = p.to_dict()  # Snapshot antes da mudança

        # Muda o status para "em risco / atrasada"
        p.status = STATUS_RISCO
        p.ultima_atualizacao = datetime.now()

        registrar_historico(
            db=db,
            pendencia_id=p.id,
            tipo_evento="status",
            descricao=f"Prazo vencido ({p.prazo.strftime('%d/%m/%Y')}). Status alterado para 'Em risco / atrasada'",
            autor="sistema",
            dados_anteriores=dados_antes,
            dados_novos=p.to_dict(),
        )

        alteradas.append(p)
        logger.warning(f"⚠️ {p.id} — {p.titulo} — PRAZO VENCIDO ({p.prazo})")

    if alteradas:
        db.commit()  # Salva todas as alterações de uma vez

    return alteradas


# ─── Gerar Mensagem de Solicitação ────────────────────────────────────────────

def gerar_mensagem_solicitacao(pendencia: Pendencia, campos_faltantes: list[str]) -> str:
    """
    Gera uma mensagem formatada pedindo os dados faltantes ao usuário.
    Inclui templates de resposta para facilitar o preenchimento.

    Exemplo de saída:
    ⚠️ Pendência registrada: PEN-003 — Revisar contrato
    Para validar a pendência, preciso dos seguintes dados:
    1) Prazo: → informar data exata (dd/mm)
    PRAZO PEN-003: __/__
    """
    linhas = [
        f"⚠️ Pendência registrada: {pendencia.id} — {pendencia.titulo}",
        "",
        "Para validar a pendência, preciso dos seguintes dados:",
        "",
    ]

    contador = 1
    for campo in campos_faltantes:
        if campo == "prazo":
            prazo_orig = pendencia.prazo_texto_original
            if prazo_orig:
                linhas.append(f"{contador}) Prazo:")
                linhas.append(f'   → "{prazo_orig}" não é válido')
                linhas.append(f"   → informar data exata (dd/mm)")
            else:
                linhas.append(f"{contador}) Prazo: não informado")
                linhas.append(f"   → informar data exata (dd/mm)")
            contador += 1

        elif campo == "proximo_passo":
            linhas.append(f"{contador}) Próximo passo:")
            linhas.append(f"   → qual é a próxima ação objetiva?")
            contador += 1

        elif campo == "responsavel":
            linhas.append(f"{contador}) Responsável:")
            linhas.append(f"   → quem é o responsável? (Carlos, Thiago, Ivaldo, Neto, Nikola)")
            contador += 1

    # Adiciona templates de resposta para o usuário copiar e preencher
    linhas.extend([
        "",
        "Responda:",
    ])

    for campo in campos_faltantes:
        if campo == "prazo":
            linhas.append(f"PRAZO {pendencia.id}: __/__")
        elif campo == "proximo_passo":
            linhas.append(f"PROXIMO_PASSO {pendencia.id}: ______")
        elif campo == "responsavel":
            linhas.append(f"RESPONSAVEL {pendencia.id}: ______")

    return "\n".join(linhas)

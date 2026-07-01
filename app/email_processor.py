"""
Processador de emails com Gemini function calling.
Lê emails da caixa do conselho, usa o Gemini para analisá-los
e atualiza os cards do Kanban automaticamente via function calling.
"""

import json
import logging
from datetime import date
from typing import Optional

from sqlalchemy.orm import Session

from app.config import GEMINI_MODEL, GEMINI_API_KEY, STATUS_LABELS
from app.models import Pendencia, EmailProcessado
from app.config import STATUS_CONCLUIDA, STATUS_CANCELADA
from app.governance import atualizar_pendencia, criar_pendencia, registrar_historico, validar_prazo
from app.email_reader import buscar_emails

logger = logging.getLogger(__name__)


# ─── Definição das ferramentas para o Gemini (Function Calling) ───────────────

# Lista de funções que o Gemini pode "chamar" durante a análise dos emails.
# O Gemini decide sozinho quais ferramentas usar e com quais argumentos,
# baseado no conteúdo do email e nas instruções do prompt.
TOOLS = [
    {
        "name": "buscar_pendencias",
        "description": "Busca pendências abertas no sistema. Use para identificar qual card está sendo referenciado no email antes de atualizar.",
        "parameters": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Texto para buscar nas pendências (título, tema ou responsável)",
                },
                "responsavel": {
                    "type": "string",
                    "description": "Filtrar por nome do responsável (opcional)",
                },
            },
            "required": [],  # Todos os parâmetros são opcionais — pode buscar sem filtro
        },
    },
    {
        "name": "atualizar_card",
        "description": "Atualiza o status e registra progresso em uma pendência existente.",
        "parameters": {
            "type": "object",
            "properties": {
                "pendencia_id": {
                    "type": "string",
                    "description": "ID da pendência, ex: PEN-001",
                },
                "novo_status": {
                    "type": "string",
                    "enum": ["em_andamento", "aguardando_terceiro", "em_risco_atrasada", "concluida", "cancelada"],
                    "description": "Novo status do card",
                },
                "descricao": {
                    "type": "string",
                    "description": "Resumo do que foi informado no email sobre essa pendência",
                },
                "novo_prazo": {
                    "type": "string",
                    "description": "Novo prazo se mencionado no email, formato dd/mm/yyyy",
                },
            },
            "required": ["pendencia_id", "descricao"],  # ID e descrição são obrigatórios
        },
    },
    {
        "name": "criar_card",
        "description": "Cria uma nova pendência identificada no email.",
        "parameters": {
            "type": "object",
            "properties": {
                "titulo": {"type": "string", "description": "Título objetivo da pendência"},
                "descricao": {"type": "string", "description": "Descrição completa"},
                "responsavel": {"type": "string", "description": "Nome do responsável"},
                "tema": {"type": "string", "description": "Tema (MSV, BP, Financeiro, etc.)"},
                "prioridade": {
                    "type": "string",
                    "enum": ["baixa", "media", "alta", "critica"],
                },
                "prazo": {"type": "string", "description": "Prazo no formato dd/mm/yyyy"},
                "proximo_passo": {"type": "string", "description": "Próxima ação necessária"},
            },
            "required": ["titulo", "descricao"],  # Mínimo necessário para criar um card
        },
    },
]


# ─── Executores das ferramentas ───────────────────────────────────────────────
# Estas funções são chamadas pelo nosso código quando o Gemini solicita uma ferramenta.
# O Gemini escolhe qual ferramenta chamar e com quais argumentos;
# nós executamos a ferramenta e devolvemos o resultado para o Gemini continuar.

def _executar_buscar_pendencias(db: Session, args: dict) -> str:
    """
    Executa a ferramenta 'buscar_pendencias'.
    Retorna lista de pendências abertas formatada como texto,
    para o Gemini conseguir identificar qual card um email está referenciando.
    """
    query = (args.get("query") or "").lower()
    responsavel = (args.get("responsavel") or "").lower()

    # Busca apenas pendências que ainda estão abertas (não concluídas/canceladas)
    pendencias = db.query(Pendencia).filter(
        Pendencia.status.notin_([STATUS_CONCLUIDA, STATUS_CANCELADA])
    ).all()

    resultados = []
    for p in pendencias:
        # Aplica filtros se fornecidos
        if query and query not in p.titulo.lower() and query not in (p.tema or "").lower():
            if not responsavel or responsavel not in (p.responsavel or "").lower():
                continue
        if responsavel and responsavel not in (p.responsavel or "").lower():
            continue
        prazo_str = p.prazo.strftime("%d/%m/%Y") if p.prazo else "sem prazo"
        resultados.append(
            f"{p.id} | {p.titulo} | {p.responsavel} | {p.tema} | {STATUS_LABELS.get(p.status, p.status)} | prazo: {prazo_str}"
        )

    if not resultados:
        # Se nenhum filtro bateu, retorna todas as pendências abertas
        # para o Gemini ter uma visão completa
        for p in pendencias:
            prazo_str = p.prazo.strftime("%d/%m/%Y") if p.prazo else "sem prazo"
            resultados.append(
                f"{p.id} | {p.titulo} | {p.responsavel} | {p.tema} | {STATUS_LABELS.get(p.status, p.status)} | prazo: {prazo_str}"
            )

    return "\n".join(resultados) if resultados else "Nenhuma pendência aberta encontrada."


def _executar_atualizar_card(db: Session, args: dict, autor: str) -> str:
    """
    Executa a ferramenta 'atualizar_card'.
    Muda o status de uma pendência e registra a atualização no histórico.
    O tipo_evento="email" identifica no histórico que veio de um email.
    """
    pen_id = args.get("pendencia_id", "")
    novo_status = args.get("novo_status")
    descricao = args.get("descricao", "")
    novo_prazo = args.get("novo_prazo")

    # Verifica se a pendência existe
    pendencia = db.query(Pendencia).filter(Pendencia.id == pen_id).first()
    if not pendencia:
        return f"❌ Pendência {pen_id} não encontrada"

    atualizacoes = {}

    # Aplica novo status se informado
    if novo_status:
        atualizacoes["status"] = novo_status

    # Valida e aplica novo prazo se informado
    if novo_prazo:
        prazo_date, valido, _ = validar_prazo(novo_prazo)
        if valido and prazo_date:
            atualizacoes["prazo"] = prazo_date

    # Registra o conteúdo do email no histórico (marcado como tipo "email")
    if descricao:
        registrar_historico(
            db=db,
            pendencia_id=pen_id,
            tipo_evento="email",
            descricao=f"[Email] {descricao}",
            autor=autor,
        )

    # Aplica as atualizações de status/prazo
    if atualizacoes:
        atualizar_pendencia(db, pen_id, atualizacoes, autor)

    db.commit()

    status_label = STATUS_LABELS.get(novo_status or pendencia.status, novo_status or "")
    return f"✅ {pen_id} atualizado → {status_label}"


def _executar_criar_card(db: Session, args: dict, autor: str) -> str:
    """
    Executa a ferramenta 'criar_card'.
    Cria uma nova pendência a partir de informações extraídas do email.
    """
    from app.governance import criar_pendencia

    prazo_date = None
    prazo_texto = args.get("prazo")
    prazo_valido = False

    # Valida o prazo se fornecido
    if prazo_texto:
        prazo_date, prazo_valido, _ = validar_prazo(prazo_texto)

    # Cria a pendência usando o mesmo fluxo de governança do chat
    pendencia, campos_faltantes = criar_pendencia(
        db=db,
        titulo=args.get("titulo", "Sem título"),
        descricao=args.get("descricao", ""),
        responsavel=args.get("responsavel"),
        tema=args.get("tema", "Geral"),
        prioridade=args.get("prioridade", "media"),
        prazo=prazo_date,
        prazo_texto_original=prazo_texto,
        prazo_valido=prazo_valido,
        proximo_passo=args.get("proximo_passo"),
        autor=autor,
    )
    return f"✅ {pendencia.id} criado — {pendencia.titulo}"


# ─── Loop principal de function calling ──────────────────────────────────────

async def processar_emails_com_gemini(
    db: Session,
    data_inicio: str,
    data_fim: str,
) -> dict:
    """
    Fluxo principal de processamento de emails:

    1. Busca emails do período via Microsoft Graph (email_reader.py)
    2. Filtra emails já processados (evita reprocessar)
    3. Monta um prompt com todos os emails para o Gemini
    4. Entra em loop de function calling:
       - Gemini analisa emails e chama buscar_pendencias, atualizar_card ou criar_card
       - Nós executamos as ferramentas e devolvemos os resultados
       - Gemini continua até terminar (max 10 iterações)
    5. Salva emails processados no banco para não processar novamente

    Retorna dict com resultado do processamento.
    """
    if not GEMINI_API_KEY:
        return {"sucesso": False, "mensagem": "GEMINI_API_KEY não configurada"}

    # ── 1. Buscar emails do período ───────────────────────────────────────────

    emails = await buscar_emails(data_inicio, data_fim)
    if not emails:
        return {
            "sucesso": True,
            "mensagem": f"Nenhum email encontrado no período {data_inicio} a {data_fim}.",
            "emails_processados": 0,
            "cards_atualizados": [],
        }

    # ── 2. Filtrar emails já processados ─────────────────────────────────────

    # Carrega todos os IDs já processados do banco
    ids_ja_processados = {
        r.email_id for r in db.query(EmailProcessado.email_id).all()
    }

    # Remove da lista os emails que já foram processados antes
    emails_novos = [e for e in emails if e["id"] not in ids_ja_processados]

    pulados = len(emails) - len(emails_novos)
    if pulados:
        logger.info(f"⏭️ {pulados} emails já processados anteriormente — ignorados")

    if not emails_novos:
        return {
            "sucesso": True,
            "mensagem": f"Todos os {len(emails)} emails desse período já foram processados anteriormente.",
            "emails_processados": 0,
            "emails_ignorados": pulados,
            "cards_atualizados": [],
        }

    # Substitui a lista com apenas os emails novos
    emails = emails_novos

    # ── 3. Montar prompt com os emails para o Gemini ──────────────────────────

    emails_texto = []
    for i, e in enumerate(emails, 1):
        emails_texto.append(
            f"--- Email {i} ---\n"
            f"De: {e['nome']} <{e['remetente']}>\n"
            f"Data: {e['data'][:10]}\n"
            f"Assunto: {e['assunto']}\n"
            f"Conteúdo: {e['corpo']}\n"
        )

    # Instruções para o Gemini sobre o que fazer com os emails
    prompt = f"""Você é o agente de governança da Stratura. Analise os emails abaixo do período {data_inicio} a {data_fim}.

Para cada email:
1. Use buscar_pendencias para encontrar os cards relacionados
2. Se identificar atualização de status ou progresso → use atualizar_card
3. Se identificar uma nova pendência que não existe → use criar_card
4. Se o email for irrelevante (spam, administrativo, etc.) → ignore

Seja criterioso: só atualize/crie cards quando houver informação clara sobre uma pendência de trabalho.

EMAILS:
{"".join(emails_texto)}

Data de hoje: {date.today().strftime("%d/%m/%Y")}"""

    # ── 4. Loop de function calling com Gemini ────────────────────────────────

    from google.genai import types as genai_types
    from app.nlp_engine import _gemini_client  # Reutiliza o cliente já autenticado

    if not _gemini_client:
        return {"sucesso": False, "mensagem": "Gemini não disponível"}

    # Inicia o histórico de conversa com o prompt inicial
    contents = [
        genai_types.Content(role="user", parts=[genai_types.Part(text=prompt)])
    ]
    cards_atualizados = []
    iteracoes = 0
    MAX_ITERACOES = 10  # Limite de segurança para evitar loop infinito
    response = None

    while iteracoes < MAX_ITERACOES:
        iteracoes += 1

        # Chama o Gemini com o histórico de conversa e as ferramentas disponíveis
        response = await _gemini_client.aio.models.generate_content(
            model=GEMINI_MODEL,
            contents=contents,
            config=genai_types.GenerateContentConfig(
                tools=[genai_types.Tool(function_declarations=TOOLS)],
                temperature=0.1,  # Baixo = decisões mais consistentes
            ),
        )

        candidate = response.candidates[0]
        parts = candidate.content.parts

        # Verifica se o Gemini quer chamar alguma ferramenta
        tool_calls = [p for p in parts if p.function_call]

        if not tool_calls:
            # Gemini terminou — não quer chamar mais nenhuma ferramenta
            break

        # Adiciona a resposta do Gemini ao histórico (usando objeto nativo do SDK)
        contents.append(candidate.content)

        # Executa cada ferramenta solicitada e monta as respostas
        response_parts = []
        for part in tool_calls:
            fn = part.function_call
            nome = fn.name          # Nome da ferramenta: buscar_pendencias, atualizar_card, criar_card
            args = dict(fn.args)    # Argumentos escolhidos pelo Gemini

            logger.info(f"🔧 Gemini chamou: {nome}({args})")

            # Despacha para o executor correto baseado no nome da ferramenta
            if nome == "buscar_pendencias":
                resultado = _executar_buscar_pendencias(db, args)

            elif nome == "atualizar_card":
                resultado = _executar_atualizar_card(db, args, autor="email_processor")
                if resultado.startswith("✅"):
                    # Registra qual card foi atualizado para o relatório final
                    cards_atualizados.append(args.get("pendencia_id", ""))

            elif nome == "criar_card":
                resultado = _executar_criar_card(db, args, autor="email_processor")
                if resultado.startswith("✅"):
                    # Extrai o ID do card criado da mensagem "✅ PEN-XXX — Título"
                    cards_atualizados.append(resultado.split("—")[0].replace("✅", "").strip())

            else:
                resultado = f"Ferramenta {nome} não reconhecida"

            logger.info(f"   → {resultado}")

            # Monta a resposta da ferramenta usando o tipo nativo do SDK
            # (importante: não usar dict cru — causa erro 400 no Gemini)
            response_parts.append(
                genai_types.Part.from_function_response(
                    name=nome,
                    response={"result": resultado},
                )
            )

        # Devolve os resultados das ferramentas para o Gemini continuar a análise
        contents.append(genai_types.Content(role="user", parts=response_parts))

    # ── Extrai a resposta final em texto do Gemini ────────────────────────────

    resposta_final = ""
    for part in (response.candidates[0].content.parts if response else []):
        if hasattr(part, "text") and part.text:
            resposta_final = part.text
            break

    # ── 5. Salvar emails processados para evitar reprocessamento futuro ───────

    cards_json = json.dumps(cards_atualizados)  # Serializa lista de IDs como JSON
    for e in emails:
        try:
            db.add(EmailProcessado(
                email_id=e["id"],                          # ID único do email no Graph
                assunto=e.get("assunto", "")[:300],
                remetente=e.get("remetente", "")[:200],
                data_email=e.get("data", "")[:50],
                cards_atualizados=cards_json,              # Quais cards foram atualizados por este email
            ))
        except Exception as ex:
            logger.warning(f"⚠️ Não foi possível salvar email {e['id'][:30]}: {ex}")

    db.commit()  # Confirma todos os registros de uma vez
    logger.info(f"💾 {len(emails)} emails marcados como processados")

    return {
        "sucesso": True,
        "mensagem": resposta_final or f"Processamento concluído. {len(cards_atualizados)} cards atualizados.",
        "emails_processados": len(emails),
        "emails_ignorados": pulados,
        "cards_atualizados": cards_atualizados,
    }

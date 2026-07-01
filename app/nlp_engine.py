"""
Motor NLP com Google Gemini 2.5 Flash.
Classifica mensagens em linguagem natural e extrai entidades de pendências.
Quando o Gemini não está disponível, usa fallback de regex.
"""

import json
import logging
import re
from typing import Optional

from app.config import GEMINI_API_KEY, GEMINI_MODEL, RESPONSAVEIS_INICIAIS

logger = logging.getLogger(__name__)

# ─── Inicialização do Gemini ──────────────────────────────────────────────────

# Variáveis de controle — definidas como False/None antes de tentar importar
_gemini_disponivel = False
_gemini_model = None

try:
    # Tenta importar o SDK novo do Google (google.genai)
    from google import genai as genai_new

    if GEMINI_API_KEY:
        # Cria o cliente Gemini autenticado com a API key do .env
        _gemini_client = genai_new.Client(api_key=GEMINI_API_KEY)
        _gemini_disponivel = True
        logger.info("✅ Gemini configurado com sucesso")
    else:
        # API key não configurada — vai usar fallback regex
        _gemini_client = None
        logger.warning("⚠️ GEMINI_API_KEY não configurada — usando fallback regex")
except ImportError:
    # Biblioteca não instalada
    _gemini_client = None
    logger.warning("⚠️ google-genai não instalado — usando fallback regex")
except Exception as e:
    # Qualquer outro erro (ex: credencial inválida)
    _gemini_client = None
    logger.warning(f"⚠️ Erro ao configurar Gemini: {e} — usando fallback regex")


# ─── Lista de responsáveis para o prompt ────────────────────────────────────

# Extrai apenas os nomes em minúsculas — usado para instrução no SYSTEM_PROMPT
NOMES_RESPONSAVEIS = [r["nome"].lower() for r in RESPONSAVEIS_INICIAIS]


# ─── Prompt do Sistema (instrução principal ao Gemini) ──────────────────────

# Este é o "manual de trabalho" do Gemini. Define exatamente como ele deve
# classificar e extrair informações de cada mensagem recebida.
SYSTEM_PROMPT = """Você é um agente de governança executiva da empresa Stratura.
Sua função é analisar mensagens em linguagem natural e extrair pendências estruturadas.

REGRAS CRÍTICAS:
1. Classifique cada trecho da mensagem como: "pendencia", "atualizacao", "contexto" ou "consulta"
2. "Contexto" = informação sobre progresso SEM ação futura (ex: "sistema evoluindo", "dentro do prazo", "implantamos")
3. "Pendência" = existe ação futura, entrega ou prazo (ex: "concluir até", "apresentar na reunião", "previsão de conclusão")
4. "Atualização" = refere-se a uma pendência existente com progresso (ex: "já validamos", "iniciamos", "foi concluído", "está aguardando")
5. "Consulta" = pedido de informação (ex: "MINHAS", "RESUMO", "DETALHAR PEN-001")

IDENTIFICAÇÃO DE PENDÊNCIA EXISTENTE:
- Quando a mensagem for uma atualização, tente identificar QUAL pendência existente está sendo referenciada
- Use o campo "_pendencia_ref" com o ID (ex: "PEN-001") se identificar a pendência na lista fornecida
- Compare pelo título, responsável, tema ou contexto da mensagem com as pendências da lista
- Se não conseguir identificar com certeza, deixe "_pendencia_ref" como null

EXTRAÇÃO DE NOVO STATUS:
- Identifique mudanças de status implícitas na linguagem natural:
  - "foi concluído", "concluímos", "finalizamos", "entregamos" → "concluida"
  - "está em andamento", "iniciamos", "começamos", "estamos trabalhando" → "em andamento"
  - "aguardando", "esperando aprovação", "depende de terceiro" → "aguardando"
  - "atrasou", "está atrasado", "não vai entregar no prazo", "em risco" → "risco"
  - "cancelado", "cancelamos", "não será feito" → "cancelada"
- Coloque o status identificado no campo "_novo_status"

REGRAS DE PRAZO:
- REJEITAR prazos vagos: "em breve", "agosto", "semana que vem", "próxima semana", etc.
- ACEITAR apenas: dd/mm ou dd/mm/yyyy
- Se encontrar "abr/26", converter para o último dia do mês: 30/04/2026
- Se encontrar "reunião de 11/06", extrair 11/06
- Marcar prazo_valido=false se o prazo for vago

RESPONSÁVEIS VÁLIDOS: Carlos, Thiago, Ivaldo, Neto, Nikola
- Se a mensagem mencionar um destes nomes como responsável, usar o nome
- Se não mencionar, tentar inferir pelo contexto
- Se não for possível inferir, deixar null

Para CADA trecho identificado, retorne um objeto JSON com:
{
  "itens": [
    {
      "tipo": "pendencia" | "atualizacao" | "contexto" | "consulta",
      "titulo": "título curto e objetivo (máx 80 chars)",
      "descricao": "texto original do trecho",
      "responsavel": "nome" ou null,
      "tema": "tema principal (MSV, BP, Modelo, Caixa, etc.)",
      "prioridade": "baixa" | "media" | "alta" | "critica",
      "prazo": "dd/mm/yyyy" ou null,
      "prazo_valido": true | false,
      "prazo_original": "texto original do prazo" ou null,
      "proximo_passo": "ação objetiva" ou null,
      "impacto_financeiro": "valor se mencionado" ou null,
      "risco": "baixo" | "medio" | "alto" ou null,
      "precisa_decisao_conselho": true | false,
      "_pendencia_ref": "PEN-XXX" ou null,
      "_novo_status": "em andamento" | "concluida" | "aguardando" | "risco" | "cancelada" | null
    }
  ]
}

IMPORTANTE: Retorne APENAS o JSON, sem markdown, sem explicação."""


def _segmentar_mensagem(texto: str) -> list[str]:
    """
    Segmenta uma mensagem longa em trechos individuais.
    Divide por bullets (•, -, *) ou parágrafos duplos.
    Usado para facilitar o processamento de mensagens de reunião com múltiplos itens.
    """
    linhas = texto.strip().split("\n")
    segmentos = []
    segmento_atual = []

    for linha in linhas:
        linha_strip = linha.strip()

        # Detecta início de bullet: •, -, *, ou número (1. 2) etc.)
        if re.match(r'^[•\-\*]\s', linha_strip) or re.match(r'^\d+[\.\)]\s', linha_strip):
            if segmento_atual:
                segmentos.append("\n".join(segmento_atual))
            # Remove o bullet e limpa o texto
            segmento_atual = [linha_strip.lstrip("•-* ").lstrip("0123456789.)").strip()]
        elif linha_strip:
            segmento_atual.append(linha_strip)

    if segmento_atual:
        segmentos.append("\n".join(segmento_atual))

    # Se não encontrou bullets, tenta separar por parágrafos (linha em branco)
    if len(segmentos) <= 1:
        segmentos = [s.strip() for s in texto.split("\n\n") if s.strip()]

    # Se ainda é um bloco único, retorna como está
    if not segmentos:
        segmentos = [texto.strip()]

    return segmentos


async def processar_com_gemini(texto: str, autor: Optional[str] = None, pendencias_ativas: Optional[list] = None) -> dict:
    """
    Envia a mensagem ao Gemini e recebe o JSON estruturado com as pendências extraídas.

    O prompt inclui:
    - As instruções do SYSTEM_PROMPT
    - A lista de pendências abertas (para o Gemini identificar referências)
    - O texto da mensagem do usuário

    Retorna dict com chave "itens" contendo lista de itens extraídos.
    """
    if not _gemini_disponivel or not _gemini_client:
        raise RuntimeError("Gemini não disponível")

    import datetime

    # Monta a lista de pendências abertas para ajudar o Gemini a identificar
    # qual card está sendo referenciado na mensagem (ex: "o sistema MSV já está em andamento")
    lista_pendencias = ""
    if pendencias_ativas:
        linhas = ["PENDÊNCIAS ABERTAS ATUALMENTE (use para identificar _pendencia_ref):"]
        for p in pendencias_ativas:
            prazo = p.get("prazo", "sem prazo")
            linhas.append(
                f"  - {p['id']} | {p['titulo']} | resp: {p.get('responsavel','?')} | "
                f"tema: {p.get('tema','?')} | status: {p.get('status','?')} | prazo: {prazo}"
            )
        lista_pendencias = "\n".join(linhas)

    # Monta o prompt completo com contexto do usuário e pendências abertas
    prompt_usuario = f"""Analise a seguinte mensagem e extraia todas as pendências, atualizações e contextos.

Mensagem de: {autor or 'não identificado'}
Data de hoje: {datetime.date.today().strftime('%d/%m/%Y')}

{lista_pendencias}

--- MENSAGEM ---
{texto}
--- FIM DA MENSAGEM ---

Retorne o JSON conforme as regras."""

    texto_resposta = ""
    try:
        from google.genai import types as genai_types

        # Chama o Gemini de forma assíncrona (aio = async I/O)
        response = await _gemini_client.aio.models.generate_content(
            model=GEMINI_MODEL,
            contents=f"{SYSTEM_PROMPT}\n\n{prompt_usuario}",
            config=genai_types.GenerateContentConfig(
                temperature=0.1,       # Baixo = respostas mais determinísticas
                max_output_tokens=4096, # Limite de tokens na resposta
            ),
        )

        texto_resposta = response.text.strip()

        # Remove blocos de código markdown se o Gemini os incluir (```json ... ```)
        if texto_resposta.startswith("```"):
            texto_resposta = re.sub(r'^```\w*\n?', '', texto_resposta)
            texto_resposta = re.sub(r'\n?```$', '', texto_resposta)

        # Converte o texto JSON em dicionário Python
        resultado = json.loads(texto_resposta)
        logger.info(f"✅ Gemini processou: {len(resultado.get('itens', []))} itens")
        return resultado

    except json.JSONDecodeError as e:
        # Gemini retornou algo que não é JSON válido
        logger.error(f"❌ Erro ao parsear JSON do Gemini: {e}")
        logger.error(f"Resposta raw: {texto_resposta[:500]}")
        raise
    except Exception as e:
        logger.error(f"❌ Erro no Gemini: {e}")
        raise


def processar_com_fallback(texto: str, autor: Optional[str] = None) -> dict:
    """
    Fallback usando regex e heurísticas simples.
    Ativado automaticamente quando o Gemini não está disponível ou retorna erro.
    Menos preciso, mas garante que o sistema continue funcionando offline.
    """
    from app.nlp_fallback import processar_fallback
    return processar_fallback(texto, autor)


async def processar_mensagem(texto: str, autor: Optional[str] = None, pendencias_ativas: Optional[list] = None) -> dict:
    """
    Ponto de entrada principal do NLP.
    Intercepta comandos diretos (RESUMO, UPDATE, etc.) antes de chamar o Gemini.
    Se o Gemini falhar, cai automaticamente no fallback de regex.
    """
    texto_upper = texto.strip().upper()

    # ── Consultas diretas (palavras-chave reservadas) ─────────────────────────

    # Comandos simples que não precisam de interpretação pelo Gemini
    if texto_upper in ("MINHAS", "RESUMO", "PENDENCIAS"):
        return {
            "itens": [{
                "tipo": "consulta",
                "titulo": texto_upper,
                "descricao": texto.strip(),
                "responsavel": autor,
                "tema": None,
                "prioridade": None,
                "prazo": None,
                "prazo_valido": True,
                "prazo_original": None,
                "proximo_passo": None,
                "impacto_financeiro": None,
                "risco": None,
                "precisa_decisao_conselho": False,
            }]
        }

    # ── Comando DETALHAR | PEN-XXX ────────────────────────────────────────────

    match_detalhar = re.match(r'^DETALHAR\s*\|\s*(PEN-\d+)', texto_upper)
    if match_detalhar:
        return {
            "itens": [{
                "tipo": "consulta",
                "titulo": f"DETALHAR {match_detalhar.group(1)}",
                "descricao": texto.strip(),
                "responsavel": autor,
                "tema": None,
                "prioridade": None,
                "prazo": None,
                "prazo_valido": True,
                "prazo_original": None,
                "proximo_passo": None,
                "impacto_financeiro": None,
                "risco": None,
                "precisa_decisao_conselho": False,
            }]
        }

    # ── Comando UPDATE | ID: PEN-XXX | status: X | atualização: texto ─────────

    # Permite atualização rápida direta sem passar pelo Gemini
    match_update = re.match(
        r'^UPDATE\s*\|\s*ID:\s*(PEN-\d+)\s*\|\s*status:\s*(.+?)\s*\|\s*atualiza[çc][aã]o:\s*(.+)',
        texto.strip(),
        re.IGNORECASE,
    )
    if match_update:
        return {
            "itens": [{
                "tipo": "atualizacao",
                "titulo": f"Atualização {match_update.group(1)}",
                "descricao": match_update.group(3).strip(),
                "responsavel": autor,
                "tema": None,
                "prioridade": None,
                "prazo": None,
                "prazo_valido": True,
                "prazo_original": None,
                "proximo_passo": None,
                "impacto_financeiro": None,
                "risco": None,
                "precisa_decisao_conselho": False,
                "_pendencia_ref": match_update.group(1),      # ID da pendência
                "_novo_status": match_update.group(2).strip(), # Novo status informado
            }]
        }

    # ── Comando para completar pendência (PRAZO/PROXIMO_PASSO PEN-XXX: valor) ─

    # Detecta respostas ao pedido de dados faltantes, ex:
    # "PRAZO PEN-003: 15/07"
    # "PROXIMO_PASSO PEN-003: Enviar relatório"
    match_prazo = re.findall(
        r'PRAZO\s+(PEN-\d+)\s*:\s*(\d{1,2}/\d{1,2}(?:/\d{2,4})?)',
        texto,
        re.IGNORECASE,
    )
    match_passo = re.findall(
        r'PROXIMO_PASSO\s+(PEN-\d+)\s*:\s*(.+?)(?:\n|$)',
        texto,
        re.IGNORECASE,
    )

    if match_prazo or match_passo:
        itens = []
        prazos = {pid: prazo for pid, prazo in match_prazo}
        passos = {pid: passo.strip() for pid, passo in match_passo}

        # Unifica os IDs de ambas as listas
        todos_ids = set(list(prazos.keys()) + list(passos.keys()))
        for pid in todos_ids:
            itens.append({
                "tipo": "atualizacao",
                "titulo": f"Completar {pid}",
                "descricao": f"Dados faltantes para {pid}",
                "responsavel": autor,
                "tema": None,
                "prioridade": None,
                "prazo": prazos.get(pid),       # Prazo fornecido para essa pendência
                "prazo_valido": True,
                "prazo_original": prazos.get(pid),
                "proximo_passo": passos.get(pid),  # Próximo passo fornecido
                "impacto_financeiro": None,
                "risco": None,
                "precisa_decisao_conselho": False,
                "_pendencia_ref": pid,    # ID da pendência a completar
                "_completar": True,       # Flag especial: indica completar, não atualizar
            })
        return {"itens": itens}

    # ── Mensagem em linguagem natural → Gemini (ou fallback regex) ────────────

    try:
        if _gemini_disponivel and _gemini_client:
            # Tenta processar com Gemini passando as pendências abertas como contexto
            return await processar_com_gemini(texto, autor, pendencias_ativas)
    except Exception as e:
        # Se Gemini falhar (ex: limite de API, erro de rede), usa o fallback
        logger.warning(f"⚠️ Gemini falhou, usando fallback: {e}")

    # Fallback: regex e heurísticas simples
    return processar_com_fallback(texto, autor)

"""
Motor NLP Fallback — baseado em regex e heurísticas.
Usado quando o Gemini está indisponível ou com limite excedido.
"""

import re
from datetime import date, datetime
from typing import Optional

from app.config import PRAZOS_VAGOS, RESPONSAVEIS_INICIAIS


# ─── Constantes ───────────────────────────────────────────────────────────────
NOMES_RESPONSAVEIS = [r["nome"].lower() for r in RESPONSAVEIS_INICIAIS]

# Palavras que indicam AÇÃO FUTURA (→ pendência)
PALAVRAS_ACAO = [
    "concluir", "finalizar", "apresentar", "entregar", "enviar", "revisar",
    "validar", "implementar", "desenvolver", "corrigir", "ajustar",
    "atualizar", "preparar", "elaborar", "aprovar", "definir", "contratar",
    "negociar", "recuperar", "liberar", "iniciar", "estruturar",
    "previsão de conclusão", "pretendemos", "objetivo de", "meta de",
    "prazo", "até", "data limite", "deadline",
]

# Palavras que indicam CONTEXTO (não vira pendência)
PALAVRAS_CONTEXTO = [
    "evoluindo", "evolui", "dentro do prazo", "dentro do cronograma",
    "implantamos", "implantou", "implementamos", "estruturamos",
    "seguimos", "seguem", "segue", "mantemos", "mantém",
    "recebemos", "obtivemos", "obtendo", "recuperamos",
    "acompanhando", "monitorando",
]

# Temas comuns
TEMAS_CONHECIDOS = {
    "msv": "MSV",
    "bp": "BP",
    "business plan": "BP",
    "modelo": "Modelo",
    "fechamento": "Fechamento Mensal",
    "fechamento mensal": "Fechamento Mensal",
    "caixa": "Caixa / Capital de Giro",
    "capital de giro": "Caixa / Capital de Giro",
    "inadimplência": "Inadimplência",
    "inadimplencia": "Inadimplência",
    "cobrança": "Cobrança",
    "reembolso": "Reembolso de Despesas",
    "despesas": "Reembolso de Despesas",
    "contrato": "Contratos",
    "fiscal": "Fiscal",
    "tributário": "Tributário",
    "tributario": "Tributário",
    "btg": "BTG / Garantias",
    "mensori": "BTG / Garantias",
    "petrobras": "Petrobras",
    "refinaria": "Refinarias",
}


def _extrair_datas(texto: str) -> list[dict]:
    """Extrai datas do texto. Retorna lista de {data, original, valida}."""
    resultados = []

    # Padrão dd/mm/yyyy ou dd/mm/yy
    for match in re.finditer(r'(\d{1,2}/\d{1,2}/\d{2,4})', texto):
        resultados.append({
            "data": match.group(1),
            "original": match.group(1),
            "valida": True,
        })

    # Padrão dd/mm (sem ano)
    for match in re.finditer(r'(?<!\d)(\d{1,2}/\d{1,2})(?!/\d)', texto):
        # Verificar se não é parte de dd/mm/yyyy já capturado
        if not any(match.group(1) in r["original"] for r in resultados):
            resultados.append({
                "data": match.group(1),
                "original": match.group(1),
                "valida": True,
            })

    # Padrão mês/ano (ex: abr/26, ago/25)
    meses_abrev = {
        "jan": "01", "fev": "02", "mar": "03", "abr": "04",
        "mai": "05", "jun": "06", "jul": "07", "ago": "08",
        "set": "09", "out": "10", "nov": "11", "dez": "12",
    }
    for match in re.finditer(r'(jan|fev|mar|abr|mai|jun|jul|ago|set|out|nov|dez)/(\d{2,4})', texto, re.IGNORECASE):
        mes = meses_abrev.get(match.group(1).lower(), "01")
        ano = match.group(2)
        if len(ano) == 2:
            ano = f"20{ano}"
        # Último dia do mês
        import calendar
        ultimo_dia = calendar.monthrange(int(ano), int(mes))[1]
        resultados.append({
            "data": f"{ultimo_dia}/{mes}/{ano}",
            "original": match.group(0),
            "valida": False,  # Mês/ano é vago — precisa data exata
        })

    # Detectar prazos vagos
    texto_lower = texto.lower()
    for prazo_vago in PRAZOS_VAGOS:
        if prazo_vago in texto_lower:
            resultados.append({
                "data": None,
                "original": prazo_vago,
                "valida": False,
            })

    return resultados


def _extrair_responsavel(texto: str) -> Optional[str]:
    """Tenta extrair um responsável válido do texto."""
    texto_lower = texto.lower()
    for nome in NOMES_RESPONSAVEIS:
        if nome in texto_lower:
            return nome.capitalize()
    return None


def _extrair_tema(texto: str) -> str:
    """Identifica o tema principal do trecho."""
    texto_lower = texto.lower()
    for chave, tema in TEMAS_CONHECIDOS.items():
        if chave in texto_lower:
            return tema
    return "Geral"


def _extrair_valor_financeiro(texto: str) -> Optional[str]:
    """Extrai valores financeiros mencionados."""
    match = re.search(r'R\$\s*[\d.,]+\s*(MM|mi|mil|milhões|milhao)?', texto, re.IGNORECASE)
    if match:
        return match.group(0).strip()
    return None


def _classificar_trecho(texto: str) -> str:
    """
    Classifica um trecho como pendência, atualização, contexto ou consulta.
    """
    texto_lower = texto.lower()

    # Verificar se é consulta
    if any(cmd in texto_lower for cmd in ["minhas", "resumo", "detalhar", "por prazo", "por responsavel"]):
        return "consulta"

    # Contar indicadores
    score_pendencia = 0
    score_contexto = 0

    for palavra in PALAVRAS_ACAO:
        if palavra in texto_lower:
            score_pendencia += 1

    for palavra in PALAVRAS_CONTEXTO:
        if palavra in texto_lower:
            score_contexto += 1

    # Presença de datas futuras indica pendência
    datas = _extrair_datas(texto)
    if datas:
        score_pendencia += 2

    # Palavras de futuro
    if any(p in texto_lower for p in ["será", "serão", "pretendemos", "vamos", "iremos", "previsão"]):
        score_pendencia += 1

    # Decisão
    if score_pendencia > score_contexto:
        return "pendencia"
    elif score_contexto > 0 and score_pendencia == 0:
        return "contexto"
    elif score_pendencia > 0:
        return "pendencia"
    else:
        return "contexto"


def _extrair_proximo_passo(texto: str) -> Optional[str]:
    """Tenta extrair o próximo passo do texto."""
    # Padrões comuns
    padroes = [
        r'(?:objetivo de|meta de|pretendemos)\s+(.+?)(?:\.|$)',
        r'(?:previsão de|previsão para)\s+(.+?)(?:\.|$)',
        r'(?:apresentar|entregar|concluir|finalizar|enviar)\s+(.+?)(?:\.|$)',
    ]
    for padrao in padroes:
        match = re.search(padrao, texto, re.IGNORECASE)
        if match:
            passo = match.group(0).strip().rstrip(".")
            if len(passo) > 10:  # Evitar resultados muito curtos
                return passo[:200]
    return None


def _extrair_titulo(texto: str, tema: str) -> str:
    """Gera um título curto para o trecho."""
    # Pegar primeira frase ou até o primeiro :
    if ":" in texto:
        titulo = texto.split(":")[0].strip()
    else:
        # Primeira frase
        titulo = texto.split(".")[0].strip()

    # Limitar tamanho
    if len(titulo) > 80:
        titulo = titulo[:77] + "..."

    if len(titulo) < 5:
        titulo = tema

    return titulo


def processar_fallback(texto: str, autor: Optional[str] = None) -> dict:
    """
    Processa mensagem usando regex e heurísticas.
    Retorna formato compatível com o motor Gemini.
    """
    # Segmentar a mensagem
    from app.nlp_engine import _segmentar_mensagem
    segmentos = _segmentar_mensagem(texto)

    itens = []
    ano_atual = date.today().year

    for segmento in segmentos:
        if len(segmento.strip()) < 10:  # Ignorar segmentos muito curtos
            continue

        tipo = _classificar_trecho(segmento)
        tema = _extrair_tema(segmento)
        responsavel = _extrair_responsavel(segmento) or (autor if autor else None)
        datas = _extrair_datas(segmento)
        proximo_passo = _extrair_proximo_passo(segmento)
        impacto = _extrair_valor_financeiro(segmento)
        titulo = _extrair_titulo(segmento, tema)

        # Determinar prazo
        prazo = None
        prazo_valido = False
        prazo_original = None

        if datas:
            # Usar primeira data válida encontrada
            for d in datas:
                if d["valida"]:
                    prazo = d["data"]
                    prazo_valido = True
                    prazo_original = d["original"]
                    break
            if not prazo:
                # Há datas mas nenhuma válida
                prazo_original = datas[0]["original"]
                prazo_valido = False

        # Determinar prioridade
        prioridade = "media"
        texto_lower = segmento.lower()
        if any(p in texto_lower for p in ["urgente", "crítico", "crítica", "imediato"]):
            prioridade = "critica"
        elif any(p in texto_lower for p in ["importante", "relevante", "atenção", "reforço"]):
            prioridade = "alta"

        # Determinar risco
        risco = None
        if any(p in texto_lower for p in ["risco", "pressão", "inadimplência", "bloqueado"]):
            risco = "alto"
        elif any(p in texto_lower for p in ["atenção", "demandando"]):
            risco = "medio"

        itens.append({
            "tipo": tipo,
            "titulo": titulo,
            "descricao": segmento.strip(),
            "responsavel": responsavel,
            "tema": tema,
            "prioridade": prioridade,
            "prazo": prazo,
            "prazo_valido": prazo_valido,
            "prazo_original": prazo_original,
            "proximo_passo": proximo_passo,
            "impacto_financeiro": impacto,
            "risco": risco,
            "precisa_decisao_conselho": False,
        })

    return {"itens": itens}

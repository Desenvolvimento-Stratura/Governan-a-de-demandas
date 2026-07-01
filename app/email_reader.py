"""
Leitor de emails via Microsoft Graph API.
Acessa a caixa conselho@stratura.com.br usando OAuth2 (client credentials)
e retorna emails de um período específico.
"""

import logging
from datetime import datetime
from typing import Optional

import httpx  # Cliente HTTP assíncrono — usado para chamar a API do Microsoft Graph

from app.config import MS_CLIENT_ID, MS_TENANT_ID, MS_CLIENT_SECRET, MS_MAILBOX

logger = logging.getLogger(__name__)

# URL base da API do Microsoft Graph — todas as chamadas partem daqui
GRAPH_BASE = "https://graph.microsoft.com/v1.0"


async def _obter_token() -> Optional[str]:
    """
    Obtém um token de acesso (Bearer) do Azure AD via client credentials.

    O fluxo client credentials não precisa de login de usuário — usa as credenciais
    do aplicativo registrado no Azure (client_id + client_secret) para autenticar.

    Retorna o token como string, ou None se falhar.
    """
    # URL do endpoint de autenticação do tenant específico
    url = f"https://login.microsoftonline.com/{MS_TENANT_ID}/oauth2/v2.0/token"

    # Parâmetros do POST de autenticação
    payload = {
        "grant_type":    "client_credentials",  # Tipo de autenticação sem usuário
        "client_id":     MS_CLIENT_ID,           # ID do app registrado no Azure
        "client_secret": MS_CLIENT_SECRET,       # Senha do app (VALOR, não o ID do segredo!)
        "scope":         "https://graph.microsoft.com/.default",  # Acesso padrão ao Graph
    }

    async with httpx.AsyncClient() as client:
        resp = await client.post(url, data=payload, timeout=15)

        if resp.status_code != 200:
            # Erro comum: AADSTS7000215 = client_secret está com o ID em vez do valor
            logger.error(f"❌ Erro ao obter token: {resp.text}")
            return None

        # Extrai o access_token da resposta JSON
        return resp.json().get("access_token")


async def buscar_emails(
    data_inicio: str,
    data_fim: str,
    max_emails: int = 50,
) -> list[dict]:
    """
    Busca emails da caixa MS_MAILBOX no período informado via Microsoft Graph.

    Args:
        data_inicio: Data inicial no formato dd/mm/yyyy
        data_fim:    Data final no formato dd/mm/yyyy
        max_emails:  Limite máximo de emails retornados (padrão: 50)

    Returns:
        Lista de dicts, cada um com: id, assunto, remetente, nome, data, corpo
    """
    # Verifica se todas as credenciais estão configuradas no .env
    if not all([MS_CLIENT_ID, MS_TENANT_ID, MS_CLIENT_SECRET, MS_MAILBOX]):
        logger.error("❌ Credenciais Microsoft Graph não configuradas")
        return []

    # Obtém o token de acesso — necessário em cada requisição
    token = await _obter_token()
    if not token:
        return []

    # Converte as datas do formato brasileiro (dd/mm/yyyy) para ISO 8601 (yyyy-mm-ddTHH:MM:SSZ)
    # que é o formato exigido pelo filtro da API do Microsoft Graph
    try:
        dt_inicio = datetime.strptime(data_inicio, "%d/%m/%Y")
        dt_fim    = datetime.strptime(data_fim,    "%d/%m/%Y")
        dt_fim    = dt_fim.replace(hour=23, minute=59, second=59)  # Inclui o dia inteiro
    except ValueError:
        logger.error(f"❌ Formato de data inválido: {data_inicio} / {data_fim}")
        return []

    iso_inicio = dt_inicio.strftime("%Y-%m-%dT%H:%M:%SZ")
    iso_fim    = dt_fim.strftime("%Y-%m-%dT%H:%M:%SZ")

    # Monta a URL com filtro de período e seleção de campos
    # Nota: $orderby removido pois causa conflito com $filter no Graph API
    url = (
        f"{GRAPH_BASE}/users/{MS_MAILBOX}/messages"
        f"?$filter=receivedDateTime ge {iso_inicio} and receivedDateTime le {iso_fim}"
        f"&$top={max_emails}"
        f"&$select=id,subject,from,receivedDateTime,body,bodyPreview"
    )

    headers = {
        "Authorization": f"Bearer {token}",
        # Solicita o corpo do email em texto puro — evita ter que parsear HTML
        "Prefer": "outlook.body-content-type='text'",
    }

    async with httpx.AsyncClient() as client:
        resp = await client.get(url, headers=headers, timeout=30)

    if resp.status_code != 200:
        logger.error(f"❌ Erro ao buscar emails: {resp.status_code} — {resp.text[:300]}")
        return []

    # Extrai a lista de emails da resposta JSON (campo "value")
    emails_raw = resp.json().get("value", [])
    logger.info(f"📧 {len(emails_raw)} emails encontrados no período {data_inicio} → {data_fim}")

    # Normaliza cada email para um formato simples e limpo
    emails = []
    for e in emails_raw:
        # Tenta pegar o corpo completo; fallback para o preview (primeiros 255 chars)
        corpo = e.get("body", {}).get("content", "") or e.get("bodyPreview", "")

        # Se o corpo vier em HTML (pode acontecer mesmo com o Prefer header),
        # remove todas as tags HTML com regex
        if e.get("body", {}).get("contentType") == "html":
            import re
            corpo = re.sub(r"<[^>]+>", " ", corpo)     # Remove tags HTML
            corpo = re.sub(r"\s+", " ", corpo).strip()  # Normaliza espaços

        emails.append({
            "id":        e.get("id", ""),         # ID único do email no Graph — usado para deduplicação
            "assunto":   e.get("subject", "(sem assunto)"),
            "remetente": e.get("from", {}).get("emailAddress", {}).get("address", ""),
            "nome":      e.get("from", {}).get("emailAddress", {}).get("name", ""),
            "data":      e.get("receivedDateTime", ""),
            "corpo":     corpo[:3000],  # Limita a 3000 chars para não estourar o contexto do Gemini
        })

    return emails

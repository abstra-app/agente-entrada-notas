# tasklet_classificar_tipo_de_link.py
from abstra.tasks import get_trigger_task, send_task
import re
from typing import List, Dict, Tuple, Any, Set
from urllib.parse import urlparse, parse_qsl, urlunparse, urlencode
from dataclasses import dataclass, field, field

print("🔎 Tasklet de classificação de link iniciado...")

# =========================
# Configurações organizadas
# =========================

@dataclass
class ClassificadorConfig:
    """Configurações do classificador de links"""
    dominios_omie: Tuple[str, ...] = ("omie.com",)
    dominios_conta_azul: Tuple[str, ...] = ("contaazul",)
    dominios_brudam: Tuple[str, ...] = ("brudam.app.br","brudam.com.br")
    dominios_jira: Tuple[str, ...] = ("atlassian.net",)
    
    assinaturas_arquivo: Tuple[str, ...] = (
        "barueri.sp.gov.br/nfe/wfimagemNota.aspx",
        "accesstage.com.br/boleto",
        "enotasgw.com.br/file",
        "consulta.invoicy.com.br",
    )
    
    palavras_arquivo: Tuple[str, ...] = (
        "nota", "boleto", "notafiscal", "invoice", "invoicy",
        "fatura", "recibo", "nfe", "nfse", "danfe", "danfse",
        "cobranca", "receipt", "payment", "pagamento", "cobrança",
        "granatum", "netsuite", "sap", "asaas", "trello"
    )
    
    tracking_params_prefix: Tuple[str, ...] = ("utm_",)
    tracking_params_exact: Set[str] = field(default_factory=lambda: {"gclid", "fbclid", "mc_cid", "mc_eid"})

# Instância de configuração
config = ClassificadorConfig()

# =========================
# Constantes / Assinaturas
# =========================

# Regex compiladas para melhor performance
REGEX_ARQUIVO = re.compile(
    r"(" + "|".join(map(re.escape, config.palavras_arquivo)) + r")",
    flags=re.IGNORECASE
)

REGEX_OMIE = re.compile(
    r"(" + "|".join(map(re.escape, config.dominios_omie)) + r")",
    flags=re.IGNORECASE
)

REGEX_CONTA_AZUL = re.compile(
    r"(" + "|".join(map(re.escape, config.dominios_conta_azul)) + r")",
    flags=re.IGNORECASE
)

REGEX_BRUDAM = re.compile(
    r"(" + "|".join(map(re.escape, config.dominios_brudam)) + r")",
    flags=re.IGNORECASE
)

REGEX_JIRA = re.compile(
    r"(" + "|".join(map(re.escape, config.dominios_jira)) + r")",
    flags=re.IGNORECASE
)


# =========================
# Utilidades
# =========================

def gerar_chave_normalizada(url: str) -> str:
    """
    Gera uma 'chave normalizada' para comparar links e remover duplicados.
    - Deixa host em minúsculas
    - Remove barra final redundante
    - Remove parâmetros de tracking comuns
    """
    try:
        parsed = urlparse(url)
    except Exception as e:
        print(f"Erro ao fazer parse da URL '{url}': {e}")
        return url

    scheme = parsed.scheme
    netloc = (parsed.netloc or "").lower()

    path = parsed.path or ""
    if path != "/" and path.endswith("/"):
        path = path[:-1]

    # Remove apenas parâmetros de tracking
    original_qs = parse_qsl(parsed.query, keep_blank_values=True)
    filtrados = []
    for k, v in original_qs:
        k_lower = k.lower()
        if k_lower in config.tracking_params_exact:
            continue
        if any(k_lower.startswith(pref) for pref in config.tracking_params_prefix):
            continue
        filtrados.append((k, v))

    query = urlencode(filtrados, doseq=True)

    fragment = ""  # fragmento geralmente não importa

    return urlunparse((scheme, netloc, path, parsed.params, query, fragment)) or url


def remover_duplicados(links: List[str]) -> Tuple[List[str], int]:
    """
    Remove duplicados preservando a ordem, usando chave normalizada só para comparar.
    Retorna (links_unicos, total_removidos)
    Otimizado para evitar chamada dupla de gerar_chave_normalizada.
    """
    vistos: Set[str] = set()
    unicos: List[str] = []
    
    for link in links:
        chave = gerar_chave_normalizada(link)
        if chave not in vistos:
            vistos.add(chave)
            unicos.append(link)  # mantém o original para envio
    
    return unicos, max(0, len(links) - len(unicos))


def extrair_links(payload: Dict[str, Any]) -> List[str]:
    """
    Aceita:
      - {"links": ["...", "..."]}
      - {"link": "..."}
      - Qualquer outro caso → []
    """
    if not isinstance(payload, dict):
        print("Payload não é um dicionário")
        return []

    if "links" in payload and isinstance(payload["links"], list):
        return [str(x) for x in payload["links"] if x]

    if "link" in payload and payload["link"]:
        return [str(payload["link"])]

    return []


def contem_padrao_regex(regex_pattern: re.Pattern, texto: str) -> bool:
    """
    Verifica se o texto contém um padrão usando regex compilada.
    Mais eficiente que múltiplas verificações substring.
    """
    return bool(regex_pattern.search(texto or ""))


# =========================
# Classificador
# =========================

def classificar_email(links: List[str]) -> str:
    """
    Classifica o email inteiro baseado na presença de links específicos.
    Prioridade: conta_azul > omie > brudam > jira > arquivo > outro
    """
    if not links:
        return "outro"
    
    # Verifica na ordem de prioridade
    if any(contem_padrao_regex(REGEX_CONTA_AZUL, link) for link in links):
        return "conta_azul"
    if any(contem_padrao_regex(REGEX_OMIE, link) for link in links):
        return "omie"
    if any(contem_padrao_regex(REGEX_BRUDAM, link) for link in links):
        return "brudam"
    if any(contem_padrao_regex(REGEX_JIRA, link) for link in links):
        return "jira"
    
    # Verifica assinaturas de arquivo
    for link in links:
        link_lower = link.lower()
        for assinatura in config.assinaturas_arquivo:
            if assinatura.lower() in link_lower:
                return "arquivo"
    
    # Verifica palavras-chave de arquivo usando regex compilada
    if any(REGEX_ARQUIVO.search(link) for link in links):
        return "arquivo"
    
    return "outro"


# =========================
# Execução principal
# =========================

task = get_trigger_task()
payload = task.payload if task else {}
links = extrair_links(payload)

# Log do payload recebido para debug
print(f"📦 Payload recebido: {payload}")
print(f"📧 Email de: {payload.get('email_from', 'N/A')}")
print(f"📋 Assunto: {payload.get('email_subject', 'N/A')}")
print(f"🔖 Identificador: {payload.get('identificador_processo', 'N/A')}")
print(f"📅 Data recebimento: {payload.get('data_recebimento', 'N/A')}")
print(f"📎 Tem anexos: {payload.get('tem_anexos', 'N/A')}")
print(f"📁 Total arquivos processáveis: {payload.get('total_arquivos_processaveis', 'N/A')}")

print(f"📥 Links recebidos (bruto): {len(links)}")
for i, lk in enumerate(links, start=1):
    print(f"  [{i}] {lk}")

links_unicos, removidos = remover_duplicados(links)
print(f"🧹 Duplicados removidos: {removidos}; únicos: {len(links_unicos)}")

if not links_unicos:
    print("⚠️ Nenhum link válido encontrado. Encerrando.")
    if task:
        task.complete()
    print("🏁 Tasklet concluído.")
else:
    # Classifica o email inteiro baseado nos links
    tipo_email = classificar_email(links_unicos)
    print(f"� Email classificado como: {tipo_email}")
    print(f"🔗 Todos os links ({len(links_unicos)}):")
    for i, link in enumerate(links_unicos, start=1):
        print(f"  [{i}] {link}")
    
    # Cria o payload final com todo o payload original + links únicos
    payload_final = {
        **payload,  # Todo o payload original
        "links": links_unicos  # Substitui os links pelos únicos (sem duplicados)
    }
    
    send_task(tipo_email, payload_final)
    print(f"✅ Task enviada → tipo='{tipo_email}', {len(links_unicos)} links únicos")
    
    if task:
        task.complete()
    print("🏁 Tasklet concluído.")

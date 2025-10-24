from abstra.tasks import get_trigger_task, send_task
from abstra.files import get_persistent_dir
from abstra.connectors import run_connection_action
import shutil
import time
import requests
import os
import re
import glob
import traceback
import unicodedata
from datetime import datetime
from urllib.parse import urlparse
from pathlib import Path

# ========================= CONFIGURAÇÕES =========================
CONFIG = {
    'timeout': 30,
    'timeout_download': 60,
    'max_tentativas': 3,
    'max_redirects': 10,
    'backoff_multiplier': 2,
    'user_agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36'
}

def normalize_to_ascii(text: str) -> str:
    text = text.replace('\ufffd', 'A')
    # Normalize to NFKD form and remove combining marks
    nfkd = unicodedata.normalize('NFKD', text)
    return ''.join([c for c in nfkd if not unicodedata.combining(c)])

# Selenium imports with fallback
try:
    from seleniumwire import webdriver
    SELENIUM_WIRE_AVAILABLE = True
    print("Usando Selenium Wire para capturar requisições")
except ImportError as e:
    print(f"Selenium Wire não disponível: {e}")
    print("Usando Selenium normal com abordagem alternativa")
    from selenium import webdriver
    SELENIUM_WIRE_AVAILABLE = False

from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC

# Import para conversão de imagem para PDF
try:
    from PIL import Image
    PIL_AVAILABLE = True
    print("Pillow disponível para conversão de imagem para PDF")
except ImportError as e:
    PIL_AVAILABLE = False
    print(f"Pillow não disponível: {e} - conversão de imagem para PDF não funcionará")

# Import para manipulação de ZIP
import zipfile
import io

def imagem_para_pdf(caminho_imagem, caminho_pdf=None, eh_prefeitura=False):
    """
    Converte uma imagem (JPG/PNG/GIF) em PDF.
    Args:
        caminho_imagem (str): Caminho da imagem de entrada
        caminho_pdf (str): Caminho do PDF de saída (opcional)
        eh_prefeitura (bool): Se True, usa DPI alto para melhor OCR
    Returns:
        str: Caminho do PDF gerado ou None se falhou
    """
    print(f"🔄 Convertendo imagem para PDF: {caminho_imagem}")
    
    if not PIL_AVAILABLE:
        print("❌ Pillow não está disponível. Instale com: pip install Pillow")
        return None
    
    if not caminho_pdf:
        caminho_pdf = os.path.splitext(caminho_imagem)[0] + ".pdf"
    
    try:
        with Image.open(caminho_imagem) as img:
            # Converter para RGB se necessário
            if img.mode != "RGB":
                print(f"🔄 Convertendo imagem de {img.mode} para RGB")
                img = img.convert("RGB")
            
            # Usar DPI alto especialmente para documentos de prefeitura (melhor para OCR)
            dpi_value = 800 if eh_prefeitura else 500
            print(f"🎯 Usando DPI {dpi_value} para {'prefeitura' if eh_prefeitura else 'documento comum'}")
            
            # Salvar como PDF com alta resolução
            img.save(caminho_pdf, "PDF", resolution=float(dpi_value), quality=98, optimize=True)
            
        # Verificar se o PDF foi criado com sucesso
        if os.path.exists(caminho_pdf) and os.path.getsize(caminho_pdf) > 0:
            file_size = os.path.getsize(caminho_pdf)
            print(f"✅ PDF gerado com sucesso: {caminho_pdf} ({file_size} bytes)")
            return caminho_pdf
        else:
            print(f"❌ PDF não foi criado ou está vazio: {caminho_pdf}")
            return None
            
    except Exception as e:
        print(f"❌ Erro ao converter imagem para PDF: {e}")
        traceback.print_exc()
        return None

def eh_imagem_logo_ou_icone(file_content, link_original):
    """
    Verifica se uma imagem é provavelmente um logo/ícone e não um documento.
    Args:
        file_content (bytes): Conteúdo da imagem
        link_original (str): URL original para análise de contexto
    Returns:
        bool: True se for provavelmente logo/ícone, False caso contrário
    """
    if not PIL_AVAILABLE:
        return False
    
    try:
        from io import BytesIO
        with Image.open(BytesIO(file_content)) as img:
            width, height = img.size
            file_size = len(file_content)
            
            # Critérios para identificar logos/ícones:
            
            # 1. Imagens muito pequenas (ícones)
            if width < 200 or height < 200:
                print(f"🚫 IMAGEM REJEITADA: Muito pequena ({width}x{height}) - provável ícone")
                return True
            
            # 2. Imagens quadradas pequenas (logos típicos)
            if width == height and width < 400:
                print(f"🚫 IMAGEM REJEITADA: Quadrada e pequena ({width}x{height}) - provável logo")
                return True
            
            # 3. Arquivo muito pequeno (menos de 50KB) para ser documento
            if file_size < 50000:
                print(f"🚫 IMAGEM REJEITADA: Arquivo muito pequeno ({file_size} bytes) - provável logo/ícone")
                return True
            
            # 4. URLs que claramente apontam para logos/assets
            url_lower = link_original.lower()
            logo_indicators = ['logo', 'icon', 'favicon', 'asset', 'img/common', 'static', 'brand', 'header', 'footer']
            if any(indicator in url_lower for indicator in logo_indicators):
                print(f"🚫 IMAGEM REJEITADA: URL indica logo/ícone ({link_original})")
                return True
            
            # 5. Proporções muito horizontais ou verticais (banners/headers)
            aspect_ratio = width / height
            if aspect_ratio > 4 or aspect_ratio < 0.25:
                print(f"🚫 IMAGEM REJEITADA: Proporção inadequada para documento ({width}x{height}, ratio: {aspect_ratio:.2f})")
                return True
            
            print(f"✅ IMAGEM APROVADA: Características compatíveis com documento ({width}x{height}, {file_size} bytes)")
            return False
            
    except Exception as e:
        print(f"⚠️ Erro ao analisar imagem: {e} - processando por segurança")
        return False

def detectar_tipo_arquivo_omie(conteudo_bytes, extensao=""):
    """Detecta o tipo de arquivo baseado no magic number/signature para Omie"""
    if not conteudo_bytes:
        return 'outros'
    
    # Magic numbers conhecidos
    if conteudo_bytes.startswith(b'PK\x03\x04') or conteudo_bytes.startswith(b'PK\x05\x06'):
        return 'zip'
    elif conteudo_bytes.startswith(b'%PDF'):
        return 'pdf'
    elif conteudo_bytes.startswith(b'<?xml') or b'<xml' in conteudo_bytes[:100]:
        return 'xml'
    elif extensao == '.xml':
        return 'xml'
    elif extensao == '.pdf':
        return 'pdf'
    elif extensao == '.zip':
        return 'zip'
    else:
        return 'outros'

def analisar_conteudo_zip_omie(conteudo_bytes):
    """
    Analisa o conteúdo de um arquivo ZIP e determina o tipo predominante dos arquivos internos.
    Especializado para arquivos de cobrança do Omie.
    
    Args:
        conteudo_bytes: bytes do arquivo ZIP
        
    Returns:
        dict com informações sobre o conteúdo:
        {
            'tipo_predominante': 'xml', 'pdf' ou 'misto',
            'arquivos': lista de arquivos encontrados,
            'estatisticas': contadores por tipo,
            'arquivos_finais': lista de arquivos após extração recursiva
        }
    """
    try:
        # Criar objeto ZIP a partir dos bytes
        zip_buffer = io.BytesIO(conteudo_bytes)
        
        with zipfile.ZipFile(zip_buffer, 'r') as zip_file:
            arquivos_info = []
            arquivos_finais = []
            contadores = {'xml': 0, 'pdf': 0, 'outros': 0}
            
            # Listar todos os arquivos no ZIP
            for arquivo_zip in zip_file.namelist():
                # Pular diretórios
                if arquivo_zip.endswith('/'):
                    continue
                
                print(f"🔍 Arquivo no ZIP de cobrança: {arquivo_zip}")
                
                # Ler conteúdo do arquivo
                conteudo_arquivo = zip_file.read(arquivo_zip)
                
                # Determinar tipo baseado na extensão e conteúdo
                extensao = Path(arquivo_zip).suffix.lower()
                tipo_arquivo = detectar_tipo_arquivo_omie(conteudo_arquivo, extensao)
                
                print(f"   - Tipo detectado: {tipo_arquivo}")
                
                if tipo_arquivo == 'zip':
                    # É um ZIP aninhado, analisar recursivamente
                    print(f"   🔄 ZIP aninhado detectado! Analisando conteúdo...")
                    sub_analise = analisar_conteudo_zip_omie(conteudo_arquivo)
                    
                    if sub_analise and sub_analise.get('arquivos_finais'):
                        # Adicionar arquivos finais do ZIP aninhado
                        for arquivo_final in sub_analise['arquivos_finais']:
                            arquivos_finais.append({
                                'nome': arquivo_final['nome'],
                                'tipo': arquivo_final['tipo'],
                                'conteudo': arquivo_final['conteudo'],
                                'tamanho': arquivo_final['tamanho'],
                                'zip_origem': arquivo_zip
                            })
                            # Contar para estatísticas
                            if arquivo_final['tipo'] in contadores:
                                contadores[arquivo_final['tipo']] += 1
                            else:
                                contadores['outros'] += 1
                    
                    arquivos_info.append({
                        'nome': arquivo_zip,
                        'tipo': tipo_arquivo,
                        'extensao': extensao,
                        'zip_aninhado': True,
                        'conteudo_zip': sub_analise
                    })
                else:
                    # É um arquivo final
                    arquivos_finais.append({
                        'nome': arquivo_zip,
                        'tipo': tipo_arquivo,
                        'conteudo': conteudo_arquivo,
                        'tamanho': len(conteudo_arquivo),
                        'zip_origem': None
                    })
                    
                    # Contar para estatísticas
                    if tipo_arquivo in contadores:
                        contadores[tipo_arquivo] += 1
                    else:
                        contadores['outros'] += 1
                    
                    arquivos_info.append({
                        'nome': arquivo_zip,
                        'tipo': tipo_arquivo,
                        'extensao': extensao,
                        'zip_aninhado': False
                    })
            
            # Determinar tipo predominante baseado nos arquivos finais
            total_arquivos = sum(contadores.values())
            if total_arquivos == 0:
                tipo_predominante = 'outros'
            elif contadores['pdf'] > contadores['xml'] and contadores['pdf'] > contadores['outros']:
                tipo_predominante = 'pdf'  # Para cobrança, priorizamos PDF
            elif contadores['xml'] > contadores['pdf'] and contadores['xml'] > contadores['outros']:
                tipo_predominante = 'xml'
            elif contadores['xml'] > 0 and contadores['pdf'] > 0:
                tipo_predominante = 'misto'
            else:
                tipo_predominante = 'outros'
            
            resultado = {
                'tipo_predominante': tipo_predominante,
                'arquivos': arquivos_info,
                'arquivos_finais': arquivos_finais,
                'estatisticas': contadores,
                'total_arquivos': total_arquivos
            }
            
            print(f"📊 Análise do ZIP de cobrança completa:")
            print(f"   - Tipo predominante: {tipo_predominante}")
            print(f"   - Total de arquivos finais: {len(arquivos_finais)}")
            print(f"   - XML: {contadores['xml']}, PDF: {contadores['pdf']}, Outros: {contadores['outros']}")
            
            return resultado
            
    except zipfile.BadZipFile:
        print("❌ Arquivo não é um ZIP válido")
        return None
    except Exception as e:
        print(f"❌ Erro ao analisar ZIP: {e}")
        return None

def salvar_arquivos_finais_omie(arquivos_finais, pasta_destino, identificador_processo="unknown"):
    """
    Salva os arquivos finais extraídos da análise recursiva do ZIP.
    Especializada para arquivos de cobrança do Omie.
    
    Args:
        arquivos_finais: lista de arquivos finais da análise
        pasta_destino: diretório onde salvar os arquivos
        identificador_processo: ID do processo para nomear os arquivos
        
    Returns:
        lista de informações dos arquivos salvos
    """
    arquivos_salvos = []
    
    try:
        for i, arquivo_info in enumerate(arquivos_finais):
            nome_original = arquivo_info['nome']
            tipo_arquivo = arquivo_info['tipo']
            conteudo = arquivo_info['conteudo']
            
            print(f"💾 Salvando arquivo final de cobrança: {nome_original} (tipo: {tipo_arquivo})")
            
            # Gerar nome único para o arquivo baseado no tipo
            extensao = Path(nome_original).suffix or f".{tipo_arquivo}"
            
            if tipo_arquivo == 'pdf':
                nome_salvo = f"omie_cobranca_{identificador_processo}_{i+1}{extensao}"
            else:
                nome_salvo = f"omie_{tipo_arquivo}_{identificador_processo}_{i+1}{extensao}"
            
            # Salvar arquivo
            caminho_salvo = pasta_destino / nome_salvo
            with open(caminho_salvo, 'wb') as arquivo_salvo:
                arquivo_salvo.write(conteudo)
            
            print(f"✅ Arquivo salvo: {caminho_salvo}")
            print(f"   - Tamanho: {len(conteudo)} bytes")
            print(f"   - Tipo: {tipo_arquivo}")
            
            arquivos_salvos.append({
                'caminho': str(caminho_salvo),
                'nome': nome_salvo,
                'tipo': tipo_arquivo,
                'tamanho': len(conteudo),
                'nome_original_zip': nome_original,
                'zip_origem': arquivo_info.get('zip_origem')
            })
        
        print(f"🎉 {len(arquivos_salvos)} arquivos finais de cobrança salvos com sucesso!")
        return arquivos_salvos
        
    except Exception as e:
        print(f"❌ Erro ao salvar arquivos finais: {e}")
        return []

def processar_arquivo_zip_cobranca(file_content, pasta_destino, payload_task_recebido):
    """
    Processa um arquivo ZIP de cobrança, extraindo PDFs/XMLs internos.
    
    Args:
        file_content (bytes): Conteúdo do arquivo ZIP
        pasta_destino (Path): Pasta de destino para os arquivos
        payload_task_recebido (dict): Payload original da task
        
    Returns:
        list: Lista de arquivos processados ou None se falhou
    """
    try:
        print(f"🔄 Processando ZIP de cobrança...")
        
        # Analisar o conteúdo do ZIP
        analise_zip = analisar_conteudo_zip_omie(file_content)
        
        if not analise_zip:
            print(f"❌ Não foi possível analisar o ZIP de cobrança")
            return None
        
        tipo_predominante = analise_zip['tipo_predominante']
        total_arquivos = analise_zip['total_arquivos']
        
        print(f"📊 ZIP de cobrança analisado:")
        print(f"   - Tipo predominante: {tipo_predominante}")
        print(f"   - Total de arquivos: {total_arquivos}")
        
        # Se há arquivos úteis no ZIP, extrair
        if tipo_predominante in ['pdf', 'xml', 'misto'] and total_arquivos > 0:
            
            identificador_processo = payload_task_recebido.get('identificador_processo', 'unknown')
            
            # Salvar arquivos finais
            arquivos_salvos = salvar_arquivos_finais_omie(
                analise_zip['arquivos_finais'], 
                pasta_destino, 
                identificador_processo
            )
            
            if arquivos_salvos:
                print(f"✅ {len(arquivos_salvos)} arquivos extraídos do ZIP de cobrança")
                return arquivos_salvos
            else:
                print(f"❌ Não foi possível salvar arquivos do ZIP de cobrança")
                return None
        else:
            print(f"⚠️ ZIP de cobrança não contém tipos de arquivo úteis")
            return None
            
    except Exception as e:
        print(f"❌ Erro ao processar ZIP de cobrança: {e}")
        import traceback
        traceback.print_exc()
        return None

print("🔎 Tasklet Baixar via Omie iniciado...")

# ========================= FUNÇÕES AUXILIARES =========================

def extrair_informacoes_do_link(link_original):
    """
    Extrai informações padronizadas de um link (número da nota, CCM, cidade).
    
    Args:
        link_original (str): URL original para extrair informações
        
    Returns:
        dict: Dicionário com numero_nota, ccm, cidade
    """
    numero_nota = None
    ccm = None
    cidade = None
    
    # Tentar extrair número da nota (vários padrões possíveis)
    for padrao in [r'nf=(\d+)', r'nota=(\d+)', r'numero=(\d+)', r'n=(\d+)']:
        match = re.search(padrao, link_original, re.IGNORECASE)
        if match:
            numero_nota = match.group(1)
            break
    
    # Tentar extrair CCM
    match_ccm = re.search(r'ccm=(\d+)', link_original, re.IGNORECASE)
    if match_ccm:
        ccm = match_ccm.group(1)
    
    # Extrair domínio da prefeitura para identificar a cidade
    parsed_url = urlparse(link_original)
    domain_parts = parsed_url.netloc.split('.')
    
    # Tentar identificar a cidade pelo domínio
    if 'sp.gov.br' in parsed_url.netloc:
        cidade = "sao_paulo"
    elif 'rj.gov.br' in parsed_url.netloc:
        cidade = "rio_janeiro"
    elif 'mg.gov.br' in parsed_url.netloc:
        cidade = "minas_gerais"
    elif 'prefeitura' in parsed_url.netloc:
        # Tentar extrair nome da cidade do subdomínio
        for part in domain_parts:
            if part not in ['www', 'nfe', 'nfse', 'prefeitura', 'portal'] and len(part) > 3:
                cidade = part
                break
    
    return {
        "numero_nota": numero_nota,
        "ccm": ccm,
        "cidade": cidade
    }


def buscar_links_com_firecrawl(url):
    """
    Usa Firecrawl para analisar a página e buscar links de PDF/XML diretamente no HTML.
    
    Args:
        url (str): URL para analisar
        
    Returns:
        list: Lista de links de PDF/XML encontrados
    """
    try:
        print(f"🔎 Usando Firecrawl para analisar: {url}")
        
        # Executar scraping com Firecrawl
        result = run_connection_action(
            "firecrawl",
            "post_scrape",
            {
                "url": url,
                "formats": ["html", "links"],
                "onlyMainContent": False,
                "waitFor": 3000,
                "timeout": 30000
            }
        )
        
        print("✓ Firecrawl executado com sucesso")
        
        links_encontrados = []
        
        # Analisar links retornados pelo Firecrawl
        if "data" in result and "links" in result["data"]:
            all_links = result["data"]["links"]
            print(f"📋 Total de links encontrados pelo Firecrawl: {len(all_links)}")
            
            # DEBUG: Mostrar todos os links encontrados
            for i, link in enumerate(all_links, 1):
                if isinstance(link, str):
                    print(f"  Link {i} (string): {link}")
                elif isinstance(link, dict):
                    print(f"  Link {i} (dict): url='{link.get('url', '')}', text='{link.get('text', '')}'")
                else:
                    print(f"  Link {i} (outro): {type(link)} - {link}")
            
            # Filtrar links que podem ser PDFs ou XMLs
            for link in all_links:
                # Verificar se o link é uma string ou um dicionário
                if isinstance(link, str):
                    link_url = link
                    link_text = ""
                elif isinstance(link, dict):
                    link_url = link.get("url", "")
                    link_text = link.get("text", "").lower()
                else:
                    print(f"  ⚠️ Tipo de link não reconhecido: {type(link)} - {link}")
                    continue
                
                # Critérios mais amplos para capturar links relevantes
                is_relevant = (
                    # Links diretos para PDF/XML
                    link_url.lower().endswith('.pdf') or 
                    link_url.lower().endswith('.xml') or
                    'pdf' in link_url.lower() or
                    'xml' in link_url.lower() or
                    # Texto do link
                    'imprimir' in link_text or
                    'download' in link_text or
                    'nfs-e' in link_text or
                    'nota fiscal' in link_text or
                    'visualizar' in link_text or
                    # URLs que podem conter documentos
                    'omie.com' in link_url.lower() or
                    'prefeitura' in link_url.lower() or
                    'nfe.' in link_url.lower() or
                    'nfse' in link_url.lower() or
                    # Parâmetros típicos de NFS-e
                    'ccm=' in link_url.lower() or
                    'nf=' in link_url.lower() or
                    'nota=' in link_url.lower()
                )
                
                if is_relevant:
                    links_encontrados.append({
                        "url": link_url,
                        "text": link_text if isinstance(link, dict) else "",
                        "tipo": "pdf" if "pdf" in link_url.lower() else "xml" if "xml" in link_url.lower() else "link"
                    })
                    print(f"  ✓ Link relevante: {link_text[:50] if link_text else 'sem texto'}... -> {link_url}")
                else:
                    print(f"  ✗ Link não relevante: {link_text[:30] if link_text else 'sem texto'}... -> {link_url[:80]}...")
        
        print(f"🎯 Total de links relevantes encontrados: {len(links_encontrados)}")
        return links_encontrados
        
    except Exception as e:
        print(f"❌ Erro no Firecrawl: {e}")
        print(f"📋 Traceback: {traceback.format_exc()}")
        return []

def criar_estrutura_pastas(data_recebimento=None, identificador_processo=None):
    """
    Cria estrutura de pastas organizada no persistent_dir
    
    Args:
        data_recebimento (str): Data de recebimento da task
        identificador_processo (str): Identificador do processo (thread_id)
        
    Returns:
        Path: Caminho da pasta criada
    """
    try:
        persistent_dir = get_persistent_dir()
        
        # Usar data recebida da task ou data atual como fallback
        if data_recebimento:
            # Assumir que data_recebimento vem no formato que pode ser usado diretamente
            date_str = data_recebimento
        else:
            date_str = datetime.now().strftime("%Y-%m-%d")
            
        # Usar identificador_processo ou fallback
        if identificador_processo:
            thread_id_str = str(identificador_processo)
        else:
            thread_id_str = "omie"
            
        # Criar estrutura: persistent_dir / date_str / thread_id_str
        pasta_destino = persistent_dir / date_str / thread_id_str
        pasta_destino.mkdir(parents=True, exist_ok=True)
        print(f"📁 Estrutura de pastas criada: {pasta_destino}")
        return pasta_destino
    except Exception as e:
        print(f"❌ Erro ao criar estrutura de pastas: {e}")
        return None

def determinar_tipo_arquivo(nome_arquivo, conteudo_path=None):
    """Determina o tipo do arquivo baseado no nome e conteúdo"""
    nome_lower = nome_arquivo.lower()
    
    # Verificar por XML primeiro
    if nome_lower.endswith('.xml'):
        return 'xml'
    
    # Verificar por ZIP (geralmente cobrança)  
    if nome_lower.endswith('.zip'):
        return 'cobranca'
    
    # Verificar por PDF de NFS-e
    if nome_lower.endswith('.pdf'):
        if any(termo in nome_lower for termo in ['nfs-e', 'nfse', 'nota_fiscal_servico']):
            return 'nfse'
        elif any(termo in nome_lower for termo in ['danfe', 'nfe', 'nota_fiscal']):
            return 'nfe'
        elif any(termo in nome_lower for termo in ['cobranca', 'boleto', 'fatura', 'duplicata']):
            return 'cobranca'
        elif any(termo in nome_lower for termo in ['demonstrativo', 'demo']):
            return 'demonstrativo'
        else:
            return 'pdf'
    
    # Outros tipos
    if nome_lower.endswith(('.jpg', '.jpeg', '.png', '.gif')):
        return 'imagem'
    
    return 'outros'

def gerar_nome_arquivo_padronizado(tipo, numero_nota=None, ccm=None, cidade=None, extensao=None):
    """Gera nome de arquivo padronizado baseado no tipo"""
    # Limpar valores padrão indesejados
    if numero_nota in [None, "desconhecida", ""]:
        numero_nota = None
    if ccm in [None, "desconhecido", ""]:
        ccm = None
    if cidade in [None, "prefeitura", "desconhecida", ""]:
        cidade = None
        
    # Construir partes do nome
    if tipo == 'nfse':
        partes = ["NFS-e"]
        if numero_nota:
            partes.append(numero_nota)
        if ccm:
            partes.append(f"ccm{ccm}")
        return f"{'_'.join(partes)}.{extensao or 'pdf'}"
        
    elif tipo == 'xml':
        partes = ["XML_NFS-e"]
        if numero_nota:
            partes.append(numero_nota)
        if ccm:
            partes.append(f"ccm{ccm}")
        return f"{'_'.join(partes)}.{extensao or 'xml'}"
        
    elif tipo == 'nfe':
        partes = ["DANFE"]
        if numero_nota:
            partes.append(numero_nota)
        return f"{'_'.join(partes)}.{extensao or 'pdf'}"
        
    elif tipo == 'cobranca':
        partes = ["Cobranca"]
        if numero_nota:
            partes.append(numero_nota)
        return f"{'_'.join(partes)}.{extensao or 'zip'}"
        
    elif tipo == 'demonstrativo':
        partes = ["Demonstrativo_NFSE"]
        if numero_nota:
            partes.append(numero_nota)
        return f"{'_'.join(partes)}.{extensao or 'pdf'}"
        
    else:
        partes = ["Documento"]
        if numero_nota:
            partes.append(numero_nota)
        return f"{'_'.join(partes)}.{extensao or 'pdf'}"

def baixar_arquivo_com_retry(url, caminho_destino, tipo="PDF"):
    """Faz download de arquivo com retry em caso de falha"""
    for tentativa in range(1, CONFIG['max_tentativas'] + 1):
        try:
            print(f"🔄 Tentativa {tentativa}/{CONFIG['max_tentativas']} de download do {tipo}...")
            headers = {'User-Agent': CONFIG['user_agent']}
            resp = requests.get(url, headers=headers, timeout=CONFIG['timeout_download'])
            resp.raise_for_status()
            
            with open(caminho_destino, "wb") as f:
                f.write(resp.content)
            
            print(f"✅ {tipo} baixado com sucesso: {caminho_destino}")
            return True, resp.headers.get('content-type', 'unknown')
            
        except requests.exceptions.Timeout:
            print(f"⏰ Timeout na tentativa {tentativa}")
        except requests.exceptions.HTTPError as e:
            print(f"🌐 Erro HTTP na tentativa {tentativa}: {e}")
        except requests.exceptions.RequestException as e:
            print(f"🔗 Erro de conexão na tentativa {tentativa}: {e}")
        except Exception as e:
            print(f"❌ Erro inesperado na tentativa {tentativa}: {e}")
        
        if tentativa < CONFIG['max_tentativas']:
            tempo_espera = tentativa * CONFIG['backoff_multiplier']
            print(f"⏳ Aguardando {tempo_espera} segundos antes da próxima tentativa...")
            time.sleep(tempo_espera)
    
    return False, None

def salvar_arquivo_baixado(file_content, content_type, link_original, date_str=None, thread_id_str=None):
    """
    Salva o conteúdo baixado em um arquivo, convertendo imagem para PDF se necessário.
    
    Args:
        file_content (bytes): Conteúdo do arquivo
        content_type (str): Tipo de conteúdo (MIME type)
        link_original (str): URL original para extrair informações do nome
        date_str (str): Data para estrutura de pastas
        thread_id_str (str): ID do thread/processo para estrutura de pastas
        
    Returns:
        str: Caminho do arquivo salvo ou None se falhou
    """
    try:
        # Determinar se foi PDF direto baseado no content-type
        foi_pdf_direto = content_type and 'pdf' in content_type.lower()
        
        # Extrair informações do link para nome do arquivo
        numero_nota = None
        ccm = None
        
        # Tentar extrair número da nota (vários padrões possíveis)
        for padrao in [r'nf=(\d+)', r'nota=(\d+)', r'numero=(\d+)', r'n=(\d+)']:
            match = re.search(padrao, link_original, re.IGNORECASE)
            if match:
                numero_nota = match.group(1)
                break
        
        # Tentar extrair CCM
        match_ccm = re.search(r'ccm=(\d+)', link_original, re.IGNORECASE)
        if match_ccm:
            ccm = match_ccm.group(1)
        
        # Extrair domínio da prefeitura para identificar a cidade
        parsed_url = urlparse(link_original)
        domain_parts = parsed_url.netloc.split('.')
        cidade = None
        
        # Tentar identificar a cidade pelo domínio
        if 'sp.gov.br' in parsed_url.netloc:
            cidade = "sao_paulo"
        elif 'rj.gov.br' in parsed_url.netloc:
            cidade = "rio_janeiro"
        elif 'mg.gov.br' in parsed_url.netloc:
            cidade = "minas_gerais"
        elif 'prefeitura' in parsed_url.netloc:
            # Tentar extrair nome da cidade do subdomínio
            for part in domain_parts:
                if part not in ['www', 'nfe', 'nfse', 'prefeitura', 'gov', 'br', 'com']:
                    cidade = part
                    break
        
        # Usar estrutura de pastas baseada em date_str e thread_id_str se fornecidos
        if date_str and thread_id_str:
            download_dir = os.path.join(get_persistent_dir(), date_str, thread_id_str)
        else:
            download_dir = "downloads"
        os.makedirs(download_dir, exist_ok=True)
        
        # Verificar se é imagem e precisa converter para PDF
        if content_type and 'image' in content_type:
            print(f"\n🔄 IMAGEM DETECTADA: {content_type} (REQUER ANÁLISE)")
            
            # Verificar se é logo/ícone antes de processar
            if eh_imagem_logo_ou_icone(file_content, link_original):
                print("❌ IMAGEM IGNORADA: Identificada como logo/ícone, não será salva como documento")
                return None
            
            print(f"✅ IMAGEM VALIDADA: Processando como documento ({content_type})")
            
            # Salvar imagem temporariamente
            ext = '.jpg' if 'jpeg' in content_type else '.png'
            filename_img = f"NFS-e_{numero_nota}_{cidade}_ccm{ccm}_selenium{ext}"
            filepath_img = os.path.join(download_dir, filename_img)
            
            with open(filepath_img, 'wb') as f:
                f.write(file_content)
            print(f"Imagem da nota baixada: {filepath_img}")
            
            # Converter para PDF
            filename_pdf = f"NFS-e_{numero_nota}_{cidade}_ccm{ccm}_selenium.pdf"
            filepath_pdf = os.path.join(download_dir, filename_pdf)
            pdf_gerado = imagem_para_pdf(filepath_img, filepath_pdf)
            
            if pdf_gerado:
                print(f"✓ PDF gerado a partir da imagem: {pdf_gerado}")
                return pdf_gerado
            else:
                print("✗ Falha ao converter imagem em PDF")
                return None
        else:
            # Salvar como PDF diretamente
            filename = f"NFS-e_{numero_nota}_{cidade}_ccm{ccm}_selenium.pdf"
            filepath = os.path.join(download_dir, filename)
            
            print(f"\n✓ Salvando arquivo como: {filename}")
            print(f"Content-Type detectado: {content_type}")
            
            with open(filepath, 'wb') as f:
                f.write(file_content)
            
            # Verificar se o arquivo foi criado e tem conteúdo
            if os.path.exists(filepath) and os.path.getsize(filepath) > 0:
                file_size = os.path.getsize(filepath)
                if foi_pdf_direto:
                    print(f"✅ PDF DIRETO baixado com sucesso: {filepath} ({file_size} bytes)")
                    print(f"🎯 QUALIDADE MÁXIMA - Sem conversão de imagem!")
                else:
                    print(f"✅ Arquivo baixado com sucesso: {filepath} ({file_size} bytes)")
                return filepath, foi_pdf_direto
            else:
                print(f"✗ Arquivo criado mas está vazio: {filepath}")
                return None, foi_pdf_direto
                
    except Exception as e:
        print(f"✗ Erro ao processar arquivo baixado: {e}")
        try:
            foi_pdf_direto = content_type and 'pdf' in content_type.lower()
            numero_nota = None
            ccm = None
            for padrao in [r'nf=(\d+)', r'nota=(\d+)', r'numero=(\d+)', r'n=(\d+)']:
                match_nf = re.search(padrao, link_original, re.IGNORECASE)
                if match_nf:
                    numero_nota = match_nf.group(1)
                    break
            match_ccm = re.search(r'ccm=(\d+)', link_original, re.IGNORECASE)
            if match_ccm:
                ccm = match_ccm.group(1)
            parsed_url = urlparse(link_original)
            cidade = None
            if 'sp.gov.br' in parsed_url.netloc:
                cidade = "sp"
            elif 'rj.gov.br' in parsed_url.netloc:
                cidade = "rj"
            elif 'mg.gov.br' in parsed_url.netloc:
                cidade = "mg"
            elif 'prefeitura' in parsed_url.netloc:
                cidade = parsed_url.netloc.split('.')[0]
            download_dir = "downloads"
            os.makedirs(download_dir, exist_ok=True)

            # Detecta XML por content-type ou extensão
            if (content_type and 'xml' in content_type.lower()) or (link_original.lower().endswith('.xml')):
                nome_arquivo_final = f"XML_NFS-e_{numero_nota}_{cidade}_ccm{ccm}.xml"
                caminho_arquivo = os.path.join(download_dir, nome_arquivo_final)
                with open(caminho_arquivo, 'wb') as f:
                    f.write(file_content)
                file_size = os.path.getsize(caminho_arquivo)
                payload = {
                    "xml_path": caminho_arquivo,
                    "filename": nome_arquivo_final,
                    "email_from": "",
                    "email_subject": "",
                    "email_body": "",
                    "source": "omie",
                    "original_url": link_original,
                    "content_type_original": content_type,
                    "tipo_detectado": "xml",
                    "foi_conversao": False,
                    "processamento_especial": False,
                    "file_size": file_size
                }
                send_task("xml", payload)
                print(f"📤 Task XML enviada para arquivo: {nome_arquivo_final}")
                return caminho_arquivo

            # Se for imagem, converter para PDF com DPI alto
            if content_type and 'image' in content_type:
                extensao = content_type.split('/')[-1]
                nome_imagem = f"imagem_{numero_nota}_{cidade}_ccm{ccm}.{extensao}"
                caminho_imagem = os.path.join(download_dir, nome_imagem)
                with open(caminho_imagem, 'wb') as f:
                    f.write(file_content)
                # Converter para PDF com DPI alto
                caminho_pdf = os.path.splitext(caminho_imagem)[0] + ".pdf"
                try:
                    with Image.open(caminho_imagem) as img:
                        img.save(caminho_pdf, "PDF", resolution=600)
                    if os.path.exists(caminho_pdf) and os.path.getsize(caminho_pdf) > 0:
                        print(f"✅ PDF convertido com DPI alto: {caminho_pdf}")
                        return caminho_pdf
                    else:
                        print(f"❌ Falha ao converter imagem para PDF: {caminho_pdf}")
                        return None
                except Exception as e:
                    print(f"❌ Erro ao converter imagem para PDF: {e}")
                    return None

            # PDF direto
            if foi_pdf_direto:
                nome_arquivo_final = f"NFS-e_{numero_nota}_{cidade}_ccm{ccm}.pdf"
                caminho_pdf = os.path.join(download_dir, nome_arquivo_final)
                with open(caminho_pdf, 'wb') as f:
                    f.write(file_content)
                print(f"✅ PDF DIRETO baixado com sucesso: {caminho_pdf}")
                return caminho_pdf

            # Outros casos
            print(f"❌ Tipo de arquivo não reconhecido ou não suportado: {content_type}")
            return None
        except Exception as e:
            print(f"✗ Erro ao processar arquivo baixado: {e}")
            print(f"Traceback: {traceback.format_exc()}")
            return
        else:
            print(f"PDF não foi criado ou está vazio: {caminho_pdf}")
            return None
            
    except Exception as e:
        print(f"Erro ao converter imagem para PDF: {e}")
        import traceback
        print(f"Traceback: {traceback.format_exc()}")
        return None

def baixar_pdf_prefeitura(link_prefeitura):
    """
    Baixa o PDF da NFS-e diretamente do site da prefeitura usando estratégias otimizadas.
    PRIORIZA baixar PDF direto primeiro, só converte imagem como último recurso.
    
    Args:
        link_prefeitura (str): URL do PDF da prefeitura
        
    Returns:
        tuple: (caminho_arquivo, foi_pdf_direto) onde foi_pdf_direto é True se o content-type foi PDF
    """
    print(f"Baixando PDF da prefeitura: {link_prefeitura}")
    
    foi_pdf_direto = False
    file_content = None
    content_type = None
    
    # 🎯 ESTRATÉGIA 1: TENTAR BAIXAR PDF DIRETO PRIMEIRO (PRIORIDADE MÁXIMA)
    print("🎯 TENTATIVA 1: Baixar PDF direto (sem conversão)")
    
    # Extrair domínio base para o referer
    parsed_url = urlparse(link_prefeitura)
    base_referer = f"{parsed_url.scheme}://{parsed_url.netloc}/"
    
    strategies_pdf = [
        {
            'name': 'PDF direto - Headers básicos',
            'headers': {
                'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36',
                'Accept': 'application/pdf,text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8'
            },
            'use_session': False,
            'modify_url': False
        },
        {
            'name': 'PDF direto - Com sessão e referer',
            'headers': {
                'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36',
                'Accept': 'application/pdf,text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
                'Referer': base_referer
            },
            'use_session': True,
            'modify_url': False
        }
    ]
    
    # PRIMEIRO: Tentar baixar como PDF direto
    for i, strategy in enumerate(strategies_pdf, 1):
        try:
            print(f"  Tentativa PDF {i}: {strategy['name']}")
            current_url = link_prefeitura
            
            if strategy['use_session']:
                session = requests.Session()
                session.headers.update(strategy['headers'])
                
                # Estabelecer sessão com página principal se for necessário
                try:
                    if 'prefeitura' in current_url or '.gov.br' in current_url:
                        base_url = '/'.join(current_url.split('/')[:3])
                        session.get(base_url, timeout=30)
                        time.sleep(1)
                except:
                    pass
                
                response = session.get(current_url, timeout=30)
            else:
                response = requests.get(current_url, headers=strategy['headers'], timeout=30)
            
            if response.status_code == 200:
                file_content = response.content
                content_type = response.headers.get('content-type', '').lower()
                
                # 🎯 VERIFICAR SE RETORNOU PDF DIRETO (PRIORIDADE MÁXIMA)
                if file_content.startswith(b'%PDF') or 'application/pdf' in content_type:
                    foi_pdf_direto = True
                    content_type = 'application/pdf'
                    print(f"  🎉 SUCESSO! PDF direto encontrado com estratégia {i}")
                    break
                elif file_content.startswith(b'\xff\xd8\xff'):
                    # É imagem, mas vamos continuar tentando outras estratégias para PDF
                    print(f"  ⚠️ Retornou imagem JPEG, continuando busca por PDF...")
                    continue
                elif file_content.startswith(b'\x89PNG'):
                    # É imagem, mas vamos continuar tentando outras estratégias para PDF  
                    print(f"  ⚠️ Retornou imagem PNG, continuando busca por PDF...")
                    continue
                elif file_content.startswith(b'<!DOCTYPE') or file_content.startswith(b'<html'):
                    print(f"  ⚠️ Retornou HTML, continuando...")
                    continue
                else:
                    print(f"  ⚠️ Tipo desconhecido, continuando...")
                    continue
            else:
                print(f"  ❌ Status {response.status_code}")
                continue
                
        except Exception as e:
            print(f"  ❌ Erro na tentativa {i}: {e}")
            continue
    
    # 🔄 ESTRATÉGIA 2: SE NÃO CONSEGUIU PDF, BAIXAR COMO IMAGEM E CONVERTER (FALLBACK)
    if not foi_pdf_direto:
        print("\n🔄 TENTATIVA 2: Baixar como imagem e converter (fallback)")
        
        # Extrair domínio base para o referer
        parsed_url = urlparse(link_prefeitura)
        base_referer = f"{parsed_url.scheme}://{parsed_url.netloc}/"
        
        strategies_img = [
            {
                'name': 'Imagem - Headers básicos',
                'headers': {
                    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36'
                },
                'use_session': False,
                'modify_url': False
            },
            {
                'name': 'Imagem - URL Prefeitura modificada',
                'headers': {
                    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36',
                    'Referer': base_referer
                },
                'use_session': True,
                'modify_url': True
            }
        ]
        
        for i, strategy in enumerate(strategies_img, 1):
            try:
                print(f"  Tentativa Imagem {i}: {strategy['name']}")
                current_url = link_prefeitura
                
                if strategy.get('modify_url') and '.gov.br' in link_prefeitura and 'notaprint.aspx' in link_prefeitura:
                    # Converter para URL da imagem (qualquer prefeitura)
                    current_url = link_prefeitura.replace('notaprint.aspx', 'notaprintimg.aspx')
                    if '&imprimir=1' not in current_url:
                        current_url += '&imprimir=1'
                    
                    # Tentar HTTP em vez de HTTPS
                    if current_url.startswith('https://'):
                        current_url = current_url.replace('https://', 'http://')
                
                if strategy['use_session']:
                    session = requests.Session()
                    session.headers.update(strategy['headers'])
                    
                    # Estabelecer sessão com página principal
                    try:
                        base_url = '/'.join(current_url.split('/')[:3])
                        session.get(base_url, timeout=30)
                        time.sleep(1)
                    except:
                        pass
                    
                    response = session.get(current_url, timeout=30)
                else:
                    response = requests.get(current_url, headers=strategy['headers'], timeout=30)
                
                if response.status_code == 200:
                    file_content = response.content
                    content_type = response.headers.get('content-type', '')
                    
                    # Verificar se é conteúdo válido para imagem
                    if file_content.startswith(b'\xff\xd8\xff'):
                        content_type = 'image/jpeg'
                        print(f"  ✅ Imagem JPEG encontrada!")
                        break
                    elif file_content.startswith(b'\x89PNG'):
                        content_type = 'image/png'
                        print(f"  ✅ Imagem PNG encontrada!")
                        break
                    elif file_content.startswith(b'GIF89a') or file_content.startswith(b'GIF87a'):
                        content_type = 'image/gif'
                        print(f"  ✅ Imagem GIF encontrada!")
                        break
                    elif file_content.startswith(b'%PDF'):
                        content_type = 'application/pdf'
                        foi_pdf_direto = True
                        print(f"  🎉 PDF direto encontrado (inesperado)!")
                        break
                    elif file_content.startswith(b'<!DOCTYPE') or file_content.startswith(b'<html'):
                        print(f"  ⚠️ Retornou HTML, continuando...")
                        continue
                    else:
                        print(f"  ⚠️ Tipo desconhecido, continuando...")
                        continue
                else:
                    print(f"  ❌ Status {response.status_code}")
                    continue
                    
            except Exception as e:
                print(f"  ❌ Erro na tentativa {i}: {e}")
                continue
    
    # Verificar se alguma estratégia funcionou
    if 'file_content' not in locals() or file_content is None:
        print('❌ Falha no download da prefeitura')
        return None, False
    
    print(f'✅ Download bem-sucedido! Tipo: {content_type}')
    
    try:
        # Extrair informações do link usando função auxiliar
        info = extrair_informacoes_do_link(link_prefeitura)
        numero_nota = info["numero_nota"]
        ccm = info["ccm"] 
        cidade = info["cidade"]
        
        download_dir = "downloads"
        os.makedirs(download_dir, exist_ok=True)
        
        # Verificar se é imagem e precisa converter para PDF
        if content_type and 'image' in content_type:
            print(f"\n🔄 IMAGEM DETECTADA: {content_type} (REQUER ANÁLISE)")
            foi_pdf_direto = False
            
            # Verificar se é logo/ícone antes de processar
            if eh_imagem_logo_ou_icone(file_content, link_prefeitura):
                print("❌ IMAGEM IGNORADA: Identificada como logo/ícone, não será salva como documento")
                return None, foi_pdf_direto
            
            print(f"✅ IMAGEM VALIDADA: Processando como documento ({content_type})")
            
            # Salvar imagem temporariamente
            ext = '.jpg' if 'jpeg' in content_type else '.png'
            filename_img = f"NFS-e_{numero_nota}_{cidade}_ccm{ccm}{ext}"
            filepath_img = os.path.join(download_dir, filename_img)
            
            with open(filepath_img, 'wb') as f:
                f.write(file_content)
            print(f"Imagem da nota baixada: {filepath_img}")
            
            # Converter para PDF (com DPI alto para prefeitura)
            eh_prefeitura = 'prefeitura' in link_prefeitura.lower() or '.gov.br' in link_prefeitura.lower()
            filename_pdf = f"NFS-e_{numero_nota}_{cidade}_ccm{ccm}.pdf"
            filepath_pdf = os.path.join(download_dir, filename_pdf)
            pdf_gerado = imagem_para_pdf(filepath_img, filepath_pdf, eh_prefeitura=eh_prefeitura)
            
            if pdf_gerado:
                print(f"✓ PDF gerado a partir da imagem: {pdf_gerado}")
                print(f"⚠️ ATENÇÃO: Este PDF veio de conversão de imagem (qualidade OCR pode ser inferior)")
                return pdf_gerado, foi_pdf_direto
            else:
                print("✗ Falha ao converter imagem em PDF")
                return None, foi_pdf_direto
        else:
            # Salvar como PDF diretamente
            filename = f"NFS-e_{numero_nota}_{cidade}_ccm{ccm}.pdf"
            filepath = os.path.join(download_dir, filename)
            
            print(f"\n✓ Salvando arquivo como: {filename}")
            print(f"Content-Type detectado: {content_type}")
            
            with open(filepath, 'wb') as f:
                f.write(file_content)
            
            # Verificar se o arquivo foi criado e tem conteúdo
            if os.path.exists(filepath) and os.path.getsize(filepath) > 0:
                file_size = os.path.getsize(filepath)
                if foi_pdf_direto:
                    print(f"✅ PDF DIRETO baixado com sucesso: {filepath} ({file_size} bytes)")
                    print(f"🎯 QUALIDADE MÁXIMA - Sem conversão de imagem!")
                else:
                    print(f"✅ Arquivo baixado com sucesso: {filepath} ({file_size} bytes)")
                return filepath, foi_pdf_direto
            else:
                print(f"✗ Arquivo criado mas está vazio: {filepath}")
                return None, foi_pdf_direto
            
    except Exception as e:
        print(f"✗ Erro ao processar arquivo baixado: {e}")
        import traceback
        print(f"Traceback: {traceback.format_exc()}")
        return None, False

def processar_botao_impressao(driver, download_dir, files_before, link_prefeitura):
    """
    Procura e clica no botão de impressão na página da prefeitura.
    
    Args:
        driver: Instância do WebDriver
        download_dir (str): Diretório de download
        files_before (set): Arquivos existentes antes do clique
        link_prefeitura (str): URL da página da prefeitura
        
    Returns:
        str: Caminho do arquivo baixado ou None se falhou
    """
    print("\n=== PROCURANDO BOTÃO DE IMPRESSÃO ===")
    
    # Lista de seletores para encontrar o botão de impressão
    seletores_impressao = [
        # Seletores por texto (mais flexíveis)
        "//button[contains(translate(text(), 'IMPRIMIR', 'imprimir'), 'imprimir')]",
        "//input[@type='button' and contains(translate(@value, 'IMPRIMIR', 'imprimir'), 'imprimir')]",
        "//a[contains(translate(text(), 'IMPRIMIR', 'imprimir'), 'imprimir')]",
        "//span[contains(translate(text(), 'IMPRIMIR', 'imprimir'), 'imprimir')]",
        "//div[contains(translate(text(), 'IMPRIMIR', 'imprimir'), 'imprimir')]",
        
        # Seletores por ID e classe
        "//button[contains(@id, 'print') or contains(@id, 'imprimir')]",
        "//input[contains(@id, 'print') or contains(@id, 'imprimir')]",
        "//a[contains(@id, 'print') or contains(@id, 'imprimir')]",
        "//button[contains(@class, 'print') or contains(@class, 'imprimir')]",
        "//input[contains(@class, 'print') or contains(@class, 'imprimir')]",
        "//a[contains(@class, 'print') or contains(@class, 'imprimir')]",
        
        # Seletores específicos para prefeituras conhecidas
        "//input[@name='btnImprimir']",
        "//button[@name='btnImprimir']",
        "//input[@value='Imprimir']",
        "//button[text()='Imprimir']",
        
        # Seletores mais genéricos
        "//button[contains(@onclick, 'print')]",
        "//input[contains(@onclick, 'print')]",
        "//a[contains(@href, 'print')]",
    ]
    
    botao_encontrado = None
    seletor_usado = None
    
    # Tentar cada seletor até encontrar um botão
    for i, seletor in enumerate(seletores_impressao, 1):
        try:
            print(f"Tentando seletor {i}/{len(seletores_impressao)}: {seletor}")
            elementos = driver.find_elements(By.XPATH, seletor)
            
            if elementos:
                print(f"  ✓ Encontrados {len(elementos)} elementos com seletor {i}")
                
                # Verificar cada elemento encontrado
                for j, elemento in enumerate(elementos, 1):
                    try:
                        # Verificar se o elemento é visível e clicável
                        if elemento.is_displayed() and elemento.is_enabled():
                            texto = elemento.text.strip() if hasattr(elemento, 'text') else ''
                            value = elemento.get_attribute('value') or ''
                            onclick = elemento.get_attribute('onclick') or ''
                            
                            print(f"    Elemento {j}: texto='{texto}', value='{value}', onclick='{onclick[:50]}...'")
                            
                            # Verificar se realmente parece ser um botão de impressão
                            if (any(palavra in texto.lower() for palavra in ['imprimir', 'print']) or
                                any(palavra in value.lower() for palavra in ['imprimir', 'print']) or
                                'print' in onclick.lower()):
                                
                                botao_encontrado = elemento
                                seletor_usado = seletor
                                print(f"    ✓ Botão de impressão encontrado! (elemento {j})")
                                break
                        else:
                            print(f"    Elemento {j} não está visível ou habilitado")
                    except Exception as e:
                        print(f"    Erro ao verificar elemento {j}: {e}")
                
                if botao_encontrado:
                    break
            else:
                print(f"  ✗ Nenhum elemento encontrado com seletor {i}")
                
        except Exception as e:
            print(f"  ✗ Erro no seletor {i}: {e}")
    
    if not botao_encontrado:
        print("\n⚠️ Nenhum botão de impressão encontrado!")
        print("Tentando abordagem alternativa: procurar por elementos que contenham 'print' no HTML...")
        
        # Abordagem alternativa: procurar no código fonte da página
        try:
            page_source = driver.page_source.lower()
            if 'imprimir' in page_source or 'print' in page_source:
                print("Texto 'imprimir' ou 'print' encontrado na página")
                
                # Tentar encontrar elementos com JavaScript de impressão
                js_print_elements = driver.find_elements(By.XPATH, "//*[contains(@onclick, 'window.print') or contains(@onclick, 'print()')]") 
                if js_print_elements:
                    print(f"Encontrados {len(js_print_elements)} elementos com JavaScript de impressão")
                    botao_encontrado = js_print_elements[0]
                    seletor_usado = "JavaScript print"
            else:
                print("Nenhuma referência a impressão encontrada na página")
        except Exception as e:
            print(f"Erro na abordagem alternativa: {e}")
    
    if botao_encontrado:
        try:
            print(f"\n=== CLICANDO NO BOTÃO DE IMPRESSÃO ===")
            print(f"Seletor usado: {seletor_usado}")
            
            # Scroll até o elemento para garantir que está visível
            driver.execute_script("arguments[0].scrollIntoView(true);", botao_encontrado)
            time.sleep(1)
            
            # Tentar clicar no botão
            try:
                botao_encontrado.click()
                print("✓ Clique realizado com sucesso")
            except Exception as e:
                print(f"Erro no clique normal, tentando JavaScript: {e}")
                driver.execute_script("arguments[0].click();", botao_encontrado)
                print("✓ Clique via JavaScript realizado")
            
            # Aguardar processamento
            print("Aguardando processamento da impressão...")
            time.sleep(5)
            
            # Verificar se uma nova janela/aba foi aberta
            handles_after = driver.window_handles
            print(f"Janelas/abas após clique: {len(handles_after)}")
            
            if len(handles_after) > 1:
                print("Nova janela/aba detectada, mudando para ela...")
                driver.switch_to.window(handles_after[-1])
                current_url = driver.current_url
                print(f"URL da nova janela: {current_url}")
                
                # Se a nova URL é um PDF, tentar baixar
                if current_url.lower().endswith('.pdf') or 'pdf' in current_url.lower():
                    print("Nova janela contém PDF, tentando baixar...")
                    return baixar_pdf_da_url(current_url, link_prefeitura)
                
                # Aguardar mais um pouco para ver se algo acontece
                time.sleep(3)
                
                # Voltar para a janela original
                driver.switch_to.window(handles_after[0])
            
            # Verificar se novos arquivos foram baixados
            time.sleep(2)
            files_after = set(os.listdir(download_dir)) if os.path.exists(download_dir) else set()
            new_files = files_after - files_before
            
            if new_files:
                print(f"✓ {len(new_files)} novos arquivos detectados:")
                for new_file in new_files:
                    file_path = os.path.join(download_dir, new_file)
                    file_size = os.path.getsize(file_path)
                    print(f"  - {new_file} ({file_size} bytes)")
                    
                    # Retornar o primeiro arquivo PDF encontrado
                    if new_file.lower().endswith('.pdf') and file_size > 1000:
                        print(f"✓ PDF válido encontrado: {new_file}")
                        return file_path
                
                # Se não encontrou PDF, retornar o primeiro arquivo
                if new_files:
                    first_file = os.path.join(download_dir, list(new_files)[0])
                    print(f"Retornando primeiro arquivo baixado: {first_file}")
                    return first_file
            else:
                print("Nenhum novo arquivo detectado após clique")
                
                # Tentar abordagem alternativa: verificar se a URL mudou
                current_url = driver.current_url
                if current_url != link_prefeitura:
                    print(f"URL mudou após clique: {current_url}")
                    if current_url.lower().endswith('.pdf'):
                        print("Nova URL é um PDF, tentando baixar...")
                        return baixar_pdf_da_url(current_url, link_prefeitura)
            
        except Exception as e:
            print(f"Erro ao clicar no botão de impressão: {e}")
            import traceback
            print(f"Traceback: {traceback.format_exc()}")
    
    print("\n⚠️ Não foi possível baixar PDF via botão de impressão")
    return None

def baixar_pdf_da_url(pdf_url, link_original):
    """
    Baixa um PDF diretamente de uma URL.
    
    Args:
        pdf_url (str): URL do PDF
        link_original (str): URL original da página (para contexto)
        
    Returns:
        str: Caminho do arquivo baixado ou None se falhou
    """
    try:
        print(f"Baixando PDF da URL: {pdf_url}")
        
        headers = {
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36',
            'Referer': link_original
        }
        
        response = requests.get(pdf_url, headers=headers, timeout=30)
        response.raise_for_status()
        
        # Extrair informações usando função auxiliar
        info = extrair_informacoes_do_link(link_original)
        
        filename = f"NFS-e_{info['numero_nota']}_{info['cidade']}_ccm{info['ccm']}_impressao.pdf"
        download_dir = "downloads"
        os.makedirs(download_dir, exist_ok=True)
        filepath = os.path.join(download_dir, filename)
        
        with open(filepath, 'wb') as f:
            f.write(response.content)
        
        file_size = os.path.getsize(filepath)
        print(f"✓ PDF baixado com sucesso: {filepath} ({file_size} bytes)")
        return filepath
        
    except Exception as e:
        print(f"Erro ao baixar PDF da URL {pdf_url}: {e}")
        return None

def baixar_pdf_prefeitura_com_selenium(link_prefeitura):
    """
    Usa Selenium para acessar a página da prefeitura e simular o clique no botão de impressão
    para gerar o PDF da NFS-e.
    
    Args:
        link_prefeitura (str): URL da página da nota fiscal da prefeitura
        
    Returns:
        str: Caminho do arquivo baixado ou None se falhou
    """
    print(f"Usando Selenium para baixar PDF da prefeitura: {link_prefeitura}")
    
    # Configurar Chrome para download automático de PDFs
    chrome_options = Options()
    chrome_options.add_argument("--headless")
    chrome_options.add_argument("--no-sandbox")
    chrome_options.add_argument("--disable-dev-shm-usage")
    chrome_options.add_argument("--disable-gpu")
    chrome_options.add_argument("--window-size=1920,1080")
    
    # Configurar diretório de download
    download_dir = os.path.abspath("downloads")
    os.makedirs(download_dir, exist_ok=True)
    
    prefs = {
        "download.default_directory": download_dir,
        "download.prompt_for_download": False,
        "download.directory_upgrade": True,
        "safebrowsing.enabled": True,
        "plugins.always_open_pdf_externally": True,
        "plugins.plugins_disabled": ["Chrome PDF Viewer"]
    }
    chrome_options.add_experimental_option("prefs", prefs)
    
    driver = None
    try:
        driver = webdriver.Chrome(options=chrome_options)
        print("Navegador iniciado com sucesso")
        
        # Acessar a página
        driver.get(link_prefeitura)
        print(f"Página carregada: {link_prefeitura}")
        
        # Aguardar carregamento
        time.sleep(3)
        
        # Listar arquivos antes do clique
        files_before = set(os.listdir(download_dir)) if os.path.exists(download_dir) else set()
        print(f"Arquivos antes do clique: {len(files_before)}")
        
        return processar_botao_impressao(driver, download_dir, files_before, link_prefeitura)
        
    except Exception as e:
        print(f"Erro geral no Selenium: {e}")
        return None
    finally:
        if driver:
            driver.quit()
            print("Navegador fechado")

def limpar_diretorio_downloads():
    """
    Limpa o diretório downloads para evitar acúmulo de arquivos antigos
    """
    download_dir = "downloads"
    if os.path.exists(download_dir):
        try:
            # Remove todos os arquivos do diretório
            for arquivo in glob.glob(os.path.join(download_dir, "*")):
                os.remove(arquivo)
                print(f"Arquivo removido: {os.path.basename(arquivo)}")
            print(f"✓ Diretório {download_dir} limpo com sucesso")
        except Exception as e:
            print(f"Erro ao limpar diretório {download_dir}: {e}")
    else:
        print(f"Diretório {download_dir} não existe ainda")

def processar_elemento_download(elem, tipo_elemento, arquivos_lista):
    """
    Processa um elemento que pode conter link de download.
    
    Args:
        elem: Elemento do Selenium
        tipo_elemento (str): Tipo do elemento (XML, DANFE, etc.)
        arquivos_lista (list): Lista para adicionar arquivos baixados
        
    Returns:
        bool: True se conseguiu processar/baixar algo
    """
    try:
        elem_text = elem.text.strip() if elem.text else ""
        print(f"  {tipo_elemento} - Texto: '{elem_text}'")
        
        # Verificar se é clicável
        if elem.is_enabled() and elem.is_displayed():
            # Scroll até o elemento
            elem.location_once_scrolled_into_view
            time.sleep(1)
            
            try:
                elem.click()
                print(f"    ✓ Clicou no elemento {tipo_elemento}")
                time.sleep(3)
                
                # Verificar se algum arquivo foi baixado
                download_dir = "downloads"
                if os.path.exists(download_dir):
                    arquivos_novos = [f for f in os.listdir(download_dir) 
                                    if f.lower().endswith(('.pdf', '.xml'))]
                    if arquivos_novos:
                        for arquivo in arquivos_novos:
                            arquivo_path = os.path.join(download_dir, arquivo)
                            arquivos_lista.append(arquivo_path)
                            print(f"    ✅ {tipo_elemento} baixado: {arquivo}")
                        return True
                
            except Exception as e:
                print(f"    ❌ Erro ao clicar em {tipo_elemento}: {e}")
        
        return False
        
    except Exception as e:
        print(f"    ❌ Erro ao processar elemento {tipo_elemento}: {e}")
        return False

def configurar_chrome_options():
    """Configura as opções do Chrome para execução headless"""
    chrome_options = Options()
    chrome_options.add_argument("--headless")
    chrome_options.add_argument("--no-sandbox")
    chrome_options.add_argument("--disable-dev-shm-usage")
    chrome_options.add_argument("--disable-gpu")
    chrome_options.add_argument("--window-size=1920,1080")
    chrome_options.add_argument("--user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36")
    
    # Configurar diretório de download para Selenium normal
    if not SELENIUM_WIRE_AVAILABLE:
        download_dir = os.path.abspath("downloads")
        os.makedirs(download_dir, exist_ok=True)
        
        prefs = {
            "download.default_directory": download_dir,
            "download.prompt_for_download": False,
            "download.directory_upgrade": True,
            "safebrowsing.enabled": True
        }
        chrome_options.add_experimental_option("prefs", prefs)
    
    return chrome_options

def inicializar_driver(chrome_options):
    """Inicializa o driver do Chrome"""
    if SELENIUM_WIRE_AVAILABLE:
        driver = webdriver.Chrome(options=chrome_options, seleniumwire_options={'disable_encoding': True})
        print("Navegador iniciado com sucesso (Selenium Wire)")
    else:
        driver = webdriver.Chrome(options=chrome_options)
        print("Navegador iniciado com sucesso (Selenium normal)")
    return driver

def baixar_pdfs_omie(url_omie, date_str=None, thread_id_str=None):
    """
    Acessa a URL do portal Omie, encontra os links dos PDFs das notas fiscais
    e faz o download dos arquivos.
    
    Args:
        url_omie (str): URL do portal Omie para acessar os documentos
        date_str (str): Data para estrutura de pastas
        thread_id_str (str): ID do thread/processo para estrutura de pastas
        
    Returns:
        list: Lista com os caminhos dos arquivos baixados
    """
    print(f"Iniciando processo de download para URL: {url_omie}")
    
    # Limpar diretório downloads antes de começar
    limpar_diretorio_downloads()
    
    # === NOVA ETAPA: TENTAR FIRECRAWL PRIMEIRO ===
    print("\n=== TENTANDO FIRECRAWL PRIMEIRO ===")
    links_firecrawl = buscar_links_com_firecrawl(url_omie)
    
    if links_firecrawl:
        print(f"🎉 Firecrawl encontrou {len(links_firecrawl)} links relevantes!")
        # TODO: Implementar download direto dos links encontrados
        # Por enquanto, continua com Selenium
    else:
        print("⚠️ Firecrawl não encontrou links, continuando com Selenium...")
    
    # Configurar Chrome
    chrome_options = configurar_chrome_options()
    
    arquivos_baixados = []
    arquivos_pdf_nfse = []
    arquivos_xml = []
    arquivos_outras_extensoes = []
    vencimento_info = None
    
    try:
        driver = inicializar_driver(chrome_options)
        
        # Acessar a página
        driver.get(url_omie)
        print(f"Página carregada: {url_omie}")
        
        # Aguardar carregamento do JavaScript
        time.sleep(5)
        
        # Tentar clicar no botão "Continuar sem login" se existir
        try:
            continue_button = driver.find_element(By.XPATH, "//button[contains(text(), 'Continuar sem login')]")
            print("Botão 'Continuar sem login' encontrado, clicando...")
            continue_button.click()
            time.sleep(3)
            print("Clicou no botão 'Continuar sem login'")
        except Exception as e:
            print(f"Botão 'Continuar sem login' não encontrado ou erro ao clicar: {e}")
        
        # === BUSCAR BOTÃO/LINK "VER DOCUMENTOS" ===
        print("\n=== PROCURANDO BOTÃO/LINK 'VER DOCUMENTOS' ===")
        
        seletores_ver_documentos = [
            # Seletores mais específicos baseado na estrutura da página
            "//a[contains(translate(text(), 'VER DOCUMENTOS', 'ver documentos'), 'ver documentos')]",
            "//*[contains(translate(text(), 'VER DOCUMENTOS', 'ver documentos'), 'ver documentos')]",
            "//span[contains(translate(text(), 'VER DOCUMENTOS', 'ver documentos'), 'ver documentos')]",
            "//div[contains(translate(text(), 'VER DOCUMENTOS', 'ver documentos'), 'ver documentos')]",
            "//p[contains(translate(text(), 'VER DOCUMENTOS', 'ver documentos'), 'ver documentos')]",
            
            # Seletores mais genéricos para "documentos"
            "//a[contains(translate(text(), 'DOCUMENTOS', 'documentos'), 'documentos')]",
            "//*[contains(translate(text(), 'DOCUMENTOS', 'documentos'), 'documentos') and not(contains(translate(text(), 'FORNECEDOR', 'fornecedor'), 'fornecedor'))]",
            "//span[contains(translate(text(), 'DOCUMENTOS', 'documentos'), 'documentos')]",
            "//div[contains(translate(text(), 'DOCUMENTOS', 'documentos'), 'documentos')]",
            
            # Seletores por atributos
            "//button[contains(translate(text(), 'VER DOCUMENTOS', 'ver documentos'), 'ver documentos')]",
            "//input[@type='button' and contains(translate(@value, 'VER DOCUMENTOS', 'ver documentos'), 'ver documentos')]",
            "//button[contains(@id, 'documentos') or contains(@class, 'documentos')]",
            "//a[contains(@id, 'documentos') or contains(@class, 'documentos')]",
            
            # Seletores considerando que pode estar dentro de uma estrutura específica
            "//*[contains(@class, 'notas') or contains(@class, 'recibos')]//*[contains(translate(text(), 'VER DOCUMENTOS', 'ver documentos'), 'ver documentos')]",
            "//*[contains(@class, 'notas') or contains(@class, 'recibos')]//*[contains(translate(text(), 'DOCUMENTOS', 'documentos'), 'documentos')]",
        ]
        
        botao_ver_documentos = None
        for i, seletor in enumerate(seletores_ver_documentos, 1):
            try:
                print(f"Tentando seletor {i}/{len(seletores_ver_documentos)}: {seletor}")
                elementos = driver.find_elements(By.XPATH, seletor)
                
                if elementos:
                    for elem in elementos:
                        if elem.is_displayed() and elem.is_enabled():
                            texto = elem.text.strip()
                            print(f"  ✓ Elemento encontrado: '{texto}'")
                            botao_ver_documentos = elem
                            break
                    
                    if botao_ver_documentos:
                        break
                else:
                    print(f"  ✗ Nenhum elemento encontrado")
                    
            except Exception as e:
                print(f"  ✗ Erro no seletor {i}: {e}")
        
        if botao_ver_documentos:
            try:
                print(f"🎯 Clicando em 'Ver Documentos'...")
                driver.execute_script("arguments[0].scrollIntoView(true);", botao_ver_documentos)
                time.sleep(1)
                botao_ver_documentos.click()
                print("✓ Clicou em 'Ver Documentos' com sucesso")
                time.sleep(3)  # Aguardar carregamento
            except Exception as e:
                print(f"❌ Erro ao clicar em 'Ver Documentos': {e}")
        else:
            print("⚠️ Botão 'Ver Documentos' não encontrado")
            
            # DEBUG: Procurar todos os elementos que contenham "documentos" para debug
            print("\n🔍 DEBUG: Procurando todos os elementos que contenham 'documentos'...")
            try:
                all_doc_elements = driver.find_elements(By.XPATH, "//*[contains(translate(text(), 'DOCUMENTOS', 'documentos'), 'documentos')]")
                print(f"Encontrados {len(all_doc_elements)} elementos com 'documentos':")
                
                for i, elem in enumerate(all_doc_elements[:10]):  # Mostrar apenas os primeiros 10
                    try:
                        tag = elem.tag_name
                        text = elem.text.strip()
                        is_displayed = elem.is_displayed()
                        is_enabled = elem.is_enabled()
                        print(f"  {i+1}. Tag: {tag}, Texto: '{text}', Visível: {is_displayed}, Habilitado: {is_enabled}")
                    except:
                        print(f"  {i+1}. Erro ao ler elemento")
                        
                if len(all_doc_elements) > 10:
                    print(f"  ... e mais {len(all_doc_elements) - 10} elementos")
                    
            except Exception as debug_e:
                print(f"❌ Erro no debug: {debug_e}")
            
            # DEBUG: Procurar também por "Ver" 
            print("\n🔍 DEBUG: Procurando todos os elementos que contenham 'ver'...")
            try:
                all_ver_elements = driver.find_elements(By.XPATH, "//*[contains(translate(text(), 'VER', 'ver'), 'ver')]")
                print(f"Encontrados {len(all_ver_elements)} elementos com 'ver':")
                
                for i, elem in enumerate(all_ver_elements[:10]):  # Mostrar apenas os primeiros 10
                    try:
                        tag = elem.tag_name
                        text = elem.text.strip()
                        is_displayed = elem.is_displayed()
                        is_enabled = elem.is_enabled()
                        print(f"  {i+1}. Tag: {tag}, Texto: '{text}', Visível: {is_displayed}, Habilitado: {is_enabled}")
                    except:
                        print(f"  {i+1}. Erro ao ler elemento")
                        
            except Exception as debug_e:
                print(f"❌ Erro no debug: {debug_e}")
        
        # === BUSCAR DOWNLOADS ESPECÍFICOS (DANFE, XML, DOWNLOAD) ===
        print("\n=== PROCURANDO DOWNLOADS ESPECÍFICOS ===")
        
        downloads_encontrados = []
        
        # Buscar "Download da DANFE" e outros downloads na seção "Cobranças"
        try:
            print("🔍 Procurando 'Download da DANFE'...")
            seletores_danfe = [
                "//a[contains(translate(text(), 'DOWNLOAD DA DANFE', 'download da danfe'), 'download da danfe')]",
                "//button[contains(translate(text(), 'DOWNLOAD DA DANFE', 'download da danfe'), 'download da danfe')]",
                "//a[contains(translate(text(), 'DANFE', 'danfe'), 'danfe') and contains(translate(text(), 'DOWNLOAD', 'download'), 'download')]",
                "//span[contains(translate(text(), 'DOWNLOAD DA DANFE', 'download da danfe'), 'download da danfe')]",
                "//*[contains(translate(text(), 'DANFE', 'danfe'), 'danfe')]",
            ]
            
            for seletor in seletores_danfe:
                elementos = driver.find_elements(By.XPATH, seletor)
                for elem in elementos:
                    if elem.is_displayed() and elem.is_enabled():
                        downloads_encontrados.append(('DANFE', elem))
                        print(f"  ✓ Encontrado: Download da DANFE - Texto: '{elem.text.strip()}'")
                        break
        except Exception as e:
            print(f"❌ Erro ao buscar DANFE: {e}")
        
        # Buscar botão "Download" na seção de Cobranças (conforme visto na imagem)
        try:
            print("🔍 Procurando botão 'Download' na seção Cobranças...")
            seletores_cobranca_download = [
                "//button[contains(translate(text(), 'DOWNLOAD', 'download'), 'download')]",
                "//a[contains(translate(text(), 'DOWNLOAD', 'download'), 'download')]",
                "//*[contains(@class, 'cobranca') or contains(@class, 'boleto')]//*[contains(translate(text(), 'DOWNLOAD', 'download'), 'download')]",
                "//*[contains(translate(text(), 'COBRANÇA', 'cobrança'), 'cobrança')]//*[contains(translate(text(), 'DOWNLOAD', 'download'), 'download')]",
                "//*[contains(translate(text(), 'BOLETO', 'boleto'), 'boleto')]//*[contains(translate(text(), 'DOWNLOAD', 'download'), 'download')]",
            ]
            
            for seletor in seletores_cobranca_download:
                elementos = driver.find_elements(By.XPATH, seletor)
                for elem in elementos:
                    if elem.is_displayed() and elem.is_enabled():
                        # Verificar se não é DANFE ou XML para evitar duplicata
                        texto = elem.text.strip().lower()
                        if 'danfe' not in texto and 'xml' not in texto:
                            downloads_encontrados.append(('COBRANCA_DOWNLOAD', elem))
                            print(f"  ✓ Encontrado: Download de Cobrança - Texto: '{elem.text.strip()}'")
                            break
        except Exception as e:
            print(f"❌ Erro ao buscar Download de Cobrança: {e}")
        
        # Buscar "Download do XML"
        try:
            print("🔍 Procurando 'Download do XML'...")
            seletores_xml = [
                "//a[contains(translate(text(), 'DOWNLOAD DO XML', 'download do xml'), 'download do xml')]",
                "//button[contains(translate(text(), 'DOWNLOAD DO XML', 'download do xml'), 'download do xml')]",
                "//a[contains(translate(text(), 'XML', 'xml'), 'xml') and contains(translate(text(), 'DOWNLOAD', 'download'), 'download')]",
                "//span[contains(translate(text(), 'DOWNLOAD DO XML', 'download do xml'), 'download do xml')]",
            ]
            
            for seletor in seletores_xml:
                elementos = driver.find_elements(By.XPATH, seletor)
                for elem in elementos:
                    if elem.is_displayed() and elem.is_enabled():
                        downloads_encontrados.append(('XML', elem))
                        print(f"  ✓ Encontrado: Download do XML")
                        break
        except Exception as e:
            print(f"❌ Erro ao buscar XML: {e}")
        
        # Buscar botão "Download" genérico
        try:
            print("🔍 Procurando botão 'Download' genérico...")
            seletores_download = [
                "//button[contains(translate(text(), 'DOWNLOAD', 'download'), 'download') and not(contains(translate(text(), 'DANFE', 'danfe'), 'danfe')) and not(contains(translate(text(), 'XML', 'xml'), 'xml'))]",
                "//a[contains(translate(text(), 'DOWNLOAD', 'download'), 'download') and not(contains(translate(text(), 'DANFE', 'danfe'), 'danfe')) and not(contains(translate(text(), 'XML', 'xml'), 'xml'))]",
                "//input[@type='button' and contains(translate(@value, 'DOWNLOAD', 'download'), 'download')]",
            ]
            
            for seletor in seletores_download:
                elementos = driver.find_elements(By.XPATH, seletor)
                for elem in elementos:
                    if elem.is_displayed() and elem.is_enabled():
                        downloads_encontrados.append(('DOWNLOAD', elem))
                        print(f"  ✓ Encontrado: Download genérico")
                        break
        except Exception as e:
            print(f"❌ Erro ao buscar Download genérico: {e}")
        
        print(f"\n📊 Total de downloads encontrados: {len(downloads_encontrados)}")
        
        # Processar cada download encontrado
        for tipo_download, elemento in downloads_encontrados:
            try:
                print(f"\n🔄 Processando {tipo_download}...")
                
                # Scroll até o elemento
                driver.execute_script("arguments[0].scrollIntoView(true);", elemento)
                time.sleep(1)
                
                # Obter URL do link se for um <a>
                if elemento.tag_name == 'a':
                    href = elemento.get_attribute('href')
                    if href:
                        print(f"  🔗 Link encontrado: {href}")
                        # Tentar fazer download direto do link
                        arquivo_baixado = baixar_arquivo(href, date_str, thread_id_str)
                        if arquivo_baixado:
                            arquivos_baixados.append(arquivo_baixado)
                            
                            # Classificar o arquivo
                            if tipo_download == 'DANFE':
                                arquivos_pdf_nfse.append(arquivo_baixado)
                            elif tipo_download == 'XML':
                                arquivos_xml.append(arquivo_baixado)
                            elif tipo_download == 'COBRANCA_DOWNLOAD':
                                arquivos_outras_extensoes.append(arquivo_baixado)
                            else:
                                arquivos_outras_extensoes.append(arquivo_baixado)
                        continue
                
                # Se não for link direto, tentar clicar
                elemento.click()
                print(f"  ✓ Clicou em {tipo_download}")
                time.sleep(2)
                
                # Verificar se uma nova janela/aba foi aberta
                handles_after = driver.window_handles
                if len(handles_after) > 1:
                    # Mudar para nova aba
                    driver.switch_to.window(handles_after[-1])
                    time.sleep(2)
                    
                    # Tentar encontrar link de download direto na nova aba
                    current_url = driver.current_url
                    print(f"  📄 Nova aba aberta: {current_url}")
                    
                    # Se for PDF direto, baixar
                    if current_url.endswith('.pdf') or 'pdf' in current_url.lower():
                        arquivo_baixado = baixar_arquivo(current_url, date_str, thread_id_str)
                        if arquivo_baixado:
                            arquivos_baixados.append(arquivo_baixado)
                            if tipo_download == 'DANFE':
                                arquivos_pdf_nfse.append(arquivo_baixado)
                            elif tipo_download == 'XML':
                                arquivos_xml.append(arquivo_baixado)
                            elif tipo_download == 'COBRANCA_DOWNLOAD':
                                arquivos_outras_extensoes.append(arquivo_baixado)
                            else:
                                arquivos_outras_extensoes.append(arquivo_baixado)
                    
                    # Fechar aba e voltar para a original
                    driver.close()
                    driver.switch_to.window(handles_after[0])
                
            except Exception as e:
                print(f"❌ Erro ao processar {tipo_download}: {e}")
        
        # === NOVA LÓGICA: BUSCAR BOTÃO "IMPRIMIR NFS-E" PRIMEIRO ===
        print("\n=== PROCURANDO BOTÃO 'IMPRIMIR NFS-E' NA PÁGINA ===")
        
        # Seletores específicos para o botão "Imprimir NFS-e"
        seletores_imprimir_nfse = [
            # Seletores por texto exato
            "//button[contains(text(), 'Imprimir NFS-e')]",
            "//a[contains(text(), 'Imprimir NFS-e')]",
            "//input[@type='button' and contains(@value, 'Imprimir NFS-e')]",
            "//span[contains(text(), 'Imprimir NFS-e')]",
            "//div[contains(text(), 'Imprimir NFS-e')]",
            
            # Seletores por texto similar (case insensitive)
            "//button[contains(translate(text(), 'IMPRIMIR NFS-E', 'imprimir nfs-e'), 'imprimir nfs-e')]",
            "//a[contains(translate(text(), 'IMPRIMIR NFS-E', 'imprimir nfs-e'), 'imprimir nfs-e')]",
            "//input[contains(translate(@value, 'IMPRIMIR NFS-E', 'imprimir nfs-e'), 'imprimir nfs-e')]",
            
            # Seletores mais genéricos para NFS-e
            "//button[contains(text(), 'NFS-e') and contains(text(), 'Imprimir')]",
            "//a[contains(text(), 'NFS-e') and contains(text(), 'Imprimir')]",
            "//button[contains(text(), 'NFSe') and contains(text(), 'Imprimir')]",
            "//a[contains(text(), 'NFSe') and contains(text(), 'Imprimir')]",
            
            # Seletores por ID e classe relacionados
            "//button[contains(@id, 'nfse') and contains(@id, 'imprimir')]",
            "//a[contains(@id, 'nfse') and contains(@id, 'imprimir')]",
            "//button[contains(@class, 'nfse') and contains(@class, 'imprimir')]",
            "//a[contains(@class, 'nfse') and contains(@class, 'imprimir')]"
        ]
        
        botao_imprimir_encontrado = None
        
        for i, seletor in enumerate(seletores_imprimir_nfse, 1):
            try:
                print(f"Tentando seletor {i}/{len(seletores_imprimir_nfse)}: {seletor}")
                elementos = driver.find_elements(By.XPATH, seletor)
                
                if elementos:
                    print(f"  ✓ Encontrados {len(elementos)} elementos com seletor {i}")
                    
                    for j, elemento in enumerate(elementos, 1):
                        try:
                            if elemento.is_displayed() and elemento.is_enabled():
                                texto = elemento.text.strip() if hasattr(elemento, 'text') else ''
                                value = elemento.get_attribute('value') or ''
                                print(f"    Elemento {j}: texto='{texto}', value='{value}'")
                                
                                # Verificar se realmente é o botão de imprimir NFS-e
                                if ('nfs-e' in texto.lower() and 'imprimir' in texto.lower()) or \
                                   ('nfse' in texto.lower() and 'imprimir' in texto.lower()) or \
                                   ('nfs-e' in value.lower() and 'imprimir' in value.lower()):
                                    
                                    botao_imprimir_encontrado = elemento
                                    print(f"    ✓ BOTÃO 'IMPRIMIR NFS-E' ENCONTRADO! (elemento {j})")
                                    print(f"    📝 Texto: '{texto}'")
                                    break
                        except Exception as e:
                            print(f"    Erro ao verificar elemento {j}: {e}")
                    
                    if botao_imprimir_encontrado:
                        break
                else:
                    print(f"  ✗ Nenhum elemento encontrado com seletor {i}")
                    
            except Exception as e:
                print(f"  ✗ Erro no seletor {i}: {e}")
        
        # Se encontrou o botão, tentar clicar nele
        if botao_imprimir_encontrado:
            try:
                print(f"\n=== CLICANDO NO BOTÃO 'IMPRIMIR NFS-E' ===")
                
                # Contar arquivos antes do clique
                files_before = set(os.listdir("downloads")) if os.path.exists("downloads") else set()
                
                # Scroll até o elemento
                driver.execute_script("arguments[0].scrollIntoView(true);", botao_imprimir_encontrado)
                time.sleep(1)
                
                # Tentar clicar
                try:
                    botao_imprimir_encontrado.click()
                    print("✓ Clique realizado com sucesso")
                except Exception as e:
                    print(f"Erro no clique normal, tentando JavaScript: {e}")
                    driver.execute_script("arguments[0].click();", botao_imprimir_encontrado)
                    print("✓ Clique via JavaScript realizado")
                
                # Aguardar processamento
                print("Aguardando processamento...")
                time.sleep(5)
                
                # Verificar se uma nova janela/aba foi aberta
                handles_after = driver.window_handles
                print(f"Janelas/abas após clique: {len(handles_after)}")
                
                if len(handles_after) > 1:
                    print("Nova janela/aba detectada, mudando para ela...")
                    driver.switch_to.window(handles_after[-1])
                    current_url = driver.current_url
                    print(f"URL da nova janela: {current_url}")
                    
                    # Se a nova URL é um PDF, tentar baixar
                    if current_url.lower().endswith('.pdf') or 'pdf' in current_url.lower():
                        print("Nova janela contém PDF, tentando baixar...")
                        arquivo_baixado = baixar_pdf_da_url(current_url, url_omie)
                        if arquivo_baixado:
                            arquivos_baixados.append(arquivo_baixado)
                            arquivos_pdf_nfse.append(arquivo_baixado)
                            pdfs_diretos_count += 1
                            print(f"✅ PDF baixado via botão 'Imprimir NFS-e': {arquivo_baixado}")
                    
                    # Voltar para a janela original
                    driver.switch_to.window(handles_after[0])
                
                # Verificar se novos arquivos foram baixados
                time.sleep(2)
                files_after = set(os.listdir("downloads")) if os.path.exists("downloads") else set()
                new_files = files_after - files_before
                
                if new_files:
                    print(f"✓ {len(new_files)} novos arquivos detectados após clique no botão:")
                    for new_file in new_files:
                        file_path = os.path.join("downloads", new_file)
                        file_size = os.path.getsize(file_path)
                        print(f"  - {new_file} ({file_size} bytes)")
                        
                        if file_path not in arquivos_baixados:
                            arquivos_baixados.append(file_path)
                            
                            if new_file.lower().endswith('.pdf'):
                                arquivos_pdf_nfse.append(file_path)
                                # Verificar se é PDF direto ou conversão
                                with open(file_path, 'rb') as f:
                                    first_bytes = f.read(4)
                                    if first_bytes.startswith(b'%PDF'):
                                        pdfs_diretos_count += 1
                                        print(f"  ✓ PDF DIRETO detectado: {new_file}")
                                    else:
                                        conversoes_imagem_count += 1
                                        print(f"  ⚠️ Possível conversão de imagem: {new_file}")
                            elif new_file.lower().endswith('.xml'):
                                arquivos_xml.append(file_path)
                else:
                    print("Nenhum novo arquivo detectado após clique no botão")
                    
            except Exception as e:
                print(f"Erro ao clicar no botão 'Imprimir NFS-e': {e}")
                import traceback
                print(f"Traceback: {traceback.format_exc()}")
        else:
            print("\n⚠️ Botão 'Imprimir NFS-e' não encontrado, tentando busca por links da prefeitura...")
        
        # === BUSCAR LINKS DA PREFEITURA (FALLBACK) ===
        print("\n=== PROCURANDO LINKS DE NOTA FISCAL DE QUALQUER PREFEITURA ===")
        page_source = driver.page_source

        # Debug: Listar todos os links https encontrados na página
        import re
        all_https_links = re.findall(r'https?://[^\s"\'<>]+', page_source, re.IGNORECASE)
        print(f"Total de links https encontrados: {len(all_https_links)}")
        for i, link in enumerate(all_https_links[:10], 1):  # Mostra até 10 links
            print(f"  {i}. {link}")
        if len(all_https_links) > 10:
            print(f"... e mais {len(all_https_links) - 10} links")

        # Verificar iframes
        iframes = driver.find_elements(By.TAG_NAME, "iframe")
        print(f"Encontrados {len(iframes)} iframes")
        for i, iframe in enumerate(iframes):
            src = iframe.get_attribute("src")
            print(f"Iframe {i+1} src: {src}")

        # Padrões flexíveis para links de nota fiscal de qualquer prefeitura ou portal de nota fiscal
        # Ordenados do mais específico para o mais genérico
        padroes_prefeitura = [
            # Padrões para PDF direto (PRIORIDADE MÁXIMA)
            r"https?://[\w\.-]+[^\"'<>\s]*\.pdf[^\"'<>\s]*",
            r"https?://[\w\.-]+[^\"'<>\s]*[?&](?:format|type|output)=pdf[^\"'<>\s]*",
            r"https?://[\w\.-]+[^\"'<>\s]*[?&]pdf=(?:1|true|yes)[^\"'<>\s]*",
            
            # Padrões para endpoints que podem gerar PDF
            r"https?://[\w\.-]+[^\"'<>\s]*/(?:pdf|download|print)[^\"'<>\s]*\?[^\"'<>\s]+",
            
            # Padrões para prefeituras e portais de nota fiscal com notaprintpdf
            r"https?://[\w\.-]+\.(?:gov\.br|prefeitura\.[a-z]{2}\.gov\.br|pmf\.[a-z]{2}\.gov\.br|notafiscal\.[\w\.-]+)/[^\"'<>\s]*/notaprintpdf\.aspx\?[^\"'<>\s]+",
            r"https?://[\w\.-]+\.(?:gov\.br|prefeitura\.[a-z]{2}\.gov\.br|pmf\.[a-z]{2}\.gov\.br|notafiscal\.[\w\.-]+)/[^\"'<>\s]*/notaprint\.aspx\?[^\"'<>\s]*[&?]pdf=1[^\"'<>\s]*",
            
            # Padrões para prefeituras e portais de nota fiscal com notaprint
            r"https?://[\w\.-]+\.(?:gov\.br|prefeitura\.[a-z]{2}\.gov\.br|pmf\.[a-z]{2}\.gov\.br|notafiscal\.[\w\.-]+)/[^\"'<>\s]*/notaprint\.aspx\?[^\"'<>\s]+",
            
            # Padrões específicos para web services de nota fiscal (como João Pessoa)
            r"https?://[\w\.-]*(?:receita|fazenda|tributacao)[\w\.-]*\.gov\.br/[^\"'<>\s]*notafiscal[^\"'<>\s]*",
            r"https?://[\w\.-]+\.gov\.br/[^\"'<>\s]*(?:notafiscal-ws|nfse-ws|servico)[^\"'<>\s]*/[^\"'<>\s]*(?:notafiscal|nfse)[^\"'<>\s]*",
            r"https?://[\w\.-]+\.gov\.br/[^\"'<>\s]*(?:servico|webservice|ws)[^\"'<>\s]*/[^\"'<>\s]*(?:notafiscal|nfse|autenticacao)[^\"'<>\s]*",
            
            # Padrões genéricos para sites com "prefeitura" ou "notafiscal" no domínio
            r"https?://[\w\.-]*(?:prefeitura|notafiscal)[\w\.-]*/(?:contribuinte/)?notaprint\.aspx\?[^\"'<>\s]+",
            r"https?://[\w\.-]*(?:prefeitura|notafiscal)[\w\.-]*/(?:contribuinte/)?nota[^\"'<>\s]*\?[^\"'<>\s]+",
            
            # Padrão genérico para qualquer link de nota fiscal
            r"https?://[\w\.-]+/(?:contribuinte/)?nota[^\"'<>\s]*\?[^\"'<>\s]+",
            # Padrão para links que contenham parâmetros típicos de NFS-e (mais genérico)
            r"https?://[\w\.-]+[^\"'<>\s]*\?[^\"'<>\s]*(?:ccm|nf|cod|nota)[^\"'<>\s]+",
            # Padrão final para CNPJs em URLs de gov.br (como o exemplo de João Pessoa)
            r"https?://[\w\.-]+\.gov\.br/[^\"'<>\s]*(?:cpf|cnpj|autenticacao)[^\"'<>\s]*/\d+"
        ]
        
        links_prefeitura = []
        for i, padrao in enumerate(padroes_prefeitura, 1):
            print(f"Aplicando padrão {i}: {padrao}")
            matches = re.findall(padrao, page_source, re.IGNORECASE)
            print(f"  Encontrados {len(matches)} links com padrão {i}")
            
            if matches:
                # Se encontrou links neste padrão, adiciona e para a busca
                links_prefeitura.extend(matches)
                print(f"  ✓ Links encontrados no padrão {i}! Parando busca nos padrões seguintes.")
                break
            else:
                print(f"  ✗ Nenhum link encontrado no padrão {i}, tentando próximo padrão...")
        
        # Remover duplicatas mantendo a ordem
        links_prefeitura = list(dict.fromkeys(links_prefeitura))
        
        # Decodificar entidades HTML e corrigir protocolo
        import html
        links_corrigidos = []
        for link in links_prefeitura:
            # Decodificar entidades HTML (&amp; -> &)
            link_decodificado = html.unescape(link)
            
            # Corrigir protocolo http para https se for qualquer prefeitura
            if link_decodificado.startswith('http://') and ('.gov.br' in link_decodificado or 'prefeitura.' in link_decodificado):
                link_decodificado = link_decodificado.replace('http://', 'https://')
            
            links_corrigidos.append(link_decodificado)
        
        links_prefeitura = links_corrigidos
        
        print(f"Encontrados {len(links_prefeitura)} links da prefeitura:")
        for i, link in enumerate(links_prefeitura, 1):
            print(f"  {i}. {link}")
        
        # Baixar PDFs da prefeitura usando apenas a primeira estratégia que funciona
        if links_prefeitura:
            print(f"\n=== BAIXANDO {len(links_prefeitura)} PDFs DA PREFEITURA ===")
            
            for i, link in enumerate(links_prefeitura, 1):
                print(f"\n{'='*60}")
                print(f"BAIXANDO PDF {i}/{len(links_prefeitura)}")
                print(f"URL ORIGINAL: {link}")
                print(f"{'='*60}")
                
                # Usar apenas a URL original (primeira estratégia que funcionou)
                print(f"\n📥 TENTATIVA 1/1")
                print(f"URL: {link}")
                print(f"ESTRATÉGIA: URL_ORIGINAL")
                
                resultado = baixar_pdf_prefeitura(link)
                if resultado and len(resultado) == 2 and resultado[0]:  # Se retornou tupla e arquivo não é None
                    arquivo_pdf, foi_pdf_direto_atual = resultado
                else:
                    arquivo_pdf = None
                    foi_pdf_direto_atual = False
                
                if arquivo_pdf:
                    print(f"\n🎉 ✅ SUCESSO NA TENTATIVA 1!")
                    print(f"🏆 ESTRATÉGIA VENCEDORA: URL_ORIGINAL")
                    print(f"🔗 URL VENCEDORA: {link}")
                    print(f"📁 ARQUIVO BAIXADO: {arquivo_pdf}")
                    
                    arquivos_baixados.append(arquivo_pdf)
                    arquivos_pdf_nfse.append(arquivo_pdf)
                    
                    # Determinar tipo de download
                    if foi_pdf_direto_atual:
                        tipo_download = "📄 PDF DIRETO"
                    else:
                        tipo_download = "🔄 CONVERSÃO DE IMAGEM"
                    
                    print(f"\n✅ PDF {i} BAIXADO COM SUCESSO!")
                    print(f"📊 RESUMO DO SUCESSO:")
                    print(f"   - Estratégia: URL_ORIGINAL")
                    print(f"   - URL: {link}")
                    print(f"   - Arquivo: {os.path.basename(arquivo_pdf)}")
                    print(f"   - Tipo: {tipo_download}")
                else:
                    print(f"\n❌ FALHA NA TENTATIVA 1")
                    print(f"🚫 URL_ORIGINAL falhou: {link}")
                
                # Pequena pausa entre downloads
                time.sleep(2)
            
            # Relatório simplificado
            if arquivos_pdf_nfse:
                print(f"\n{'='*80}")
                print(f"🏆 RELATÓRIO FINAL - ESTRATÉGIAS QUE FUNCIONARAM")
                print(f"{'='*80}")
                print(f"\n🥇 ESTRATÉGIA: URL_ORIGINAL")
                print(f"   ✅ Sucessos: {len(arquivos_pdf_nfse)}/{len(links_prefeitura)} ({len(arquivos_pdf_nfse)/len(links_prefeitura)*100:.1f}%)")
                print(f"   ⚠️ ATENÇÃO: Verifique nos logs se retornou PDF direto ou imagem")
                print(f"   🔗 URLs de exemplo:")
                for url_exemplo in links_prefeitura[:3]:  # Mostrar até 3 exemplos
                    print(f"      - {url_exemplo}")
                
                print(f"\n💡 RECOMENDAÇÃO:")
                print(f"   ⚠️ TODAS as estratégias geraram imagens (conversão necessária)")
                print(f"   🔍 CONSIDERE buscar outras URLs que retornem PDF direto")
                print(f"   📈 Use APENAS a estratégia 'URL_ORIGINAL' (100% de sucesso)")
                
                print(f"\n📋 CÓDIGO OTIMIZADO SUGERIDO:")
                print(f"   # Manter apenas as top 2 estratégias:")
                print(f"   # 1. URL_ORIGINAL (100.0% sucesso) (⚠️ conversão)")
                print(f"{'='*80}")
            else:
                print(f"\n❌ ESTRATÉGIA URL_ORIGINAL FALHOU PARA TODOS OS LINKS")
        else:
            print("Nenhum link da prefeitura encontrado na página")
        
        # === NOVA LÓGICA: SEMPRE TENTAR BAIXAR XML E COBRANÇA ===
        print(f"\n✓ {len(arquivos_pdf_nfse)} PDFs de NFS-e encontrados!")
        print("🔍 Continuando busca por XML e cobrança/boleto...")
        
        # === BUSCAR ELEMENTOS DE DOWNLOAD DA DANFE ===
        print("\n=== PROCURANDO ELEMENTOS DE DOWNLOAD DA DANFE ===")
        danfe_elements = driver.find_elements(By.XPATH, "//*[contains(translate(text(), 'DANFE', 'danfe'), 'danfe')]")
        print(f"Encontrados {len(danfe_elements)} elementos com 'DANFE'")
        
        # Baixa DANFE apenas se não encontrou PDF de NFS-e
        if not arquivos_pdf_nfse:
            for i, elem in enumerate(danfe_elements):
                try:
                    text = elem.text.strip()
                    if "Download da DANFE" in text:
                        print(f"Tentando clicar no elemento DANFE {i+1}: '{text}'")
                        
                        if SELENIUM_WIRE_AVAILABLE:
                            # Capturar requisições antes do clique
                            requests_before = len(driver.requests)
                        else:
                            # Contar arquivos antes do clique
                            files_before = glob.glob(os.path.join("downloads", "*"))
                        
                        # Tentar clicar no elemento ou no seu pai
                        try:
                            elem.click()
                            print(f"Clicou no elemento DANFE {i+1}")
                            time.sleep(5)  # Aguardar mais tempo para downloads
                        except:
                            # Tentar clicar no elemento pai
                            parent = elem.find_element(By.XPATH, "..")
                            parent.click()
                            print(f"Clicou no elemento pai do DANFE {i+1}")
                            time.sleep(5)
                        
                        if SELENIUM_WIRE_AVAILABLE:
                            # Verificar novas requisições após o clique
                            new_requests = driver.requests[requests_before:]
                            print(f"Novas requisições após clique DANFE {i+1}: {len(new_requests)}")
                            
                            for req in new_requests:
                                if req.response and req.response.status_code == 200:
                                    content_type = req.response.headers.get('Content-Type', '').lower()
                                    if 'pdf' in content_type or '.pdf' in req.url.lower():
                                        print(f"PDF encontrado via requisição: {req.url}")
                                        arquivo_baixado = baixar_arquivo_da_requisicao(req)
                                        if arquivo_baixado:
                                            arquivos_baixados.append(arquivo_baixado)
                        else:
                            # Verificar novos arquivos baixados
                            files_after = glob.glob(os.path.join("downloads", "*"))
                            new_files = [f for f in files_after if f not in files_before]
                            print(f"Novos arquivos baixados após clique DANFE {i+1}: {len(new_files)}")
                            for new_file in new_files:
                                print(f"Arquivo baixado: {new_file}")
                                arquivos_baixados.append(new_file)
                        
                        # Verificar se algum download foi iniciado ou nova URL apareceu
                        current_url = driver.current_url
                        print(f"URL atual após clique: {current_url}")
                        
                except Exception as e:
                    print(f"Erro ao processar elemento DANFE {i+1}: {e}")
        
        # === BUSCAR ELEMENTOS DE DOWNLOAD DO XML (SEMPRE) ===
        print("\n=== PROCURANDO ELEMENTOS DE DOWNLOAD DO XML ===")
        xml_elements = driver.find_elements(By.XPATH, "//*[contains(translate(text(), 'XML', 'xml'), 'xml')]")
        print(f"Encontrados {len(xml_elements)} elementos com 'XML'")
        
        for i, elem in enumerate(xml_elements):
            try:
                text = elem.text.strip()
                if "Download do XML" in text or "XML da NFS-e" in text:
                    print(f"Tentando clicar no elemento XML {i+1}: '{text}'")
                    
                    if SELENIUM_WIRE_AVAILABLE:
                        # Capturar requisições antes do clique
                        requests_before = len(driver.requests)
                    else:
                        # Contar arquivos antes do clique
                        files_before = glob.glob(os.path.join("downloads", "*"))
                    
                    # Tentar clicar no elemento ou no seu pai
                    try:
                        elem.click()
                        print(f"Clicou no elemento XML {i+1}")
                        time.sleep(3)  # Aguardar mais tempo para requisições
                    except:
                        # Tentar clicar no elemento pai
                        parent = elem.find_element(By.XPATH, "..")
                        parent.click()
                        print(f"Clicou no elemento pai do XML {i+1}")
                        time.sleep(3)
                    
                    if SELENIUM_WIRE_AVAILABLE:
                        # Verificar novas requisições após o clique
                        new_requests = driver.requests[requests_before:]
                        print(f"Novas requisições após clique XML {i+1}: {len(new_requests)}")
                        
                        for req in new_requests:
                            if req.response and req.response.status_code == 200:
                                content_type = req.response.headers.get('Content-Type', '').lower()
                                if 'xml' in content_type or '.xml' in req.url.lower():
                                    print(f"XML encontrado via requisição: {req.url}")
                                    arquivo_baixado = baixar_arquivo_da_requisicao(req)
                                    if arquivo_baixado:
                                        arquivos_baixados.append(arquivo_baixado)
                                        arquivos_xml.append(arquivo_baixado)
                    else:
                        # Verificar novos arquivos baixados
                        files_after = glob.glob(os.path.join("downloads", "*"))
                        new_files = [f for f in files_after if f not in files_before]
                        print(f"Novos arquivos baixados após clique XML {i+1}: {len(new_files)}")
                        for new_file in new_files:
                            print(f"Arquivo baixado: {new_file}")
                            if new_file not in arquivos_baixados:
                                arquivos_baixados.append(new_file)
                                if new_file.lower().endswith('.xml'):
                                    arquivos_xml.append(new_file)
                    
                    # Verificar se algum download foi iniciado ou nova URL apareceu
                    current_url = driver.current_url
                    print(f"URL atual após clique: {current_url}")
                    
            except Exception as e:
                print(f"Erro ao processar elemento XML {i+1}: {e}")
        
        # === BUSCAR ELEMENTOS DE COBRANÇA/BOLETO ===
        print("\n=== PROCURANDO ELEMENTOS DE COBRANÇA/BOLETO ===")
        cobranca_selectors = [
            "//*[contains(translate(text(), 'COBRANÇA', 'cobrança'), 'cobrança')]",
            "//*[contains(translate(text(), 'BOLETO', 'boleto'), 'boleto')]",
            "//*[contains(translate(text(), 'FATURA', 'fatura'), 'fatura')]",
            "//*[contains(translate(text(), 'DUPLICATA', 'duplicata'), 'duplicata')]",
            "//*[contains(translate(text(), 'DOWNLOAD', 'download'), 'download') and contains(translate(text(), 'COBRANÇA', 'cobrança'), 'cobrança')]",
            "//*[contains(translate(text(), 'DOWNLOAD', 'download'), 'download') and contains(translate(text(), 'BOLETO', 'boleto'), 'boleto')]",
            # Seletores mais específicos para botão Download na seção de Cobranças
            "//button[contains(translate(text(), 'DOWNLOAD', 'download'), 'download')]",
            "//a[contains(translate(text(), 'DOWNLOAD', 'download'), 'download')]",
            "//*[contains(@class, 'download')]//*[contains(text(), 'Download')]",
            "//*[contains(@class, 'cobranca')]//*[contains(text(), 'Download')]",
            "//*[contains(@class, 'boleto')]//*[contains(text(), 'Download')]",
            # Busca por seção de Cobranças seguida de botão Download  
            "//*[contains(text(), 'Cobranças')]/following::*[contains(text(), 'Download')][1]",
            "//*[contains(text(), 'Boletos')]/following::*[contains(text(), 'Download')][1]"
        ]
        
        cobranca_elements = []
        for selector in cobranca_selectors:
            elements = driver.find_elements(By.XPATH, selector)
            cobranca_elements.extend(elements)
        
        # Remover duplicatas
        cobranca_elements = list(set(cobranca_elements))
        print(f"Encontrados {len(cobranca_elements)} elementos relacionados a cobrança/boleto")
        
        for i, elem in enumerate(cobranca_elements):
            try:
                text = elem.text.strip()
                tag_name = elem.tag_name
                classes = elem.get_attribute('class') or ''
                print(f"Elemento cobrança {i+1}: '{text}' (tag: {tag_name}, classes: {classes})")
                
                if any(palavra in text.lower() for palavra in ['cobrança', 'boleto', 'fatura', 'duplicata', 'download']):
                    print(f"Tentando clicar no elemento cobrança {i+1}: '{text}'")
                    
                    if SELENIUM_WIRE_AVAILABLE:
                        requests_before = len(driver.requests)
                    else:
                        files_before = glob.glob(os.path.join("downloads", "*"))
                    
                    try:
                        elem.click()
                        print(f"Clicou no elemento cobrança {i+1}")
                        time.sleep(3)
                    except:
                        try:
                            parent = elem.find_element(By.XPATH, "..")
                            parent.click()
                            print(f"Clicou no elemento pai da cobrança {i+1}")
                            time.sleep(3)
                        except:
                            print(f"Não foi possível clicar no elemento cobrança {i+1}")
                            continue
                    
                    if SELENIUM_WIRE_AVAILABLE:
                        new_requests = driver.requests[requests_before:]
                        print(f"Novas requisições após clique cobrança {i+1}: {len(new_requests)}")
                        
                        for req in new_requests:
                            if req.response and req.response.status_code == 200:
                                content_type = req.response.headers.get('Content-Type', '').lower()
                                if 'pdf' in content_type or '.pdf' in req.url.lower():
                                    print(f"PDF de cobrança encontrado via requisição: {req.url}")
                                    arquivo_baixado = baixar_arquivo_da_requisicao(req)
                                    if arquivo_baixado:
                                        arquivos_baixados.append(arquivo_baixado)
                                        # Marcar como cobrança
                                        if 'cobranca' not in arquivo_baixado.lower():
                                            novo_nome = arquivo_baixado.replace('.pdf', '_cobranca.pdf')
                                            os.rename(arquivo_baixado, novo_nome)
                                            arquivos_baixados[-1] = novo_nome
                                            print(f"Arquivo renomeado para: {novo_nome}")
                    else:
                        files_after = glob.glob(os.path.join("downloads", "*"))
                        new_files = [f for f in files_after if f not in files_before]
                        print(f"Novos arquivos baixados após clique cobrança {i+1}: {len(new_files)}")
                        for new_file in new_files:
                            print(f"Arquivo de cobrança baixado: {new_file}")
                            if new_file not in arquivos_baixados:
                                arquivos_baixados.append(new_file)
                    
            except Exception as e:
                print(f"Erro ao processar elemento cobrança {i+1}: {e}")
        
        # === BUSCAR INFORMAÇÕES DE VENCIMENTO ===
        print("\n=== PROCURANDO INFORMAÇÕES DE VENCIMENTO ===")
        vencimento_info = buscar_vencimento_na_pagina(driver)
        if vencimento_info:
            print(f"✓ Informações de vencimento encontradas: {vencimento_info}")
        else:
            print("⚠️ Nenhuma informação de vencimento encontrada")
        
        if SELENIUM_WIRE_AVAILABLE:
            # Analisar todas as requisições capturadas
            print("\n=== ANALISANDO TODAS AS REQUISIÇÕES CAPTURADAS ===")
            print(f"Total de requisições capturadas: {len(driver.requests)}")
            
            for req in driver.requests:
                if req.response and req.response.status_code == 200:
                    content_type = req.response.headers.get('Content-Type', '').lower()
                    url_lower = req.url.lower()
                    
                    # Verificar se é um arquivo PDF ou XML
                    if ('pdf' in content_type or '.pdf' in url_lower or 
                        'xml' in content_type or '.xml' in url_lower):
                        print(f"Arquivo encontrado: {req.url}")
                        print(f"  Content-Type: {content_type}")
                        
                        arquivo_baixado = baixar_arquivo_da_requisicao(req)
                        if arquivo_baixado and arquivo_baixado not in arquivos_baixados:
                            arquivos_baixados.append(arquivo_baixado)
        else:
            # Verificar todos os arquivos no diretório de download
            print("\n=== VERIFICANDO ARQUIVOS BAIXADOS ===")
            all_files = glob.glob(os.path.join("downloads", "*"))
            print(f"Total de arquivos encontrados: {len(all_files)}")
            
            for file_path in all_files:
                if file_path.lower().endswith(('.pdf', '.xml')):
                    print(f"Arquivo encontrado: {file_path}")
                    if file_path not in arquivos_baixados:
                        arquivos_baixados.append(file_path)
                        # Categorizar os arquivos por tipo
                        if file_path.lower().endswith('.xml'):
                            arquivos_xml.append(file_path)
                        elif 'nfs-e' in os.path.basename(file_path).lower():
                            arquivos_pdf_nfse.append(file_path)
                        else:
                            arquivos_outras_extensoes.append(file_path)
        
        # Procurar por links diretos no código fonte como fallback
        print("\n=== PROCURANDO LINKS DIRETOS NO CÓDIGO FONTE (FALLBACK) ===")
        
        # Padrões para URLs de download
        download_patterns = [
            r'https?://[^\s"\'<>]*download[^\s"\'<>]*\.pdf[^\s"\'<>]*',
            r'https?://[^\s"\'<>]*\.pdf[^\s"\'<>]*',
            r'https?://portal\.omie\.com\.br/[^\s"\'<>]*\.pdf[^\s"\'<>]*',
            r'https?://portal\.omie\.com\.br/[^\s"\'<>]*download[^\s"\'<>]*'
        ]
        
        found_urls = set()
        for pattern in download_patterns:
            matches = re.findall(pattern, page_source, re.IGNORECASE)
            for match in matches:
                if match not in found_urls:
                    found_urls.add(match)
                    print(f"URL de download encontrada: {match}")
        
        # Tentar baixar os arquivos encontrados
        if found_urls:
            print(f"\n=== BAIXANDO {len(found_urls)} ARQUIVOS VIA LINKS DIRETOS ===")
            for url in found_urls:
                try:
                    arquivo_baixado = baixar_arquivo(url)
                    if arquivo_baixado and arquivo_baixado not in arquivos_baixados:
                        arquivos_baixados.append(arquivo_baixado)
                except Exception as e:
                    print(f"Erro ao baixar arquivo de {url}: {e}")
        else:
            print("Nenhuma URL de download direta foi encontrada no código fonte")
            
            # Como última alternativa, vamos tentar procurar por iframes ou outras estruturas
            print("\n=== PROCURANDO ESTRUTURAS ALTERNATIVAS (IFRAMES) ===")
            iframes = driver.find_elements(By.TAG_NAME, "iframe")
            print(f"Encontrados {len(iframes)} iframes")
            
            for i, iframe in enumerate(iframes):
                try:
                    src = iframe.get_attribute("src")
                    if src and (".pdf" in src.lower() or "download" in src.lower()):
                        print(f"Iframe {i+1} com possível PDF: {src}")
                        arquivo_baixado = baixar_arquivo(src)
                        if arquivo_baixado and arquivo_baixado not in arquivos_baixados:
                            arquivos_baixados.append(arquivo_baixado)
                except Exception as e:
                    print(f"Erro ao processar iframe {i+1}: {e}")
        
        driver.quit()
        print("Navegador fechado")
        
    except Exception as e:
        print(f"Erro geral no processo: {e}")
        try:
            driver.quit()
        except:
            pass
    
    return arquivos_baixados, arquivos_pdf_nfse, arquivos_xml, arquivos_outras_extensoes, vencimento_info

def baixar_arquivo_da_requisicao(request):
    """
    Baixa um arquivo a partir de uma requisição capturada pelo Selenium Wire
    
    Args:
        request: Objeto de requisição do Selenium Wire
        
    Returns:
        str: Caminho do arquivo baixado ou None se falhou
    """
    try:
        print(f"Baixando arquivo da requisição: {request.url}")
        
        # Obter o conteúdo da resposta
        content = request.response.body
        
        # Determinar o nome do arquivo
        parsed_url = urlparse(request.url)
        filename = os.path.basename(parsed_url.path)
        
        if not filename or not filename.endswith(('.pdf', '.xml')):
            # Tentar extrair do header Content-Disposition
            content_disposition = request.response.headers.get('Content-Disposition', '')
            if 'filename=' in content_disposition:
                filename = content_disposition.split('filename=')[1].strip('"')
            else:
                # Nome padrão baseado no tipo de conteúdo
                content_type = request.response.headers.get('Content-Type', '')
                if 'pdf' in content_type:
                    filename = f"documento_{int(time.time())}.pdf"
                elif 'xml' in content_type:
                    filename = f"documento_{int(time.time())}.xml"
                else:
                    filename = f"documento_{int(time.time())}.bin"
        
        # Criar diretório se não existir
        download_dir = "downloads"
        os.makedirs(download_dir, exist_ok=True)
        
        filepath = os.path.join(download_dir, filename)
        
        # Salvar o arquivo
        with open(filepath, 'wb') as f:
            f.write(content)
        
        print(f"Arquivo baixado com sucesso: {filepath}")
        return filepath
        
    except Exception as e:
        print(f"Erro ao baixar arquivo da requisição {request.url}: {e}")
        return None

def verificar_e_processar_zip_cobranca(arquivo_local, pasta_destino, payload_task_recebido):
    """
    Verifica se um arquivo é um ZIP de cobrança e, se for, extrai seu conteúdo.
    
    Args:
        arquivo_local (str): Caminho do arquivo local
        pasta_destino (Path): Pasta de destino
        payload_task_recebido (dict): Payload original da task
        
    Returns:
        list: Lista de caminhos dos arquivos extraídos, ou [arquivo_local] se não for ZIP de cobrança
    """
    try:
        nome_arquivo = os.path.basename(arquivo_local).lower()
        
        # Verificar se é um arquivo que pode ser ZIP de cobrança
        is_potential_zip = (
            nome_arquivo.endswith('.zip') or
            'cobranca' in nome_arquivo or
            'arquivos' in nome_arquivo
        )
        
        if is_potential_zip and os.path.exists(arquivo_local):
            print(f"🔍 Verificando se {nome_arquivo} é ZIP de cobrança...")
            
            # Ler o arquivo e verificar se é realmente ZIP
            with open(arquivo_local, 'rb') as f:
                file_content = f.read()
            
            tipo_detectado = detectar_tipo_arquivo_omie(file_content)
            
            if tipo_detectado == 'zip':
                print(f"✅ ZIP detectado: {nome_arquivo}")
                
                # Tentar processar como ZIP de cobrança
                arquivos_extraidos = processar_arquivo_zip_cobranca(
                    file_content, 
                    pasta_destino, 
                    payload_task_recebido
                )
                
                if arquivos_extraidos:
                    print(f"🎉 {len(arquivos_extraidos)} arquivos extraídos de {nome_arquivo}")
                    # Retornar lista dos caminhos dos arquivos extraídos
                    return [arquivo['caminho'] for arquivo in arquivos_extraidos]
                else:
                    print(f"⚠️ Não foi possível extrair conteúdo de {nome_arquivo}, mantendo ZIP original")
                    return [arquivo_local]
            else:
                print(f"ℹ️ {nome_arquivo} não é um ZIP válido (tipo: {tipo_detectado})")
                return [arquivo_local]
        else:
            # Não é potencial ZIP de cobrança, retornar arquivo original
            return [arquivo_local]
            
    except Exception as e:
        print(f"❌ Erro ao verificar ZIP de cobrança {arquivo_local}: {e}")
        import traceback
        traceback.print_exc()
        return [arquivo_local]

def processar_arquivo_individual(arquivo_local, pasta_destino, nomes_usados):
    """
    Processa um arquivo individual, criando nome padronizado e salvando no storage persistente.
    
    Args:
        arquivo_local (str): Caminho do arquivo local
        pasta_destino (Path): Pasta de destino
        nomes_usados (dict): Dicionário de nomes já utilizados
        
    Returns:
        str: Caminho do arquivo salvo no storage persistente ou None se falhou
    """
    try:
        # Extrair nome do arquivo original
        nome_arquivo_original = os.path.basename(arquivo_local)
        
        # Determinar tipo do arquivo
        tipo_arquivo = determinar_tipo_arquivo(nome_arquivo_original)
        
        # Extrair informações para nome padronizado
        numero_nota = None
        ccm = None
        cidade = None
        
        # Tentar extrair informações do nome do arquivo
        import re
        match_nota = re.search(r'(\d+)', nome_arquivo_original)
        if match_nota:
            numero_nota = match_nota.group(1)
        
        if 'sao_paulo' in nome_arquivo_original.lower():
            cidade = "sao_paulo"
        elif 'rio_janeiro' in nome_arquivo_original.lower():
            cidade = "rio_janeiro"
        
        match_ccm = re.search(r'ccm(\d+)', nome_arquivo_original.lower())
        if match_ccm:
            ccm = match_ccm.group(1)
        
        # Gerar nome padronizado
        extensao = nome_arquivo_original.split('.')[-1] if '.' in nome_arquivo_original else 'pdf'
        nome_arquivo_base = gerar_nome_arquivo_padronizado(
            tipo_arquivo, numero_nota, ccm, cidade, extensao
        )
        
        # Verificar se o nome já foi usado e adicionar sufixo se necessário
        nome_arquivo_padronizado = nome_arquivo_base
        if nome_arquivo_base in nomes_usados:
            nomes_usados[nome_arquivo_base] += 1
            # Inserir número antes da extensão
            nome_sem_ext, ext = nome_arquivo_base.rsplit('.', 1) if '.' in nome_arquivo_base else (nome_arquivo_base, '')
            nome_arquivo_padronizado = f"{nome_sem_ext}_{nomes_usados[nome_arquivo_base]}.{ext}" if ext else f"{nome_sem_ext}_{nomes_usados[nome_arquivo_base]}"
        else:
            nomes_usados[nome_arquivo_base] = 1
        
        # Normalizar nome do arquivo para ASCII antes de salvar
        nome_arquivo_normalizado = normalize_to_ascii(nome_arquivo_padronizado)
        
        # Caminho de destino no storage persistente
        caminho_persistente = pasta_destino / nome_arquivo_normalizado
        
        # Copiar arquivo para o storage persistente
        shutil.copy2(arquivo_local, caminho_persistente)
        
        print(f"✓ Arquivo salvo: {nome_arquivo_original} -> {nome_arquivo_normalizado}")
        print(f"  📁 Caminho: {caminho_persistente}")
        print(f"  🏷️ Tipo: {tipo_arquivo}")
        if nome_arquivo_padronizado != nome_arquivo_normalizado:
            print(f"  🔄 Nome normalizado: {nome_arquivo_padronizado} -> {nome_arquivo_normalizado}")
        
        return str(caminho_persistente)
        
    except Exception as e:
        print(f"❌ Erro ao processar arquivo {arquivo_local}: {e}")
        return None

def salvar_arquivos_no_storage_persistente(arquivos_locais, pasta_destino, payload_task_recebido=None):
    """
    Salva os arquivos baixados no storage persistente da Abstra na estrutura organizada
    
    Args:
        arquivos_locais (list): Lista de caminhos dos arquivos locais
        pasta_destino (Path): Pasta de destino (persistent_dir/data/omie)
        payload_task_recebido (dict): Payload original da task para processamento de ZIP
        
    Returns:
        list: Lista de caminhos dos arquivos no storage persistente
    """
    print(f"\n=== SALVANDO {len(arquivos_locais)} ARQUIVOS NO STORAGE PERSISTENTE ===")
    
    arquivos_persistentes = []
    nomes_usados = {}  # Para evitar conflitos de nomes
    
    for item_arquivo in arquivos_locais:
        try:
            # O item pode ser um caminho de arquivo (string) ou uma lista de caminhos (se foi extraído de ZIP)
            if isinstance(item_arquivo, list):
                # Se for lista, processar cada arquivo da lista
                for arquivo_local in item_arquivo:
                    if not os.path.exists(arquivo_local):
                        print(f"Arquivo extraído não encontrado: {arquivo_local}")
                        continue
                    
                    # Processar arquivo extraído de ZIP
                    resultado = processar_arquivo_individual(arquivo_local, pasta_destino, nomes_usados)
                    if resultado:
                        arquivos_persistentes.append(resultado)
            else:
                # É um arquivo individual - verificar se é ZIP de cobrança primeiro
                arquivo_local = item_arquivo
                if not os.path.exists(arquivo_local):
                    print(f"Arquivo não encontrado: {arquivo_local}")
                    continue
                
                # ⭐ NOVIDADE: Verificar e processar ZIP de cobrança
                arquivos_a_processar = verificar_e_processar_zip_cobranca(
                    arquivo_local, pasta_destino, payload_task_recebido or {}
                )
                
                # Processar arquivo(s) resultante(s)
                for arquivo_para_processar in arquivos_a_processar:
                    if not os.path.exists(arquivo_para_processar):
                        print(f"Arquivo processado não encontrado: {arquivo_para_processar}")
                        continue
                        
                    resultado = processar_arquivo_individual(arquivo_para_processar, pasta_destino, nomes_usados)
                    if resultado:
                        arquivos_persistentes.append(resultado)
                
        except Exception as e:
            print(f"✗ Erro ao processar item de arquivo: {e}")
            import traceback
            print(f"Traceback: {traceback.format_exc()}")
    
    print(f"\n✓ {len(arquivos_persistentes)} arquivos salvos no storage persistente")
    return arquivos_persistentes

def buscar_vencimento_na_pagina(driver):
    """
    Busca informações de vencimento na página atual.
    
    Args:
        driver: Instância do WebDriver
        
    Returns:
        dict: Dicionário com informações de vencimento encontradas ou None
    """
    try:
        print("🔍 Procurando informações de vencimento na página...")
        
        # Obter o código fonte da página
        page_source = driver.page_source
        
        # Padrões para buscar datas de vencimento
        import re
        from datetime import datetime
        
        vencimento_patterns = [
            # Padrões com texto "vencimento"
            r'vencimento[:\s]*([0-3]?[0-9][/\-][0-1]?[0-9][/\-][2-9][0-9]{3})',
            r'venc[:\s]*([0-3]?[0-9][/\-][0-1]?[0-9][/\-][2-9][0-9]{3})',
            r'data\s+de\s+vencimento[:\s]*([0-3]?[0-9][/\-][0-1]?[0-9][/\-][2-9][0-9]{3})',
            
            # Padrões com texto "due date" (inglês)
            r'due\s+date[:\s]*([0-3]?[0-9][/\-][0-1]?[0-9][/\-][2-9][0-9]{3})',
            
            # Padrões genéricos de data (próximos a palavras-chave)
            r'(?:vencimento|venc|due|prazo)[^0-9]*([0-3]?[0-9][/\-][0-1]?[0-9][/\-][2-9][0-9]{3})',
            
            # Padrões em tabelas ou campos específicos
            r'<td[^>]*>\s*vencimento[^<]*</td>\s*<td[^>]*>\s*([0-3]?[0-9][/\-][0-1]?[0-9][/\-][2-9][0-9]{3})',
            r'<span[^>]*>\s*vencimento[^<]*</span>[^<]*<[^>]*>\s*([0-3]?[0-9][/\-][0-1]?[0-9][/\-][2-9][0-9]{3})',
        ]
        
        vencimentos_encontrados = []
        
        for i, pattern in enumerate(vencimento_patterns, 1):
            matches = re.findall(pattern, page_source, re.IGNORECASE)
            if matches:
                print(f"  Padrão {i} encontrou {len(matches)} datas: {matches}")
                vencimentos_encontrados.extend(matches)
        
        # Remover duplicatas e validar datas
        datas_validas = []
        for data_str in set(vencimentos_encontrados):
            try:
                # Tentar parsear a data
                for formato in ['%d/%m/%Y', '%d-%m-%Y', '%m/%d/%Y', '%m-%d-%Y']:
                    try:
                        data_obj = datetime.strptime(data_str, formato)
                        # Verificar se a data é razoável (não muito antiga nem muito futura)
                        ano_atual = datetime.now().year
                        if 2020 <= data_obj.year <= ano_atual + 5:
                            datas_validas.append({
                                'data_original': data_str,
                                'data_formatada': data_obj.strftime('%d/%m/%Y'),
                                'data_iso': data_obj.strftime('%Y-%m-%d'),
                                'timestamp': data_obj.timestamp()
                            })
                            break
                    except ValueError:
                        continue
            except Exception as e:
                print(f"  Erro ao processar data '{data_str}': {e}")
        
        # Buscar também por elementos visíveis na página
        try:
            vencimento_elements = driver.find_elements(By.XPATH, "//*[contains(translate(text(), 'VENCIMENTO', 'vencimento'), 'vencimento')]")
            print(f"  Encontrados {len(vencimento_elements)} elementos com 'vencimento'")
            
            for elem in vencimento_elements:
                try:
                    texto = elem.text.strip()
                    if texto and len(texto) < 200:  # Evitar textos muito longos
                        print(f"    Texto do elemento: '{texto}'")
                        # Buscar datas no texto do elemento
                        for pattern in vencimento_patterns[:3]:  # Usar apenas os padrões mais simples
                            matches = re.findall(pattern, texto, re.IGNORECASE)
                            if matches:
                                for data_str in matches:
                                    if data_str not in [d['data_original'] for d in datas_validas]:
                                        try:
                                            for formato in ['%d/%m/%Y', '%d-%m-%Y']:
                                                try:
                                                    data_obj = datetime.strptime(data_str, formato)
                                                    if 2020 <= data_obj.year <= datetime.now().year + 5:
                                                        datas_validas.append({
                                                            'data_original': data_str,
                                                            'data_formatada': data_obj.strftime('%d/%m/%Y'),
                                                            'data_iso': data_obj.strftime('%Y-%m-%d'),
                                                            'timestamp': data_obj.timestamp(),
                                                            'elemento_texto': texto[:100]
                                                        })
                                                        break
                                                except ValueError:
                                                    continue
                                        except Exception:
                                            continue
                except Exception as e:
                    print(f"    Erro ao processar elemento: {e}")
        except Exception as e:
            print(f"  Erro ao buscar elementos de vencimento: {e}")
        
        if datas_validas:
            # Ordenar por data (mais próxima primeiro)
            datas_validas.sort(key=lambda x: x['timestamp'])
            
            resultado = {
                'total_encontradas': len(datas_validas),
                'datas': datas_validas,
                'proxima_data': datas_validas[0] if datas_validas else None,
                'todas_datas': [d['data_formatada'] for d in datas_validas]
            }
            
            print(f"✓ {len(datas_validas)} datas de vencimento válidas encontradas:")
            for data in datas_validas:
                print(f"  - {data['data_formatada']} (original: {data['data_original']})")
            
            return resultado
        else:
            print("⚠️ Nenhuma data de vencimento válida encontrada")
            return None
            
    except Exception as e:
        print(f"❌ Erro ao buscar vencimento: {e}")
        import traceback
        print(f"Traceback: {traceback.format_exc()}")
        return None

def baixar_arquivo(url, date_str=None, thread_id_str=None):
    """
    Baixa um arquivo da URL fornecida
    
    Args:
        url (str): URL do arquivo para download
        date_str (str): Data para estrutura de pastas
        thread_id_str (str): ID do thread/processo para estrutura de pastas
        
    Returns:
        str: Caminho do arquivo baixado ou None se falhou
    """
    try:
        print(f"Baixando arquivo de: {url}")
        
        # Headers para simular um navegador real
        headers = {
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36'
        }
        
        # Fazer a requisição
        response = requests.get(url, stream=True, headers=headers, timeout=30)
        response.raise_for_status()
        
        # Determinar o nome do arquivo
        parsed_url = urlparse(url)
        filename = os.path.basename(parsed_url.path)
        
        if not filename or not filename.endswith(('.pdf', '.xml')):
            # Tentar extrair do header Content-Disposition
            content_disposition = response.headers.get('Content-Disposition', '')
            if 'filename=' in content_disposition:
                filename = content_disposition.split('filename=')[1].strip('"')
            else:
                # Nome padrão baseado no tipo de conteúdo
                content_type = response.headers.get('Content-Type', '')
                if 'pdf' in content_type:
                    filename = f"documento_{int(time.time())}.pdf"
                elif 'xml' in content_type:
                    filename = f"documento_{int(time.time())}.xml"
                else:
                    filename = f"documento_{int(time.time())}.bin"
        
        # Criar diretório usando estrutura de pastas correta
        if date_str and thread_id_str:
            download_dir = os.path.join(get_persistent_dir(), date_str, thread_id_str)
        else:
            download_dir = "downloads"
        os.makedirs(download_dir, exist_ok=True)
        
        filepath = os.path.join(download_dir, filename)
        
        # Ler todo o conteúdo para análise
        content = b''
        for chunk in response.iter_content(chunk_size=8192):
            content += chunk
        
        # Verificar se é um ZIP de cobrança antes de salvar
        content_type = response.headers.get('Content-Type', '').lower()
        tipo_detectado = detectar_tipo_arquivo_omie(content, os.path.splitext(filename)[1])
        
        print(f"📋 Análise do arquivo baixado:")
        print(f"   - Nome: {filename}")
        print(f"   - Content-Type: {content_type}")
        print(f"   - Tipo detectado: {tipo_detectado}")
        print(f"   - Tamanho: {len(content)} bytes")
        
        # Se for ZIP e parecer ser de cobrança, tentar extrair
        if tipo_detectado == 'zip' and ('cobranca' in filename.lower() or 'zip' in content_type):
            print(f"🔄 ZIP de cobrança detectado! Tentando extrair conteúdo...")
            
            # Criar estrutura de pastas se não existir
            if date_str and thread_id_str:
                pasta_destino = Path(get_persistent_dir()) / date_str / thread_id_str
            else:
                pasta_destino = Path("downloads")
            pasta_destino.mkdir(parents=True, exist_ok=True)
            
            # Tentar processar como ZIP de cobrança
            payload_fake = {'identificador_processo': thread_id_str or 'unknown'}
            arquivos_extraidos = processar_arquivo_zip_cobranca(content, pasta_destino, payload_fake)
            
            if arquivos_extraidos:
                print(f"✅ {len(arquivos_extraidos)} arquivos extraídos do ZIP de cobrança!")
                # Retornar lista de caminhos dos arquivos extraídos
                return [arquivo['caminho'] for arquivo in arquivos_extraidos]
            else:
                print(f"⚠️ Não foi possível extrair arquivos do ZIP, salvando ZIP original...")
        
        # Salvar o arquivo original (se não foi ZIP processado ou se falhou a extração)
        with open(filepath, 'wb') as f:
            f.write(content)
        
        print(f"Arquivo baixado com sucesso: {filepath}")
        return filepath
        
    except Exception as e:
        print(f"Erro ao baixar arquivo de {url}: {e}")
        return None

# ========================= CÓDIGO PRINCIPAL =========================

def eh_link_prefeitura(url):
    """
    Identifica se um link é de prefeitura/governo (link direto da NFS-e).
    
    Args:
        url (str): URL para verificar
        
    Returns:
        bool: True se for link da prefeitura
    """
    if not url:
        return False
        
    url_lower = url.lower()
    
    # ❌ EXCLUSÕES: Arquivos que NÃO são links da prefeitura
    exclusoes = [
        # Extensões de imagem/mídia
        '.png', '.jpg', '.jpeg', '.gif', '.svg', '.ico', '.webp',
        # Recursos estáticos
        '.css', '.js', '.woff', '.ttf', '.eot',
        # Domínios do Omie (não são prefeitura)
        'omie.com', 'cdn.omie', 'click.omie', 'portal.omie',
        # Links de tracking e analytics
        'track/', 'analytics', 'google.com', 'gstatic.com'
    ]
    
    # Verificar exclusões primeiro
    for exclusao in exclusoes:
        if exclusao in url_lower:
            return False
    
    # ✅ DOMÍNIOS GOVERNAMENTAIS (somente se não foi excluído acima)
    dominios_gov = [
        '.gov.br',
        'prefeitura.',
        'receita.',
        'fazenda.',
        'tributacao.',
        'nfse.',
        'nfe.',
        '.pmf.',
        '.pmp.',
        'issdigital.',
        'webiss.'
    ]
    
    # ✅ PADRÕES DE URL DE NOTA FISCAL GOVERNAMENTAL
    padroes_nfse = [
        'notaprint.aspx',
        'notaprintpdf.aspx', 
        'contribuinte/nota',
        'ccm=',
        'cod=',
        'numero=',
        'chave=',
        'verificacao=',
        'inscricao='
    ]
    
    # Verificar domínios governamentais
    for dominio in dominios_gov:
        if dominio in url_lower:
            # Se é domínio governo, deve ter padrão de NFS-e para ser válido
            for padrao in padroes_nfse:
                if padrao in url_lower:
                    return True
            return True  # Domínio gov é suficiente
    
    return False

def processar_downloads_omie_novo_formato(url_omie, pasta_destino, payload_task_recebido):
    """
    Processa downloads do Omie com novo formato que inclui todos os campos do payload original.
    TRATA LINKS DA PREFEITURA DE FORMA ESPECIAL (tenta PDF direto primeiro).
    
    Args:
        url_omie (str): URL do portal Omie ou prefeitura
        pasta_destino (Path): Pasta de destino para os arquivos
        payload_task_recebido (dict): Payload original da task para incluir na saída
        
    Returns:
        tuple: (payload_task, erro)
    """
    try:
        print(f"Iniciando processo de download para URL: {url_omie}")
        
        # 🎯 VERIFICAR SE É LINK DA PREFEITURA (TRATAMENTO ESPECIAL)
        if eh_link_prefeitura(url_omie):
            print(f"🏛️ LINK DA PREFEITURA DETECTADO - Aplicando lógica especial")
            print(f"📋 URL: {url_omie}")
            
            # Tratar como link direto da prefeitura
            resultado = baixar_pdf_prefeitura(url_omie)
            
            if resultado and len(resultado) == 2 and resultado[0]:
                arquivo_baixado, foi_pdf_direto = resultado
                
                # Mover o arquivo para a pasta correta
                nome_arquivo = os.path.basename(arquivo_baixado)
                arquivo_final = pasta_destino / nome_arquivo
                
                # Copiar o arquivo
                import shutil
                shutil.copy2(arquivo_baixado, arquivo_final)
                
                print(f"✅ Link da prefeitura processado com sucesso!")
                if foi_pdf_direto:
                    print(f"🎯 PDF DIRETO - Qualidade máxima!")
                else:
                    print(f"🔄 Conversão de imagem - Qualidade pode ser inferior")
                
                # Organizar para retorno
                arquivos_baixados = [str(arquivo_final)]
                arquivos_pdf_nfse = [str(arquivo_final)]
                arquivos_xml = []
                arquivos_outras_extensoes = []
                vencimento_info = None
                
            else:
                print(f"❌ Falha ao processar link da prefeitura")
                return None, "Falha ao baixar arquivo da prefeitura"
        else:
            # Processamento normal do Omie
            print(f"🌐 LINK DO OMIE - Processamento normal")
            
            # Executar o processo de download passando parâmetros de estrutura de pastas
            date_str = payload_task_recebido.get('data_recebimento')
            thread_id_str = payload_task_recebido.get('identificador_processo')
            resultado_download = baixar_pdfs_omie(url_omie, date_str, thread_id_str)
            
            # Verificar se o resultado inclui informações de vencimento
            if len(resultado_download) == 5:  # (arquivos_baixados, arquivos_pdf_nfse, arquivos_xml, arquivos_outras_extensoes, vencimento_info)
                arquivos_baixados, arquivos_pdf_nfse, arquivos_xml, arquivos_outras_extensoes, vencimento_info = resultado_download
            else:  # Formato antigo sem vencimento_info
                arquivos_baixados, arquivos_pdf_nfse, arquivos_xml, arquivos_outras_extensoes = resultado_download
                vencimento_info = None
        
        if not arquivos_baixados:
            return None, "Nenhum arquivo foi baixado"
        
        print(f"\n🎉 Total de arquivos baixados: {len(arquivos_baixados)}")
        
        # Salvar todos os arquivos no storage persistente
        arquivos_persistentes = salvar_arquivos_no_storage_persistente(arquivos_baixados, pasta_destino, payload_task_recebido)
        
        if not arquivos_persistentes:
            return None, "Falha ao salvar arquivos no storage persistente"
        
        # Organizar arquivos por tipo com classificação mais precisa
        arquivos_organizados = []
        
        for arquivo_persistente in arquivos_persistentes:
            nome_arquivo = os.path.basename(arquivo_persistente)
            tipo_arquivo = determinar_tipo_arquivo(nome_arquivo)
            
            arquivo_info = {
                "nome": nome_arquivo,
                "caminho": str(arquivo_persistente),
                "tipo": tipo_arquivo,
                "tamanho": os.path.getsize(arquivo_persistente) if os.path.exists(arquivo_persistente) else 0
            }
            arquivos_organizados.append(arquivo_info)
        
        # Criar payload individual para cada arquivo (formato solicitado)
        payloads_individuais = []
        # Incluir arquivos já processados (anexos + links) + arquivos atuais
        total_arquivos_processaveis = payload_task_recebido.get("total_arquivos_processaveis", 0)
        total_processados = total_arquivos_processaveis + len(arquivos_organizados)
        
        for i, arquivo_info in enumerate(arquivos_organizados, 1):
            # Criar payload individual com todos os campos do payload original + informações específicas
            vencimento_data = None
            if vencimento_info and vencimento_info.get("datas") and len(vencimento_info["datas"]) > 0:
                vencimento_data = vencimento_info["datas"][0].get("data_formatada")
            
            payload_individual = {
                    **payload_task_recebido,  # Incluir todos os campos do payload original
                    "vencimento_info": vencimento_data,
                    "filename": arquivo_info['nome'],
                    "source": "omie", 
                    "total_arquivos_processados": total_processados,
                }

            if arquivo_info['tipo'] == 'xml':
                payload_individual["xml_path"] = arquivo_info['caminho']
            if arquivo_info['tipo'] in ['pdf', 'nfse', 'nfe', 'cobranca']:
                payload_individual["path"] = arquivo_info['caminho']

            payloads_individuais.append(payload_individual)
        
        return payloads_individuais, None
        
    except Exception as e:
        erro_msg = f"Erro ao processar downloads do Omie: {str(e)}"
        print(f"❌ {erro_msg}")
        print(f"📋 Traceback: {traceback.format_exc()}")
        return None, erro_msg

def processar_downloads_omie(url_omie, pasta_destino):
    """
    Processa downloads do Omie de forma organizada (formato antigo - mantido para compatibilidade)
    
    Args:
        url_omie (str): URL do portal Omie
        pasta_destino (Path): Pasta de destino para os arquivos
        
    Returns:
        tuple: (payload_task, erro)
    """
    try:
        print(f"Iniciando processo de download para URL: {url_omie}")
        
        # Executar o processo de download (mantendo a função original)
        resultado_download = baixar_pdfs_omie(url_omie)
        
        # Verificar se o resultado inclui informações de vencimento
        if len(resultado_download) == 5:  # Nova versão com vencimento
            arquivos_baixados, arquivos_pdf_nfse, arquivos_xml, arquivos_outras_extensoes, vencimento_info = resultado_download
        else:  # Versão antiga sem vencimento
            arquivos_baixados, arquivos_pdf_nfse, arquivos_xml, arquivos_outras_extensoes = resultado_download
            vencimento_info = None
        
        if not arquivos_baixados:
            return None, "Nenhum arquivo foi baixado com sucesso"
        
        print(f"\n🎉 Total de arquivos baixados: {len(arquivos_baixados)}")
        
        # Salvar todos os arquivos no storage persistente
        arquivos_persistentes = salvar_arquivos_no_storage_persistente(arquivos_baixados, pasta_destino, payload_task_recebido)
        
        if not arquivos_persistentes:
            return None, "Falha ao salvar arquivos no storage persistente"
        
        # Organizar arquivos por tipo com classificação mais precisa
        arquivos_organizados = []
        
        for arquivo_persistente in arquivos_persistentes:
            nome_arquivo = os.path.basename(arquivo_persistente)
            tipo_arquivo = determinar_tipo_arquivo(nome_arquivo)
            
            # Mapear tipos internos para tipos da task
            if tipo_arquivo == 'nfse':
                tipo_task = "pdf_nfse"
            elif tipo_arquivo == 'xml':
                tipo_task = "xml"
            elif tipo_arquivo == 'nfe':
                tipo_task = "pdf_nfe"
            elif tipo_arquivo == 'cobranca':
                tipo_task = "pdf_cobranca"
            else:
                tipo_task = "pdf"
            
            arquivos_organizados.append({
                "tipo": tipo_task,
                "filename": nome_arquivo,
                "path": arquivo_persistente,
                "url": url_omie
            })
            
            print(f"📄 Arquivo organizado: {nome_arquivo} -> tipo: {tipo_task}")
        
        # Filtrar arquivos por tipo
        arquivos_nfse = [arq for arq in arquivos_organizados if arq["tipo"] == "pdf_nfse"]
        arquivos_xml = [arq for arq in arquivos_organizados if arq["tipo"] == "xml"]
        arquivos_cobranca = [arq for arq in arquivos_organizados if arq["tipo"] == "pdf_cobranca"]
        arquivos_outros_pdfs = [arq for arq in arquivos_organizados if arq["tipo"] == "pdf"]
        
        # Incluir TODOS os arquivos encontrados (NFS-e, XML, cobrança, etc.)
        arquivos_principais = arquivos_organizados  # Enviar todos os arquivos
        
        # Determinar tipo principal baseado no que foi encontrado
        if arquivos_nfse:
            tipo_principal = "NFS-e"
        elif arquivos_xml:
            tipo_principal = "XML"
        elif arquivos_cobranca:
            tipo_principal = "Cobrança"
        else:
            tipo_principal = "PDF"
        
        print(f"\n✓ Preparando envio de {len(arquivos_principais)} arquivos")
        print(f"📊 Resumo dos arquivos encontrados:")
        print(f"   - PDFs NFS-e: {len(arquivos_nfse)}")
        print(f"   - XMLs: {len(arquivos_xml)}")
        print(f"   - Cobrança/Boleto: {len(arquivos_cobranca)}")
        print(f"   - Outros PDFs: {len(arquivos_outros_pdfs)}")
        print(f"   - Tipo principal: {tipo_principal}")
        
        payload_resultado = {
            "arquivos": arquivos_principais,
            "source": "omie",
            "url_omie": url_omie,
            "total_arquivos": len(arquivos_persistentes),
            "pdfs_nfse": len(arquivos_nfse),
            "xmls": len(arquivos_xml),
            "cobrancas": len(arquivos_cobranca),
            "outros": len(arquivos_outros_pdfs),
            "tipo_principal": tipo_principal
        }
        
        # Adicionar informações de vencimento se disponíveis (simplificado)
        if vencimento_info and vencimento_info.get('proxima_data'):
            payload_resultado["vencimento"] = vencimento_info['proxima_data']['data_formatada']
            print(f"✓ Informações de vencimento adicionadas ao payload: {payload_resultado['vencimento']}")
        else:
            payload_resultado["vencimento"] = None
            print("ℹ️ Nenhuma informação de vencimento encontrada")
        
        return payload_resultado, None
        
    except Exception as e:
        return None, f"Erro ao processar downloads: {e}"


# Código principal da tasklet adaptado para múltiplos links
try:
    task = get_trigger_task()
    print(f"📥 Task recebida: {task.type}")
    print(f"📋 Payload: {task.payload}")

    # Novo formato da task
    task_data = task.payload
    payload_task_recebido = task_data.copy()  # Manter o payload original para incluir na saída
    
    # Extrair campos específicos do novo formato
    links = task_data.get("links", [])
    email_body = task_data.get("email_body", "")
    email_from = task_data.get("email_from", "")
    email_subject = task_data.get("email_subject", "")
    identificador_processo = task_data.get("identificador_processo", "")
    data_recebimento = task_data.get("data_recebimento", "")
    tem_anexos = task_data.get("tem_anexos", False)
    total_arquivos_processaveis = task_data.get("total_arquivos_processaveis", 0)
    
    # Manter compatibilidade com formato antigo
    anexo_e_link = task_data.get("anexo_e_link", True)
    links_categoria_diferente = task_data.get("links_categoria_diferente", True)

    if anexo_e_link is True or anexo_e_link == "true":
        time.sleep(300)

    # Se não vier 'links', tenta formato antigo
    if not links:
        url_omie = task_data.get('url') or task_data.get('link')
        if not url_omie:
            print("❌ Nenhum link ou URL recebido na task")
            task.complete()
            exit()
        links = [url_omie]

    # Garante que cada elemento de links seja uma string (URL)
    links_flat = []
    for l in links:
        if isinstance(l, list):
            links_flat.extend([x for x in l if isinstance(x, str)])
        elif isinstance(l, str):
            links_flat.append(l)
    links = links_flat

    # Filtrar links inválidos antes do processamento
    print(f"� Filtrando links inválidos de {len(links)} links recebidos...")
    links_validos = []
    links_ignorados = []
    
    # Extensões de arquivos que devem ser ignoradas
    extensoes_ignoradas = ['.png', '.gif', '.jpg', '.jpeg', '.svg', '.ico', '.bmp', '.webp', '.tiff', '.css', '.js', '.woff', '.ttf', '.eot']
    
    # Domínios/caminhos que devem ser ignorados
    dominios_ignorados = [
        'www.omie.com.br/',
        'www.omie.com.br',  
        'fonts.googleapis.com',
        'fonts.gstatic.com',
        'www.google.com/recaptcha',
        'www.gstatic.com',
        'track/open.php',
        'analytics',
        'cdn.omie.com.br/images/'
    ]
    
    for i, link in enumerate(links):
        link_lower = link.lower()
        
        # Verificar domínios/caminhos ignorados
        ignorar_link = False
        for dominio in dominios_ignorados:
            if dominio in link_lower:
                print(f"  ❌ Link {i+1} ignorado (domínio/caminho inválido): {link}")
                links_ignorados.append(link)
                ignorar_link = True
                break
        
        if ignorar_link:
            continue
        
        # Verificar se termina com extensões de imagem ou outros arquivos estáticos
        if any(link_lower.endswith(ext) or ext + '?' in link_lower for ext in extensoes_ignoradas):
            print(f"  ❌ Link {i+1} ignorado (extensão inválida): {link}")
            links_ignorados.append(link)
            continue
        
        # Verificar se é um link válido (contém protocolo)
        if not link.startswith(('http://', 'https://')):
            print(f"  ❌ Link {i+1} ignorado (não é URL válida): {link}")
            links_ignorados.append(link)
            continue
        
        # Link é válido
        links_validos.append(link)
        print(f"  ✅ Link {i+1} válido: {link}")
    
    links = links_validos
    
    print(f"📊 Resultado da filtragem:")
    print(f"   - Links válidos: {len(links_validos)}")
    print(f"   - Links ignorados: {len(links_ignorados)}")
    
    if not links:
        print("❌ Nenhum link válido para processar")
        task.complete()
        exit()

    print(f"�🔗 Processando {len(links)} links válidos...")
    print(f"📋 anexo_e_link: {anexo_e_link}")
    print(f"📋 links_categoria_diferente: {links_categoria_diferente}")

    # Remover links duplicados mantendo ordem
    links_unicos = []
    seen = set()
    for link in links:
        if link not in seen:
            seen.add(link)
            links_unicos.append(link)
    
    if len(links_unicos) != len(links):
        print(f"🔄 Removidos {len(links) - len(links_unicos)} links duplicados")
        links = links_unicos

    # 🎯 IDENTIFICAR E PRIORIZAR LINKS DA PREFEITURA
    links_prefeitura = []
    links_omie = []
    
    print(f"\n🔍 ANALISANDO {len(links)} LINKS PARA CLASSIFICAÇÃO:")
    for i, link in enumerate(links, 1):
        # Verificar se é link da prefeitura (gov.br, receita, nota fiscal, etc.)
        is_prefeitura = eh_link_prefeitura(link)
        print(f"  Link {i}: {'🏛️ PREFEITURA' if is_prefeitura else '🌐 OMIE'} - {link}")
        
        if is_prefeitura:
            links_prefeitura.append(link)
        else:
            links_omie.append(link)
    
    # Reorganizar: prefeitura primeiro, depois Omie
    links_organizados = links_prefeitura + links_omie
    
    if links_prefeitura:
        print(f"🎯 LINKS DA PREFEITURA ENCONTRADOS: {len(links_prefeitura)} (processados primeiro)")
        for i, link in enumerate(links_prefeitura, 1):
            print(f"   {i}. {link}")
    
    # Usar links organizados
    links = links_organizados

    pasta_destino = criar_estrutura_pastas(data_recebimento, identificador_processo)
    if not pasta_destino:
        print("❌ Erro ao criar estrutura de pastas")
        task.complete()
        exit()

    arquivos_baixados = []
    links_com_erro = []

    arquivos_ja_baixados = set()  # Para evitar duplicatas
    
    for i, link in enumerate(links):
        print(f"\n🔗 === PROCESSANDO LINK {i+1}/{len(links)} ===")
        if not isinstance(link, str):
            print(f"❌ Link {i+1} não é uma string de URL: {link}")
            links_com_erro.append(link)
            continue
        
        # 🎯 Mostrar tipo de link
        if eh_link_prefeitura(link):
            print(f"🏛️ TIPO: Link da Prefeitura (PDF direto prioritário)")
        else:
            print(f"🌐 TIPO: Link do Omie (navegação por portal)")
        
        try:
            # Usar nova função que inclui payload original
            payloads_individuais, erro = processar_downloads_omie_novo_formato(link, pasta_destino, payload_task_recebido)
            if erro or not payloads_individuais:
                print(f"❌ Falha ao baixar link {i+1}: {link}")
                links_com_erro.append(link)
            else:
                # Verificar duplicatas e enviar tasks imediatamente
                novos_arquivos = []
                for payload in payloads_individuais:
                    # Verificar múltiplas chaves possíveis para o nome do arquivo
                    nome_arquivo = payload.get('filename') or payload.get('nome_arquivo') or payload.get('nome') or 'unknown'
                    if nome_arquivo not in arquivos_ja_baixados:
                        arquivos_ja_baixados.add(nome_arquivo)
                        novos_arquivos.append(payload)
                        
                        # Determinar tipo de task baseado no arquivo
                        if payload.get("xml_path"):
                            tipo_task = "xml"
                            print(f"📤 Enviando task 'xml': {nome_arquivo}")
                        else:
                            tipo_task = "arquivo_pdf" 
                            print(f"📤 Enviando task 'arquivo_pdf': {nome_arquivo}")
                        
                        # Enviar task imediatamente
                        send_task(tipo_task, payload)
                        time.sleep(120)
                        
                    else:
                        print(f"⚠️ Arquivo duplicado ignorado: {nome_arquivo}")
                
                if novos_arquivos:
                    print(f"✅ Link {i+1} processado com sucesso! ({len(novos_arquivos)} arquivos e tasks enviadas)")
                    arquivos_baixados.extend(novos_arquivos)  # Adicionar apenas arquivos novos
                else:
                    print(f"⚠️ Link {i+1} processado, mas todos os arquivos eram duplicatas")
        except Exception as e:
            print(f"❌ Erro ao processar link {i+1}: {str(e)}")
            links_com_erro.append(link)

    print(f"\n=== RESUMO DO PROCESSAMENTO ===")
    print(f"✅ Arquivos baixados: {len(arquivos_baixados)}")
    print(f"❌ Links com erro: {len(links_com_erro)}")

    # Verificar duplicatas por filename
    arquivos_unicos = []
    arquivos_vistos = set()
    
    for arquivo in arquivos_baixados:
        # Usar múltiplas chaves possíveis para identificar o arquivo
        chave = arquivo.get("filename") or arquivo.get("nome_arquivo") or arquivo.get("nome") or "unknown"
        if chave not in arquivos_vistos:
            arquivos_vistos.add(chave)
            arquivos_unicos.append(arquivo)

    print(f"📊 Total de arquivos únicos: {len(arquivos_unicos)}")

    # Se nenhum arquivo foi baixado, enviar erro
    if not arquivos_unicos:
        if not anexo_e_link and not links_categoria_diferente:
            print("❌ Nenhum arquivo encontrado e condições permitem envio de erro")
            payload_erro = {
                "email_body": email_body,
                "email_from": email_from,
                "email_subject": email_subject,
                "identificador_processo": identificador_processo,
                "data_recebimento": data_recebimento,
                "tem_anexos": tem_anexos,
                "total_arquivos_processaveis": total_arquivos_processaveis,
                "links": links,
                "msg_erro": "Erro ao fazer o download dos links via omie"
            }
            send_task("erro", payload_erro)
            print("📤 Task de erro enviada!")
        else:
            print("⚠️ Nenhum arquivo encontrado, mas condições não permitem envio de erro")
            print(f"📋 anexo_e_link: {anexo_e_link}")
            print(f"📋 links_categoria_diferente: {links_categoria_diferente}")
        task.complete()
        exit()

    # Calcular total de arquivos processados (só conta únicos, não duplicatas)
    total_arquivos_processados = total_arquivos_processaveis + len(arquivos_unicos)

    # Enviar tasks para cada arquivo
    for arquivo in arquivos_unicos:
        # Criar payload base com dados originais
        payload_base = {
            **payload_task_recebido,  # Incluir todos os campos do payload original
            "links": links,
            "total_arquivos_processados": total_arquivos_processados,
            "filename": arquivo.get("filename") or arquivo.get("nome_arquivo") or arquivo.get("nome") or "unknown",
            "source": "omie"
        }

        # Adicionar vencimento_info se disponível
        if arquivo.get("vencimento_info"):
            payload_base["vencimento_info"] = arquivo.get("vencimento_info")
        # Determinar tipo de task e adicionar path correspondente
        tipo_arquivo = arquivo.get("tipo_arquivo", "pdf")
        filename = arquivo.get("filename") or arquivo.get("nome_arquivo") or arquivo.get("nome") or "unknown"
        if tipo_arquivo == "xml" or filename.endswith(".xml"):
            payload_base["xml_path"] = arquivo.get("path") or arquivo.get("xml_path") or arquivo.get("caminho")
            tipo_task = "xml"
        else:
            payload_base["path"] = arquivo.get("path") or arquivo.get("caminho")
            tipo_task = "arquivo_pdf"

        print(f"� Enviando task '{tipo_task}': {arquivo.get('filename', 'N/A')}")
        # send_task(tipo_task, payload_base) # Comentado - tasks já enviadas durante processamento individual

    task.complete()
    print("✅ Tasklet concluído!")

except Exception as e:
    print(f"❌ ERRO na execução da tasklet: {e}")
    print(f"📋 Traceback completo: {traceback.format_exc()}")
    try:
        task = get_trigger_task()
        task.complete()
    except:
        print("⚠️ Erro ao completar task")
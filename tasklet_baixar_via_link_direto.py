# ================================================================================================
# TASKLET BAIXAR VIA LINK DIRETO - VERSÃO OTIMIZADA E SIMPLIFICADA
# ================================================================================================
# 
# Otimizações implementadas:
# 1. Processamento de múltiplos links por email
# 2. Estratégia de download direto via requests primeiro
# 3. Detecção específica para prefeituras (.gov.br) com &imprimir=1
# 4. Conversão automática de imagem para PDF quando necessário
# 5. Formato de envio de tasks padronizado com tasklet_baixar_via_brudam
#
# ================================================================================================

from abstra.tasks import get_trigger_task, send_task
from abstra.files import get_persistent_dir
import requests
import re
import time
import traceback
from pathlib import Path
from urllib.parse import urlparse, parse_qs, urlencode, urlunparse
from datetime import datetime
import io
import unicodedata

# Import para conversão de imagem para PDF
try:
    from PIL import Image
    PIL_AVAILABLE = True
    print("✓ Pillow disponível para conversão de imagem para PDF")
except ImportError as e:
    PIL_AVAILABLE = False
    print(f"⚠️ Pillow não disponível: {e}")

# Import para Selenium (última tentativa)
try:
    from selenium import webdriver
    from selenium.webdriver.chrome.options import Options
    from selenium.webdriver.common.by import By
    from selenium.webdriver.support.ui import WebDriverWait
    from selenium.webdriver.support import expected_conditions as EC
    SELENIUM_AVAILABLE = True
    print("✓ Selenium disponível para casos complexos")
except ImportError as e:
    SELENIUM_AVAILABLE = False
    print(f"⚠️ Selenium não disponível: {e}")

# ================================================================================================
# FUNÇÕES DE ESTRUTURA DE PASTAS E ARQUIVOS
# ================================================================================================

def normalize_to_ascii(text: str) -> str:
    text = text.replace('\ufffd', 'A')
    # Normalize to NFKD form and remove combining marks
    nfkd = unicodedata.normalize('NFKD', text)
    return ''.join([c for c in nfkd if not unicodedata.combining(c)])

def criar_estrutura_pastas_link_direto():
    """Cria estrutura de pastas organizada no diretório persistente"""
    try:
        persistent_dir = get_persistent_dir()
        data_str = datetime.now().strftime("%Y-%m-%d")
        pasta_destino = Path(persistent_dir) / data_str / "link_direto"
        pasta_destino.mkdir(parents=True, exist_ok=True)
        return pasta_destino
    except Exception as e:
        print(f"❌ Erro ao criar estrutura de pastas: {e}")
        return None

def gerar_nome_arquivo_unico(pasta_destino, nome_base, extensao):
    """Gera um nome único para o arquivo, evitando duplicatas"""
    # Normalizar o nome base para ASCII
    nome_base_normalizado = normalize_to_ascii(nome_base)
    
    nome_arquivo = f"{nome_base_normalizado}.{extensao}"
    caminho_completo = pasta_destino / nome_arquivo
    
    if not caminho_completo.exists():
        return nome_arquivo
    
    contador = 1
    while True:
        nome_arquivo = f"{nome_base_normalizado}_{contador}.{extensao}"
        caminho_completo = pasta_destino / nome_arquivo
        if not caminho_completo.exists():
            return nome_arquivo
        contador += 1

# ================================================================================================
# FUNÇÕES DE DETECÇÃO DE CONTEÚDO
# ================================================================================================

def detectar_tipo_conteudo(content):
    """Detecta o tipo de conteúdo baseado nos magic numbers"""
    if not content:
        return 'unknown'
    
    if content.startswith(b'%PDF'):
        return 'pdf'
    elif content.startswith(b'\xff\xd8\xff'):
        return 'jpeg'
    elif content.startswith(b'\x89PNG'):
        return 'png'
    elif content.startswith(b'GIF89a') or content.startswith(b'GIF87a'):
        return 'gif'
    
    # Verificar se é HTML
    try:
        content_str = content.decode('utf-8', errors='ignore')[:500]
        if any(tag in content_str.lower() for tag in ['<html', '<body', '<!doctype']):
            return 'html'
    except:
        pass
    
    return 'unknown'

def detectar_prefeitura(url):
    """
    Detecta se a URL é de uma prefeitura, seguindo redirecionamentos se necessário
    
    Args:
        url (str): URL para verificar
        
    Returns:
        tuple: (bool, str) - (é_prefeitura, url_final)
    """
    url_lower = url.lower()
    
    # Verificação direta no nome da URL
    if 'gov.br' in url_lower or 'prefeitura' in url_lower:
        return True, url
    
    # Se não detectou no nome, seguir redirecionamentos para descobrir o destino real
    try:
        print(f"🔍 Seguindo redirecionamentos para verificar destino: {url}")
        headers = {
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
        }
        
        # Fazer requisição HEAD para seguir redirecionamentos sem baixar conteúdo
        response = requests.head(url, headers=headers, timeout=10, allow_redirects=True)
        url_final = response.url
        url_final_lower = url_final.lower()
        
        print(f"🔗 URL final após redirecionamentos: {url_final}")
        
        # Verificar se a URL final é de prefeitura
        eh_prefeitura = 'gov.br' in url_final_lower or 'prefeitura' in url_final_lower
        
        if eh_prefeitura:
            print(f"✅ Detectada URL de prefeitura após redirecionamento")
        
        return eh_prefeitura, url_final
        
    except Exception as e:
        print(f"⚠️ Erro ao seguir redirecionamentos: {e}")
        return False, url

# ================================================================================================
# FUNÇÕES DE CONVERSÃO DE IMAGEM PARA PDF
# ================================================================================================

def converter_imagem_para_pdf(content, tipo_imagem):
    """
    Converte conteúdo de imagem (bytes) em PDF
    
    Args:
        content (bytes): Conteúdo da imagem
        tipo_imagem (str): Tipo da imagem ('jpeg', 'png', 'gif')
        
    Returns:
        bytes: Conteúdo do PDF ou None se falhou
    """
    if not PIL_AVAILABLE:
        print("❌ Pillow não disponível para conversão")
        return None
    
    try:
        # Criar imagem a partir dos bytes
        image_stream = io.BytesIO(content)
        with Image.open(image_stream) as img:
            # Converter para RGB se necessário
            if img.mode != "RGB":
                img = img.convert("RGB")
            
            # Converter para PDF
            pdf_stream = io.BytesIO()
            img.save(pdf_stream, "PDF", resolution=200, quality=95)
            
            pdf_content = pdf_stream.getvalue()
            print(f"✅ Imagem convertida para PDF ({len(pdf_content)} bytes)")
            return pdf_content
            
    except Exception as e:
        print(f"❌ Erro ao converter imagem para PDF: {e}")
        return None

# ================================================================================================
# FUNÇÃO SELENIUM PARA CASOS COMPLEXOS
# ================================================================================================

def baixar_via_selenium(url):
    """
    Última tentativa: usar Selenium para renderizar a página e capturar PDF
    
    Args:
        url (str): URL para processar
        
    Returns:
        bytes: Conteúdo do PDF ou None se falhou
    """
    if not SELENIUM_AVAILABLE:
        print("❌ Selenium não disponível")
        return None
    
    driver = None
    try:
        print(f"🤖 Tentando Selenium para: {url}")
        
        # Configurar Chrome headless
        chrome_options = Options()
        chrome_options.add_argument('--headless')
        chrome_options.add_argument('--no-sandbox')
        chrome_options.add_argument('--disable-dev-shm-usage')
        chrome_options.add_argument('--disable-gpu')
        chrome_options.add_argument('--window-size=1920,1080')
        chrome_options.add_argument('--user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36')
        
        # Configurar para salvar PDFs
        prefs = {
            "printing.print_preview_sticky_settings.appState": '{"recentDestinations":[{"id":"Save as PDF","origin":"local","account":""}],"selectedDestinationId":"Save as PDF","version":2}',
            "savefile.default_directory": "/tmp"
        }
        chrome_options.add_experimental_option("prefs", prefs)
        chrome_options.add_argument('--kiosk-printing')
        
        driver = webdriver.Chrome(options=chrome_options)
        driver.set_page_load_timeout(30)
        
        # Navegar para a URL
        driver.get(url)
        
        # Aguardar a página carregar completamente
        WebDriverWait(driver, 15).until(
            EC.presence_of_element_located((By.TAG_NAME, "body"))
        )
        
        # Aguardar um pouco mais para conteúdo dinâmico
        time.sleep(3)
        
        # Verificar se há conteúdo útil na página
        page_source = driver.page_source.lower()
        if any(keyword in page_source for keyword in ['nota fiscal', 'nfse', 'nfe', 'documento', 'fatura']):
            print("📄 Página com conteúdo fiscal detectada")
            
            # Tentar imprimir como PDF usando JavaScript
            pdf_data = driver.execute_cdp_cmd('Page.printToPDF', {
                'format': 'A4',
                'printBackground': True,
                'marginTop': 0,
                'marginBottom': 0,
                'marginLeft': 0,
                'marginRight': 0
            })
            
            if pdf_data and 'data' in pdf_data:
                import base64
                pdf_content = base64.b64decode(pdf_data['data'])
                print(f"✅ PDF gerado via Selenium ({len(pdf_content)} bytes)")
                return pdf_content
        
        print("❌ Página não contém conteúdo fiscal relevante")
        return None
        
    except Exception as e:
        print(f"❌ Erro no Selenium: {e}")
        return None
        
    finally:
        if driver:
            try:
                driver.quit()
            except:
                pass

# ================================================================================================
# FUNÇÕES DE DOWNLOAD
# ================================================================================================

def download_direto_simples(url):
    """
    Tenta download direto via requests com headers básicos
    
    Args:
        url (str): URL para download
        
    Returns:
        tuple: (content, content_type) ou (None, None) se falhou
    """
    headers = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
        'Accept': 'application/pdf,image/*,*/*;q=0.9',
        'Accept-Language': 'pt-BR,pt;q=0.9,en;q=0.8'
    }
    
    try:
        response = requests.get(url, headers=headers, timeout=30, allow_redirects=True)
        response.raise_for_status()
        
        content_type = response.headers.get('Content-Type', '').lower()
        return response.content, content_type
        
    except Exception as e:
        print(f"❌ Erro no download direto: {e}")
        return None, None

def corrigir_url_com_amp(url):
    """
    Corrige URLs que têm &amp; ao invés de &
    
    Args:
        url (str): URL original
        
    Returns:
        str: URL corrigida
    """
    return url.replace('&amp;', '&')

def tentar_url_prefeitura_com_imprimir(url_original):
    """
    Para URLs de prefeitura, tenta adicionar parâmetro imprimir=1
    
    Args:
        url_original (str): URL original
        
    Returns:
        tuple: (content, content_type) ou (None, None) se falhou
    """
    try:
        # Corrigir URL se necessário
        url_corrigida = corrigir_url_com_amp(url_original)
        print(f"🔧 URL corrigida: {url_corrigida}")
        
        # Parsear a URL
        parsed_url = urlparse(url_corrigida)
        query_params = parse_qs(parsed_url.query)
        
        # Adicionar parâmetro imprimir=1
        query_params['imprimir'] = ['1']
        
        # Reconstruir URL
        new_query = urlencode(query_params, doseq=True)
        new_url = urlunparse((
            parsed_url.scheme,
            parsed_url.netloc,
            parsed_url.path,
            parsed_url.params,
            new_query,
            parsed_url.fragment
        ))
        
        print(f"🔄 Tentando URL de prefeitura com imprimir=1: {new_url}")
        
        # Headers específicos para prefeituras - simular navegador real
        headers = {
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
            'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,image/apng,*/*;q=0.8',
            'Accept-Language': 'pt-BR,pt;q=0.9,en;q=0.8',
            'Accept-Encoding': 'gzip, deflate, br',
            'DNT': '1',
            'Connection': 'keep-alive',
            'Upgrade-Insecure-Requests': '1',
            'Sec-Fetch-Dest': 'document',
            'Sec-Fetch-Mode': 'navigate',
            'Sec-Fetch-Site': 'cross-site',
            'Cache-Control': 'max-age=0',
            'Referer': url_corrigida
        }
        
        # Usar sessão para manter cookies
        session = requests.Session()
        
        # Primeiro acesso à URL original para obter cookies/sessão
        print("🍪 Estabelecendo sessão...")
        session.get(url_corrigida, headers=headers, timeout=30, allow_redirects=True)
        time.sleep(2)
        
        # Segundo acesso com parâmetro imprimir - tentar múltiplas estratégias
        estrategias = [
            # Estratégia 1: URL com imprimir=1
            new_url,
            # Estratégia 2: URL original com imprimir no final
            f"{url_corrigida}{'&' if '?' in url_corrigida else '?'}imprimir=1",
            # Estratégia 3: Tentar versão de impressão direta
            url_corrigida.replace('notaprint.aspx', 'notaprint.aspx') + ('&' if '?' in url_corrigida else '?') + 'print=true'
        ]
        
        for i, test_url in enumerate(estrategias, 1):
            print(f"🎯 Estratégia {i}: {test_url}")
            try:
                response = session.get(test_url, headers=headers, timeout=30, allow_redirects=True)
                response.raise_for_status()
                
                content_type = response.headers.get('Content-Type', '').lower()
                print(f"📄 Content-Type recebido: {content_type}")
                
                # Verificar se realmente recebeu algo útil
                if response.content and len(response.content) > 1000:
                    tipo_conteudo = detectar_tipo_conteudo(response.content)
                    print(f"🔍 Tipo detectado: {tipo_conteudo}")
                    
                    if tipo_conteudo in ['pdf', 'jpeg', 'png', 'gif']:
                        return response.content, content_type
                    elif tipo_conteudo == 'html':
                        # Se é HTML mas tem indicações de que pode ser uma página de impressão
                        content_str = response.content.decode('utf-8', errors='ignore').lower()
                        if any(keyword in content_str for keyword in ['print', 'imprimir', 'nota fiscal', 'nfse']):
                            print("📄 HTML pode conter conteúdo útil, continuando...")
                        else:
                            print("❌ HTML sem conteúdo útil")
                            continue
                
                time.sleep(1)
                
            except Exception as e:
                print(f"❌ Estratégia {i} falhou: {e}")
                continue
        
        return None, None
        
    except Exception as e:
        print(f"❌ Erro geral ao tentar URL de prefeitura: {e}")
        return None, None

# ================================================================================================
# FUNÇÕES DE EXTRAÇÃO DE VENCIMENTO
# ================================================================================================

def extrair_vencimento_do_email(email_body):
    """
    Extrai informações de vencimento do corpo do email
    
    Args:
        email_body (str): Corpo do email
        
    Returns:
        dict: Informações de vencimento ou None
    """
    if not email_body:
        return None
    
    # Padrões para vencimento
    patterns = [
        r'(?i)(?:vencimento|venc\.?|data\s+de\s+vencimento)[\s\:]+(\d{1,2}[\/\-\.]\d{1,2}[\/\-\.]\d{2,4})',
        r'(?i)(?:vence\s+em|vencível\s+em)[\s\:]+(\d{1,2}[\/\-\.]\d{1,2}[\/\-\.]\d{2,4})',
        r'(?i)(?:pagar\s+até|válido\s+até)[\s\:]+(\d{1,2}[\/\-\.]\d{1,2}[\/\-\.]\d{2,4})'
    ]
    
    for pattern in patterns:
        matches = re.findall(pattern, email_body)
        if matches:
            data_str = matches[0].strip()
            try:
                # Tentar parsear diferentes formatos
                for formato in ['%d/%m/%Y', '%d-%m-%Y', '%d.%m.%Y', '%d/%m/%y']:
                    try:
                        data_obj = datetime.strptime(data_str, formato).date()
                        return {
                            'data_original': data_str,
                            'data_parseada': data_obj.isoformat()
                        }
                    except ValueError:
                        continue
            except:
                continue
    
    return None

# ================================================================================================
# FUNÇÃO PRINCIPAL DE PROCESSAMENTO DE LINKS
# ================================================================================================

def eh_url_processavel(url):
    """
    Verifica se a URL é de um tipo que pode conter documentos fiscais
    Agora também segue redirecionamentos para verificar o destino real
    
    Args:
        url (str): URL para verificar
        
    Returns:
        tuple: (bool, str) - (é_processável, url_final_ou_original)
    """
    url_lower = url.lower()
    
    # URLs que sabemos que não contêm documentos fiscais diretos
    urls_nao_processaveis = [
        'vtex.com',
        '/admin/',
        'dashboard',
        'login',
        'portal',
        'mailto:',
        'tel:',
        'javascript:'
    ]
    
    # Se contém indicadores de não processável
    if any(indicador in url_lower for indicador in urls_nao_processaveis):
        return False, url
    
    # URLs que sabemos que podem conter documentos
    urls_processaveis = [
        'gov.br',
        'prefeitura',
        'nfe',
        'nfse',
        'nota',
        'pdf',
        'download',
        'print',
        'documento'
    ]
    
    # Se já detectou na URL original
    if any(indicador in url_lower for indicador in urls_processaveis):
        return True, url
    
    # Se não detectou, seguir redirecionamentos para verificar destino
    try:
        print(f"🔍 Verificando destino real da URL: {url}")
        headers = {
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
        }
        
        response = requests.head(url, headers=headers, timeout=10, allow_redirects=True)
        url_final = response.url
        url_final_lower = url_final.lower()
        
        print(f"🔗 URL final: {url_final}")
        
        # Verificar se a URL final contém indicadores processáveis
        eh_processavel = any(indicador in url_final_lower for indicador in urls_processaveis)
        
        if eh_processavel:
            print(f"✅ URL processável detectada após redirecionamento")
            return True, url_final
        else:
            print(f"❌ URL não processável mesmo após redirecionamento")
            return False, url_final
            
    except Exception as e:
        print(f"⚠️ Erro ao verificar URL: {e}")
        return False, url

def processar_link_individual(url, pasta_destino, task_data, vencimento_info):
    """
    Processa um link individual tentando baixar o arquivo
    
    Args:
        url (str): URL para processar
        pasta_destino (Path): Pasta onde salvar arquivos
        task_data (dict): Dados da task
        vencimento_info (dict): Informações de vencimento
        
    Returns:
        dict: Informações do arquivo baixado ou None se falhou
    """
    print(f"🔍 Processando link: {url}")
    
    # Verificar se a URL é processável (agora retorna tupla)
    eh_processavel, url_final = eh_url_processavel(url)
    if not eh_processavel:
        print(f"⏭️ URL não parece conter documento fiscal, pulando: {url}")
        return None
    
    # Usar a URL final se foi redirecionada
    url_para_processar = url_final if url_final != url else url
    
    # Corrigir URL se necessário (remover &amp;)
    url_corrigida = corrigir_url_com_amp(url_para_processar)
    if url_corrigida != url_para_processar:
        print(f"🔧 URL corrigida de &amp; para &: {url_corrigida}")
    
    # Verificar se é prefeitura logo no início
    eh_prefeitura, url_prefeitura = detectar_prefeitura(url_corrigida)
    if eh_prefeitura:
        print(f"🏛️ URL de prefeitura detectada")
    
    # Primeira tentativa: download direto
    content, content_type = download_direto_simples(url_corrigida)
    
    if content:
        tipo_conteudo = detectar_tipo_conteudo(content)
        print(f"📄 Conteúdo detectado: {tipo_conteudo} (Content-Type: {content_type})")
        
        # Se já é PDF, salvar diretamente
        if tipo_conteudo == 'pdf':
            nome_arquivo = gerar_nome_arquivo_unico(pasta_destino, "documento_pdf", "pdf")
            caminho_arquivo = pasta_destino / nome_arquivo
            
            with open(caminho_arquivo, 'wb') as f:
                f.write(content)
            
            print(f"✅ PDF salvo: {nome_arquivo}")
            return {
                "arquivo": nome_arquivo,
                "tipo": "pdf",
                "task_type": "arquivo_pdf",
                "path": str(caminho_arquivo),
                "tamanho": len(content)
            }
        
        # Se é imagem, converter para PDF
        elif tipo_conteudo in ['jpeg', 'png', 'gif']:
            pdf_content = converter_imagem_para_pdf(content, tipo_conteudo)
            if pdf_content:
                nome_arquivo = gerar_nome_arquivo_unico(pasta_destino, f"documento_{tipo_conteudo}_para_pdf", "pdf")
                caminho_arquivo = pasta_destino / nome_arquivo
                
                with open(caminho_arquivo, 'wb') as f:
                    f.write(pdf_content)
                
                print(f"✅ Imagem convertida e salva como PDF: {nome_arquivo}")
                return {
                    "arquivo": nome_arquivo,
                    "tipo": "pdf",
                    "task_type": "arquivo_pdf",
                    "path": str(caminho_arquivo),
                    "tamanho": len(pdf_content)
                }
    
    # Se é prefeitura e não funcionou o download direto, tentar com imprimir=1
    if eh_prefeitura:
        print("🏛️ Tentando download de prefeitura com imprimir=1...")
        # Usar a URL final da prefeitura se foi redirecionada
        url_para_prefeitura = url_prefeitura if url_prefeitura != url_corrigida else url_corrigida
        content, content_type = tentar_url_prefeitura_com_imprimir(url_para_prefeitura)
        
        if content:
            tipo_conteudo = detectar_tipo_conteudo(content)
            print(f"📄 Conteúdo da prefeitura detectado: {tipo_conteudo}")
            
            # Se é PDF
            if tipo_conteudo == 'pdf':
                nome_arquivo = gerar_nome_arquivo_unico(pasta_destino, "documento_prefeitura", "pdf")
                caminho_arquivo = pasta_destino / nome_arquivo
                
                with open(caminho_arquivo, 'wb') as f:
                    f.write(content)
                
                print(f"✅ PDF de prefeitura salvo: {nome_arquivo}")
                return {
                    "arquivo": nome_arquivo,
                    "tipo": "pdf",
                    "task_type": "arquivo_pdf",
                    "path": str(caminho_arquivo),
                    "tamanho": len(content)
                }
            
            # Se é imagem, converter para PDF
            elif tipo_conteudo in ['jpeg', 'png', 'gif']:
                pdf_content = converter_imagem_para_pdf(content, tipo_conteudo)
                if pdf_content:
                    nome_arquivo = gerar_nome_arquivo_unico(pasta_destino, f"prefeitura_{tipo_conteudo}_para_pdf", "pdf")
                    caminho_arquivo = pasta_destino / nome_arquivo
                    
                    with open(caminho_arquivo, 'wb') as f:
                        f.write(pdf_content)
                    
                    print(f"✅ Imagem de prefeitura convertida para PDF: {nome_arquivo}")
                    return {
                        "arquivo": nome_arquivo,
                        "tipo": "pdf",
                        "task_type": "arquivo_pdf",
                        "path": str(caminho_arquivo),
                        "tamanho": len(pdf_content)
                    }
    
    # Última tentativa: Selenium para casos complexos (prefeituras que precisam de JavaScript)
    if eh_prefeitura:
        print("🤖 Tentativa final com Selenium...")
        # Usar a URL final da prefeitura
        url_para_selenium = url_prefeitura if url_prefeitura != url_corrigida else url_corrigida
        pdf_content = baixar_via_selenium(url_para_selenium)
        if pdf_content:
            nome_arquivo = gerar_nome_arquivo_unico(pasta_destino, "documento_selenium", "pdf")
            caminho_arquivo = pasta_destino / nome_arquivo
            
            with open(caminho_arquivo, 'wb') as f:
                f.write(pdf_content)
            
            print(f"✅ PDF via Selenium salvo: {nome_arquivo}")
            return {
                "arquivo": nome_arquivo,
                "tipo": "pdf",
                "task_type": "arquivo_pdf",
                "path": str(caminho_arquivo),
                "tamanho": len(pdf_content)
            }
    
    print(f"❌ Não foi possível processar o link: {url}")
    return None

# ================================================================================================
# EXECUÇÃO PRINCIPAL DO TASKLET
# ================================================================================================

print("🚀 Tasklet Baixar via link direto iniciado...")

try:
    # Obter task
    task = get_trigger_task()
    task_data = task.payload
    
    # Extrair dados
    links = task_data.get("links", [])
    email_body = task_data.get("email_body", "")
    
    if not links:
        print("❌ Nenhum link recebido")
        send_task("erro", {
            **task_data,
            "msg_erro": "Nenhum link recebido para processamento"
        })
        task.complete()
        exit()
    
    print(f"📋 Total de links recebidos: {len(links)}")
    
    # Criar estrutura de pastas
    pasta_destino = criar_estrutura_pastas_link_direto()
    if not pasta_destino:
        print("❌ Erro ao criar estrutura de pastas")
        send_task("erro", {
            **task_data,
            "msg_erro": "Erro ao criar estrutura de pastas"
        })
        task.complete()
        exit()
    
    # Extrair informações de vencimento do email
    vencimento_info = extrair_vencimento_do_email(email_body)
    if vencimento_info:
        print(f"📅 Vencimento encontrado: {vencimento_info['data_original']}")
    
    # Processar cada link
    todos_arquivos_baixados = []
    total_arquivos_processaveis = task_data.get("total_arquivos_processaveis", 0)
    
    for i, url in enumerate(links, 1):
        print(f"\n📎 Processando link {i}/{len(links)}: {url}")
        
        resultado = processar_link_individual(url, pasta_destino, task_data, vencimento_info)
        if resultado:
            todos_arquivos_baixados.append(resultado)
            print(f"✅ Arquivo processado com sucesso")
        else:
            print(f"❌ Falha ao processar link")
    
    # Verificar resultados e enviar tasks
    print(f"\n=== RESUMO DO PROCESSAMENTO ===")
    print(f"✅ Total de arquivos baixados: {len(todos_arquivos_baixados)}")
    
    if todos_arquivos_baixados:
        # Atualizar total de arquivos processados
        total_processados = total_arquivos_processaveis + len(todos_arquivos_baixados)
        
        # Enviar uma task para cada arquivo baixado
        for arquivo_data in todos_arquivos_baixados:
            task_type = arquivo_data["task_type"]
            filename = arquivo_data["arquivo"]
            arquivo_path = arquivo_data["path"]
            
            # Preparar payload seguindo padrão do Brudam
            payload = {
                **task_data,  # Todos os campos originais da task
                "vencimento_info": vencimento_info,
                "filename": filename,
                "total_arquivos_processados": total_processados,
                "source": "link_direto"
            }
            
            # Adicionar campos específicos baseado no tipo
            if task_type == "xml":
                payload["xml_path"] = arquivo_path
                send_task("xml", payload)
            elif task_type == "arquivo_pdf":
                payload["path"] = arquivo_path
                send_task("arquivo_pdf", payload)
            
            print(f"✅ Task '{task_type}' enviada para: {filename}")
            time.sleep(120)
        
        print("🎉 Todas as tasks enviadas com sucesso!")
        
    else:
        print("❌ Nenhum arquivo foi baixado")
        
        # Enviar task de erro
        error_payload = {
            **task_data,
            "msg_erro": "Nenhum arquivo foi baixado dos links fornecidos"
        }
        send_task("erro", error_payload)
        print("📤 Task de erro enviada")
    
    task.complete()
    print("🏁 Tasklet Baixar via link direto concluído!")

except Exception as e:
    print(f"❌ Erro crítico no tasklet: {e}")
    print(f"Traceback: {traceback.format_exc()}")
    
    # Tentar enviar task de erro se possível
    try:
        task_data = task.payload if 'task' in locals() else {}
        
        send_task("erro", {
            **task_data,
            "msg_erro": f"Erro crítico no processamento: {str(e)}"
        })
        
        if 'task' in locals():
            task.complete()
    except:
        pass
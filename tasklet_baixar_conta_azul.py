from abstra.tasks import get_trigger_task, send_task
from abstra.files import get_persistent_dir
import requests
import re
import time
import os
import unicodedata
from datetime import datetime

# Selenium imports (instalados via pip)
try:
    from selenium import webdriver
    from selenium.webdriver.common.by import By
    from selenium.webdriver.support.ui import WebDriverWait
    from selenium.webdriver.support import expected_conditions as EC
    from selenium.webdriver.chrome.options import Options
    SELENIUM_DISPONIVEL = True
except ImportError:
    print("⚠️ Selenium não instalado - cobrança via automação não disponível")
    print("💡 Para habilitar: pip install selenium")
    SELENIUM_DISPONIVEL = False

# ========================= CONFIGURAÇÕES =========================
CONFIG = {
    'urls_genericas': [
        "http://www.contaazul.com",
        "https://www.contaazul.com", 
        "http://contaazul.com",
        "https://contaazul.com"
    ],
    'timeout': 30,
    'timeout_download': 60,
    'max_tentativas': 3,
    'max_redirects': 10,
    'backoff_multiplier': 2
}



INVOICE_PATTERN = re.compile(r"/invoice/v2/([a-f0-9\-]+)")
SERVICE_INVOICE_PATTERN = re.compile(r"/service-invoice/([a-f0-9\-]+)/pdf")

# ========================= FUNÇÕES AUXILIARES =========================

def normalize_to_ascii(text: str) -> str:
    text = text.replace('\ufffd', 'A')
    # Normalize to NFKD form and remove combining marks
    nfkd = unicodedata.normalize('NFKD', text)
    return ''.join([c for c in nfkd if not unicodedata.combining(c)])
    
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

def gerar_cobranca_via_selenium(invoice_url, invoice_id, pasta_destino):
    """
    Usa Selenium para automatizar o clique no botão de cobrança e baixar o arquivo
    """
    if not SELENIUM_DISPONIVEL:
        print("❌ Selenium não disponível")
        return None
    
    print(f"🤖 Iniciando automação Selenium para cobrança...")
    
    # Configurar Chrome em modo headless
    chrome_options = Options()
    chrome_options.add_argument("--headless")
    chrome_options.add_argument("--no-sandbox")
    chrome_options.add_argument("--disable-dev-shm-usage")
    chrome_options.add_argument("--disable-gpu")
    chrome_options.add_argument("--window-size=1920,1080")
    
    # Configurar pasta de download
    prefs = {
        "download.default_directory": pasta_destino,
        "download.prompt_for_download": False,
        "download.directory_upgrade": True,
        "safebrowsing.enabled": True
    }
    chrome_options.add_experimental_option("prefs", prefs)
    
    driver = None
    try:
        print("🌐 Abrindo navegador...")
        driver = webdriver.Chrome(options=chrome_options)
        driver.implicitly_wait(10)
        
        print(f"📄 Acessando página: {invoice_url}")
        driver.get(invoice_url)
        
        # Aguardar a página carregar
        WebDriverWait(driver, 20).until(
            EC.presence_of_element_located((By.TAG_NAME, "body"))
        )
        
        print("🔍 Procurando botão de cobrança...")
        
        # Estratégia inteligente: primeiro buscar texto específico, depois genérico
        seletores_botao_cobranca = [
            # 1. Texto específico primeiro
            "//*[contains(text(), 'Download da cobrança')]",
            "//*[contains(text(), 'Download da Cobrança')]",
            
            # 2. Qualquer elemento que contenha "cobrança" no texto
            "//*[contains(translate(text(), 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz'), 'cobrança')]",
            "//*[contains(translate(text(), 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz'), 'cobranca')]",
            
            # 3. Botões e links específicos com "cobrança"
            "//button[contains(translate(text(), 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz'), 'cobrança')]",
            "//a[contains(translate(text(), 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz'), 'cobrança')]",
            
            # 4. Atributos que podem conter referência à cobrança
            "//*[contains(@class, 'cobranca') or contains(@id, 'cobranca') or contains(@data-action, 'cobranca')]",
            "//*[contains(@class, 'billet') or contains(@id, 'billet') or contains(@data-action, 'billet')]"
        ]
        
        botao_encontrado = False
        download_url = None
        
        for i, seletor in enumerate(seletores_botao_cobranca, 1):
            try:
                print(f"🔍 Testando seletor {i}/{len(seletores_botao_cobranca)}: {seletor}")
                botao = WebDriverWait(driver, 5).until(
                    EC.element_to_be_clickable((By.XPATH, seletor))
                )
                print(f"✅ Botão encontrado!")
                
                # Se é um link (<a>), capturar o href antes de clicar
                if botao.tag_name == 'a':
                    href = botao.get_attribute('href')
                    if href and 'http' in href:
                        print(f"🔗 Link direto capturado: {href}")
                        download_url = href
                        botao_encontrado = True
                        break
                
                # Se não é link ou não tem href, clicar e tentar capturar redirecionamento
                print(f"🖱️ Clicando no botão...")
                url_atual = driver.current_url
                driver.execute_script("arguments[0].click();", botao)
                
                # Aguardar possível redirecionamento
                print("⏳ Aguardando redirecionamento...")
                time.sleep(3)
                
                # Verificar se houve mudança de URL
                nova_url = driver.current_url
                if nova_url != url_atual:
                    print(f"🔗 Redirecionamento detectado: {nova_url}")
                    download_url = nova_url
                    botao_encontrado = True
                    break
                
                # Verificar se abriu nova aba
                if len(driver.window_handles) > 1:
                    print("🪟 Nova aba detectada, alternando...")
                    driver.switch_to.window(driver.window_handles[-1])
                    download_url = driver.current_url
                    print(f"🔗 URL na nova aba: {download_url}")
                    botao_encontrado = True
                    break
                
                botao_encontrado = True
                break
                
            except Exception as e:
                print(f"❌ Seletor {i} falhou: {e}")
                continue
        
        if not botao_encontrado:
            print("❌ Nenhum botão de cobrança encontrado")
            return None
        
        # Se capturou uma URL de download, usar ela para baixar o arquivo
        if download_url and 'http' in download_url:
            print(f"📥 Fazendo download via URL capturada: {download_url}")
            
            # Usar requests para baixar o arquivo
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            filename_raw = f"contaazul_cobranca_{invoice_id}_{timestamp}.pdf"
            filename = normalize_to_ascii(filename_raw)
            file_path = os.path.join(pasta_destino, filename)
            
            # Baixar o arquivo
            if baixar_arquivo_com_retry(download_url, file_path, "COBRANÇA"):
                return {
                    "tipo": "cobranca", 
                    "filename": filename,
                    "path": file_path,
                    "url": download_url
                }
        
        print("❌ Não foi possível capturar URL de download da cobrança")
        return None
        
    except Exception as e:
        print(f"❌ Erro no Selenium: {e}")
        return None
    
    finally:
        if driver:
            print("🔚 Fechando navegador...")
            driver.quit()





def validar_url_generica(url):
    """Verifica se é uma URL genérica do Conta Azul que deve ser ignorada"""
    clean_url = url.rstrip('/')
    urls_genericas_clean = [u.rstrip('/') for u in CONFIG['urls_genericas']]
    return clean_url in CONFIG['urls_genericas'] or clean_url in urls_genericas_clean

def obter_url_final(url_inicial):
    """Segue redirecionamentos para obter a URL final"""
    try:
        resp = requests.head(url_inicial, allow_redirects=True, timeout=CONFIG['timeout'])
        return resp.url
    except Exception as e:
        return url_inicial



def baixar_arquivo_com_retry(url, caminho_destino, tipo="PDF"):
    """Faz download de arquivo com retry em caso de falha"""
    for tentativa in range(1, CONFIG['max_tentativas'] + 1):
        try:
            resp = requests.get(url, timeout=CONFIG['timeout_download'])
            resp.raise_for_status()
            
            with open(caminho_destino, "wb") as f:
                f.write(resp.content)
            
            print(f"✅ {tipo} baixado: {os.path.basename(caminho_destino)}")
            return True
            
        except Exception as e:
            if tentativa == CONFIG['max_tentativas']:
                print(f"❌ Falha ao baixar {tipo}: {e}")
        
        if tentativa < CONFIG['max_tentativas']:
            tempo_espera = tentativa * CONFIG['backoff_multiplier']
            time.sleep(tempo_espera)
    
    return False

def gerar_urls_base(invoice_id):
    """Gera URLs base para diferentes tipos de arquivos"""
    return {
        "fatura": f"https://app.contaazul.com/rest/download/negotiation/{invoice_id}",
        "danfe": f"https://app.contaazul.com/pub/rest/billing-data/invoice/{invoice_id}/pdf",
        "xml": f"https://app.contaazul.com/pub/rest/billing-data/invoice/{invoice_id}/xml",
        "nfse": f"https://app.contaazul.com/pub/rest/billing-data/service-invoice/{invoice_id}/pdf"
    }

def baixar_multiplos_arquivos(base_urls, invoice_id, pasta_destino):
    """Baixa múltiplos arquivos de uma fatura"""
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    arquivos_baixados = []
    
    for tipo, download_url in base_urls.items():
        try:
            # Definir extensão baseada no tipo
            extensao = "xml" if tipo == "xml" else "pdf"
            filename_raw = f"contaazul_{tipo}_{invoice_id}_{timestamp}.{extensao}"
            filename = normalize_to_ascii(filename_raw)
            file_path = os.path.join(pasta_destino, filename)
            
            # Tentar download
            download_sucesso = baixar_arquivo_com_retry(download_url, file_path, tipo.upper())
            
            if download_sucesso:
                arquivos_baixados.append({
                    "tipo": tipo,
                    "filename": filename,
                    "path": str(file_path),
                    "url": download_url
                })
                
        except Exception as e:
            print(f"❌ Erro ao baixar {tipo}: {e}")
    
    return arquivos_baixados

def processar_fatura_nova_estrutura(invoice_id, final_url, pasta_destino):
    """Processa fatura com nova estrutura (múltiplos downloads)"""
    try:
        # Fazer scraping da página para obter os links
        response = requests.get(final_url, timeout=CONFIG['timeout'])
        response.raise_for_status()
        
        # Gerar URLs base
        base_urls = gerar_urls_base(invoice_id)
        
        # Baixar arquivos padrão (fatura, danfe, xml, nfse)
        arquivos_baixados = baixar_multiplos_arquivos(base_urls, invoice_id, pasta_destino)
        
        # Tentar gerar cobrança via Selenium
        print("🤖 Tentando gerar cobrança via automação Selenium...")
        if SELENIUM_DISPONIVEL:
            cobranca_info = gerar_cobranca_via_selenium(final_url, invoice_id, pasta_destino)
            if cobranca_info:
                arquivos_baixados.append(cobranca_info)
        else:
            print("⚠️ Selenium não disponível - cobrança não será baixada")
        
        print(f"📋 URLs para download: {list(base_urls.keys())}")
        
        if not arquivos_baixados:
            return None, "Nenhum arquivo foi baixado com sucesso"
        
        return {
            "arquivos": arquivos_baixados,
            "source": "contaazul",
            "invoice_id": invoice_id,
            "total_arquivos": len(arquivos_baixados)
        }, None
        
    except Exception as e:
        return None, f"Erro ao processar página: {e}"

def processar_fatura_antiga_estrutura(bill_id, final_url, pasta_destino):
    """Processa fatura com estrutura antiga (link direto para PDF)"""
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    filename_raw = f"contaazul_{bill_id}_{timestamp}.pdf"
    filename = normalize_to_ascii(filename_raw)
    pdf_path = os.path.join(pasta_destino, filename)
    
    # Fazer download do PDF
    download_sucesso = baixar_arquivo_com_retry(final_url, pdf_path)
    
    if not download_sucesso:
        return None, "Falha ao baixar PDF após múltiplas tentativas"
    
    return {
        "path": str(pdf_path),
        "filename": filename,
        "source": "contaazul",
        "bill_id": bill_id,
        "tipo": "pdf"
    }, None

# ========================= CÓDIGO PRINCIPAL =========================

# Função para criar estrutura de pastas organizada
def criar_estrutura_pastas(data_recebimento, identificador_processo):
    try:
        persistent_dir = get_persistent_dir()
        pasta_destino = os.path.join(persistent_dir, data_recebimento, str(identificador_processo))
        os.makedirs(pasta_destino, exist_ok=True)
        return pasta_destino
    except Exception as e:
        print(f"❌ Erro ao criar estrutura de pastas: {e}")
        return None



print("🚀 Tasklet Baixar Conta Azul iniciado...")

try:
    task = get_trigger_task()
    print(f"📥 Task recebida: {task.type}")

    task_data = task.payload
    links = task_data.get("links", [])
    email_subject = task_data.get("email_subject", "")
    email_from = task_data.get("email_from", "")
    email_body = task_data.get("email_body", "")
    identificador_processo = task_data.get("identificador_processo", "")
    data_recebimento = task_data.get("data_recebimento", "")
    tem_anexos = task_data.get("tem_anexos", False)
    total_arquivos_processaveis = task_data.get("total_arquivos_processaveis", 0)

    # Extrair informações de vencimento do email
    vencimento_info = extrair_vencimento_do_email(email_body)
    if vencimento_info:
        print(f"📅 Vencimento encontrado: {vencimento_info['data_original']}")

    if not links:
        print("❌ Nenhum link encontrado na task")
        task.complete()
        exit()

    print(f"🔗 Processando {len(links)} links...")

    pasta_destino = criar_estrutura_pastas(data_recebimento, identificador_processo)
    if not pasta_destino:
        print("❌ Erro ao criar estrutura de pastas")
        task.complete()
        exit()

    todos_arquivos_baixados = []

    for i, url in enumerate(links):
        print(f"🔗 Processando link {i+1}/{len(links)}: {url}")
        final_url = obter_url_final(url)
        clean_url = final_url.split("?")[0]
        print(f"🔗 URL final: {clean_url}")

        if validar_url_generica(clean_url):
            print("⏭️ URL genérica ignorada")
            continue

        invoice_match = INVOICE_PATTERN.search(clean_url)
        service_invoice_match = SERVICE_INVOICE_PATTERN.search(clean_url)

        resultado = None
        erro = None

        if invoice_match:
            invoice_id = invoice_match.group(1)
            print(f"🆔 ID da fatura extraído: {invoice_id}")
            resultado, erro = processar_fatura_nova_estrutura(invoice_id, final_url, pasta_destino)
        elif service_invoice_match:
            bill_id = service_invoice_match.group(1)
            print(f"🆔 ID extraído (formato antigo): {bill_id}")
            resultado, erro = processar_fatura_antiga_estrutura(bill_id, final_url, pasta_destino)
        else:
            print("❌ URL não reconhecida como Conta Azul válida")
            continue

        if resultado:
            print(f"✅ Processamento bem-sucedido")
            # Se é nova estrutura (múltiplos arquivos)
            if "arquivos" in resultado:
                todos_arquivos_baixados.extend(resultado["arquivos"])
            # Se é estrutura antiga (arquivo único)
            else:
                todos_arquivos_baixados.append(resultado)
        else:
            print(f"❌ Falha no processamento: {erro}")

    # Verificar duplicatas
    arquivos_unicos = []
    arquivos_vistos = set()
    
    for arquivo in todos_arquivos_baixados:
        chave = arquivo["filename"]
        if chave not in arquivos_vistos:
            arquivos_vistos.add(chave)
            arquivos_unicos.append(arquivo)

    print(f"📊 Total de arquivos baixados: {len(arquivos_unicos)}")

    # Se nenhum arquivo foi baixado, enviar erro
    if not arquivos_unicos:
        print("❌ Nenhum arquivo encontrado")
        payload_erro = {
            "email_body": email_body,
            "email_from": email_from,
            "email_subject": email_subject,
            "identificador_processo": identificador_processo,
            "data_recebimento": data_recebimento,
            "tem_anexos": tem_anexos,
            "total_arquivos_processaveis": total_arquivos_processaveis,
            "links": links,
            "vencimento_info": vencimento_info,
            "msg_erro": "Nenhum arquivo encontrado"
        }
        send_task("erro", payload_erro)
        task.complete()
        exit()

    # Calcular total de arquivos processados (só conta únicos, não duplicatas)
    total_arquivos_processados = total_arquivos_processaveis + len(arquivos_unicos)

    # Enviar tasks para cada arquivo
    for arquivo in arquivos_unicos:
        # Criar payload base com dados originais
        payload_base = {
            "email_body": email_body,
            "email_from": email_from,
            "email_subject": email_subject,
            "identificador_processo": identificador_processo,
            "data_recebimento": data_recebimento,
            "tem_anexos": tem_anexos,
            "total_arquivos_processaveis": total_arquivos_processaveis,
            "links": links,
            "vencimento_info": vencimento_info,
            "total_arquivos_processados": total_arquivos_processados,
            "filename": arquivo["filename"],
            "source": "contaazul"
        }

        # Determinar tipo de task e adicionar path correspondente
        if arquivo.get("tipo") == "xml" or arquivo["filename"].endswith(".xml"):
            payload_base["xml_path"] = arquivo["path"]
            tipo_task = "xml"
        else:
            payload_base["path"] = arquivo["path"]
            tipo_task = "arquivo_pdf"

        print(f"📤 Enviando task '{tipo_task}': {arquivo['filename']}")
        send_task(tipo_task, payload_base)
        time.sleep(120)

    task.complete()
    print(f"🏁 Tasklet concluído! {len(arquivos_unicos)} arquivos processados.")

except Exception as e:
    print(f"❌ Erro na execução do tasklet: {str(e)}")
    import traceback
    print(f"📋 Traceback completo: {traceback.format_exc()}")
    try:
        task = get_trigger_task()
        task.complete()
    except:
        print("⚠️ Erro ao completar task")
    print("🚫 Tasklet encerrado devido ao erro.")

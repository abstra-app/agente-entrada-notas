from abstra.tasks import get_trigger_task, send_task
from abstra.files import get_persistent_dir
import requests
import re
import os
from pathlib import Path
from datetime import datetime
import zipfile
import io
import time
import unicodedata

# Tentar importar BeautifulSoup para parsing HTML
try:
    from bs4 import BeautifulSoup
    BS4_AVAILABLE = True
    print("✓ BeautifulSoup disponível para parsing HTML")
except ImportError:
    BS4_AVAILABLE = False
    print("⚠️ BeautifulSoup não disponível - usando regex para parsing HTML")

def normalize_to_ascii(text: str) -> str:
    text = text.replace('\ufffd', 'A')
    # Normalize to NFKD form and remove combining marks
    nfkd = unicodedata.normalize('NFKD', text)
    return ''.join([c for c in nfkd if not unicodedata.combining(c)])

def criar_estrutura_pastas(data_recebimento, thread_id_str):
    """Cria estrutura de pastas organizada no diretório persistente"""
    try:
        persistent_dir = get_persistent_dir()
        # Usar data_recebimento da task ao invés de datetime.now()
        if data_recebimento:
            # Assumindo que data_recebimento vem no formato YYYY-MM-DD ou datetime
            if isinstance(data_recebimento, str):
                date_str = data_recebimento[:10]  # Pegar apenas YYYY-MM-DD
            else:
                date_str = data_recebimento.strftime("%Y-%m-%d")
        else:
            # Fallback para data atual se não recebida
            date_str = datetime.now().strftime("%Y-%m-%d")
        
        # Usar os.path.join para criar o caminho: persistent_dir/date_str/thread_id_str
        pasta_destino = os.path.join(str(persistent_dir), date_str, thread_id_str)
        Path(pasta_destino).mkdir(parents=True, exist_ok=True)
        
        print(f"📁 Estrutura de pastas criada: {pasta_destino}")
        return Path(pasta_destino)
    except Exception as e:
        print(f"❌ Erro ao criar estrutura de pastas: {e}")
        return None

def analisar_conteudo_zip(conteudo_bytes):
    """
    Analisa o conteúdo de um arquivo ZIP e determina o tipo predominante dos arquivos internos.
    Faz extração recursiva para ZIPs aninhados.
    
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
                
                print(f"🔍 Arquivo no ZIP: {arquivo_zip}")
                
                # Ler conteúdo do arquivo
                conteudo_arquivo = zip_file.read(arquivo_zip)
                
                # Determinar tipo baseado na extensão e conteúdo
                extensao = Path(arquivo_zip).suffix.lower()
                tipo_arquivo = detectar_tipo_arquivo(conteudo_arquivo, extensao)
                
                print(f"   - Tipo detectado: {tipo_arquivo}")
                
                if tipo_arquivo == 'zip':
                    # É um ZIP aninhado, analisar recursivamente
                    print(f"   🔄 ZIP aninhado detectado! Analisando conteúdo...")
                    sub_analise = analisar_conteudo_zip(conteudo_arquivo)
                    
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
            elif contadores['xml'] > contadores['pdf'] and contadores['xml'] > contadores['outros']:
                tipo_predominante = 'xml'
            elif contadores['pdf'] > contadores['xml'] and contadores['pdf'] > contadores['outros']:
                tipo_predominante = 'pdf'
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
            
            print(f"📊 Análise do ZIP completa:")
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

def detectar_tipo_arquivo(conteudo_bytes, extensao=""):
    """Detecta o tipo de arquivo baseado no magic number/signature"""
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

def salvar_arquivos_finais(arquivos_finais, pasta_destino, bill_id):
    """
    Salva os arquivos finais extraídos da análise recursiva do ZIP.
    
    Args:
        arquivos_finais: lista de arquivos finais da análise
        pasta_destino: diretório onde salvar os arquivos
        bill_id: ID do documento para nomear os arquivos
        
    Returns:
        lista de informações dos arquivos salvos
    """
    arquivos_salvos = []
    
    try:
        for i, arquivo_info in enumerate(arquivos_finais):
            nome_original = arquivo_info['nome']
            tipo_arquivo = arquivo_info['tipo']
            conteudo = arquivo_info['conteudo']
            
            print(f"💾 Salvando arquivo final: {nome_original} (tipo: {tipo_arquivo})")
            
            # Gerar nome único para o arquivo
            extensao = Path(nome_original).suffix or f".{tipo_arquivo}"
            nome_salvo = f"brudam_{tipo_arquivo}_{bill_id}_{i+1}{extensao}"
            
            # Normalizar nome do arquivo para ASCII
            nome_salvo = normalize_to_ascii(nome_salvo)
            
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
        
        print(f"🎉 {len(arquivos_salvos)} arquivos finais salvos com sucesso!")
        return arquivos_salvos
        
    except Exception as e:
        print(f"❌ Erro ao salvar arquivos finais: {e}")
        return []

def gerar_nome_unico(pasta_destino, nome_arquivo):
    """Gera um nome único para o arquivo, evitando duplicatas"""
    caminho_base = pasta_destino / nome_arquivo
    if not caminho_base.exists():
        return nome_arquivo
    
    # Extrair nome e extensão
    nome_sem_ext = caminho_base.stem
    extensao = caminho_base.suffix
    
    # Adicionar sufixo numérico
    contador = 1
    while True:
        novo_nome = f"{nome_sem_ext}_{contador}{extensao}"
        novo_caminho = pasta_destino / novo_nome
        if not novo_caminho.exists():
            return novo_nome
        contador += 1

def processar_arquivo_brudam(link_download, nome_arquivo, tipo_arquivo, task_data, url_original, pasta_destino, vencimento_info, total_processados):
    """Processa e baixa um arquivo individual do Brudam."""
    try:
        print(f"📥 Baixando {tipo_arquivo}: {nome_arquivo}")
        
        # Download do arquivo
        response = requests.get(link_download)
        if response.status_code == 200:
            
            # Verificar o Content-Type do arquivo baixado
            content_type = response.headers.get('Content-Type', '')
                
            # Se for ZIP, ajustar a extensão e tipo do arquivo
            if "zip" in content_type.lower():
                print(f"🔄 Arquivo ZIP detectado, extraindo conteúdo...")
                
                # Analisar o conteúdo do ZIP
                analise_zip = analisar_conteudo_zip(response.content)
                
                if analise_zip:
                    tipo_predominante = analise_zip['tipo_predominante']
                    total_arquivos = analise_zip['total_arquivos']
                    
                    # Decidir como processar baseado no conteúdo
                    if tipo_predominante in ['xml', 'pdf'] and total_arquivos > 0:
                        
                        # Salvar arquivos finais
                        arquivos_salvos = salvar_arquivos_finais(
                            analise_zip['arquivos_finais'], 
                            pasta_destino, 
                            task_data.get('bill_id', 'unknown')
                        )
                        
                        if arquivos_salvos:
                            # Processar cada arquivo salvo
                            resultados = []
                            for arquivo_info in arquivos_salvos:
                                # Determinar task_type baseado no tipo detectado
                                if arquivo_info['tipo'] == "xml":
                                    task_type = "xml"
                                elif arquivo_info['tipo'] == "pdf":
                                    task_type = "arquivo_pdf"
                                else:
                                    task_type = "arquivo"
                                
                                # Preparar payload individual
                                payload_individual = {
                                    **task_data,
                                    "vencimento_info": vencimento_info,
                                    "filename": arquivo_info['nome'],
                                    "total_arquivos_processados": total_processados,
                                    "source": "brudam"
                                }
                                
                                # Adicionar campo específico baseado no tipo
                                if task_type == "xml":
                                    payload_individual["xml_path"] = arquivo_info['caminho']
                                elif task_type == "arquivo_pdf":
                                    payload_individual["path"] = arquivo_info['caminho']
                                
                                # Enviar task individual baseada no tipo detectado
                                send_task(task_type, payload_individual)
                                print(f"� Task enviada para arquivo extraído: {arquivo_info['nome']} (tipo: {task_type})")
                                
                                resultados.append({
                                    "arquivo": arquivo_info['nome'],
                                    "tipo": arquivo_info['tipo'],
                                    "task_type": task_type,
                                    "tamanho": arquivo_info['tamanho'],
                                    "path": arquivo_info['caminho'],
                                    "extraido_de_zip": True
                                })
                            
                            # Retornar None para indicar que tasks já foram enviadas
                            # Não processar novamente no loop final
                            print(f"✅ {len(resultados)} tasks enviadas diretamente para arquivos extraídos de ZIP")
                            return None
                        else:
                            print(f"⚠️ Não foi possível extrair arquivos do ZIP, salvando como ZIP")
                            nome_arquivo = nome_arquivo.replace(".pdf", ".zip").replace(".xml", ".zip")
                            tipo_arquivo = "zip"
                    else:
                        print(f"⚠️ ZIP não contém tipos conhecidos ou está vazio, salvando como ZIP")
                        nome_arquivo = nome_arquivo.replace(".pdf", ".zip").replace(".xml", ".zip") 
                        tipo_arquivo = "zip"
                else:
                    print(f"⚠️ Não foi possível analisar ZIP, salvando como arquivo genérico")
                    nome_arquivo = nome_arquivo.replace(".pdf", ".zip").replace(".xml", ".zip")
                    tipo_arquivo = "zip"
            
            # Se for XML mas vem como ZIP, também ajustar
            elif tipo_arquivo == "xml" and "zip" in content_type.lower():
                print(f"🔄 XML detectado como ZIP, analisando conteúdo...")
                
                # Analisar o conteúdo do ZIP
                analise_zip = analisar_conteudo_zip(response.content)
                
                if analise_zip and analise_zip['tipo_predominante'] == 'xml' and analise_zip.get('arquivos_finais'):
                    print(f"✅ ZIP confirmado como contendo XMLs, processando...")
                    
                    # Salvar arquivos finais
                    arquivos_salvos = salvar_arquivos_finais(
                        analise_zip['arquivos_finais'], 
                        pasta_destino, 
                        task_data.get('bill_id', 'unknown')
                    )
                    
                    if arquivos_salvos:
                        print(f"✅ {len(arquivos_salvos)} XMLs processados do ZIP")
                        
                        # Processar cada XML salvo
                        resultados = []
                        for arquivo_info in arquivos_salvos:
                            if arquivo_info['tipo'] == 'xml':
                                payload_individual = {
                                    **task_data,
                                    "vencimento_info": vencimento_info,
                                    "filename": arquivo_info['nome'],
                                    "total_arquivos_processados": total_processados,
                                    "source": "brudam",
                                    "xml_path": arquivo_info['caminho']
                                }
                                send_task("xml", payload_individual)
                                print(f"📤 Task XML enviada para 'xml': {arquivo_info['nome']}")
                                resultados.append({
                                    "arquivo": arquivo_info['nome'],
                                    "tipo": "xml",
                                    "task_type": "xml",
                                    "tamanho": arquivo_info['tamanho'],
                                    "path": arquivo_info['caminho'],
                                    "extraido_de_zip": True
                                })
                        
                        # Retornar None para indicar que tasks já foram enviadas
                        # Não processar novamente no loop final
                        print(f"✅ {len(resultados)} tasks XML enviadas diretamente para arquivos extraídos de ZIP")
                        return None
                
                # Se chegou aqui, salvar como ZIP mesmo
                print(f"🔄 Salvando como ZIP...")
                nome_arquivo = nome_arquivo.replace(".xml", ".zip")
                tipo_arquivo = "zip"
            
            # Gerar nome único para evitar duplicatas
            nome_final = gerar_nome_unico(pasta_destino, nome_arquivo)
            
            # Normalizar nome do arquivo para ASCII
            nome_final = normalize_to_ascii(nome_final)
            
            # Salvar arquivo na pasta de destino
            path = pasta_destino / nome_final
            with open(path, 'wb') as arquivo:
                arquivo.write(response.content)
            
            print(f"✅ {tipo_arquivo.upper()} salvo: {nome_final}")
            
            # Determinar task_type baseado no tipo de arquivo
            if tipo_arquivo == "xml":
                task_type = "xml"
            elif tipo_arquivo == "pdf":
                task_type = "arquivo_pdf"
            else:
                task_type = "arquivo"
            
            return {
                "arquivo": nome_final,
                "tipo": tipo_arquivo,
                "task_type": task_type,
                "path": str(path),
                "tamanho": len(response.content)
            }
        else:
            print(f"❌ Erro ao baixar {tipo_arquivo}: Status {response.status_code}")
            return None
            
    except Exception as e:
        print(f"❌ Erro no processamento de {tipo_arquivo}: {str(e)}")
        return None

def extrair_links_da_api_brudam(bill_id):
    """Extrai links de download da API do Brudam"""
    links_encontrados = {}
    
    try:
        api_url = f"https://api.brudam.com.br/services/messenger/info/bill?id={bill_id}"
        api_response = requests.get(api_url, timeout=30)
        if api_response.status_code == 200:
            api_data = api_response.json()
            api_links = api_data.get("data", {}).get("links", {})
            
            # Extrair links diretos da API
            if api_links.get("transportDocumentsXml", {}).get("link"):
                links_encontrados['xml_cte'] = api_links["transportDocumentsXml"]["link"]
            
            if api_links.get("transportDocuments", {}).get("link"):
                links_encontrados['dacte_pdf'] = api_links["transportDocuments"]["link"]
            
            # Procurar fatura PDF em 'other'
            outros_links = api_links.get("other", [])
            for item in outros_links:
                if item.get("label", "").lower() == "fatura pdf":
                    links_encontrados['fatura_pdf'] = item.get("link")
                    break
            
            # Boleto se disponível
            boleto_link = api_links.get("paymentSlip", {}).get("link")
            if boleto_link:
                links_encontrados['boleto'] = boleto_link
    
    except Exception as e:
        print(f"⚠️ Erro ao processar API: {e}")
    
    return links_encontrados

print("� Tasklet Baixar via Brudam iniciado...")

task = get_trigger_task()
print(f"📥 Task recebida: {task.type}")

# 1. Extrair dados da task
task_data = task.payload
links = task_data.get("links", [])
data_recebimento = task_data.get("data_recebimento")
thread_id_str = task_data.get("identificador_processo", "unknown")

if not links:
    print("❌ Nenhuma URL recebida na task.")
    send_task("erro", {
        **task_data,
        "msg_erro": "Nenhuma URL recebida na task do Brudam"
    })
    task.complete()
    exit()

print(f" Total de links recebidos: {len(links)}")

# 2. Criar estrutura de pastas
pasta_destino = criar_estrutura_pastas(data_recebimento, thread_id_str)
if not pasta_destino:
    print("❌ Erro ao criar estrutura de pastas")
    send_task("erro", {
        **task_data,
        "msg_erro": "Erro ao criar estrutura de pastas"
    })
    task.complete()
    exit()

# 3. Processar cada link do Brudam
todos_arquivos_baixados = []
total_arquivos_processaveis = task_data.get("total_arquivos_processaveis", 0)
total_processados = total_arquivos_processaveis  # Calcular aqui para usar na função

for url in links:
    # Verificar se é um link do Brudam que contém ID
    if "brudam" not in url.lower():
        print(f"⏭️ Link não é do Brudam, pulando: {url}")
        continue
    
    print(f"🔍 Processando link do Brudam: {url}")
    
    # Extrair o id da URL - melhorar regex para capturar diferentes formatos
    match = re.search(r"[?&]id=([a-f0-9\-]+)", url)
    if not match:
        print(f"❌ Link do Brudam sem ID válido, pulando: {url}")
        continue

    bill_id = match.group(1)
    print(f"🆔 ID extraído: {bill_id}")

    # Fazer request para a API Brudam
    api_url = f"https://api.brudam.com.br/services/messenger/info/bill?id={bill_id}"
    
    try:
        resp = requests.get(api_url, timeout=30)
        resp.raise_for_status()
        data = resp.json()
        print("✅ API Brudam acessada com sucesso")
        
        # Debug: mostrar estrutura da resposta
        if data and "data" in data:
            links_disponiveis = data.get("data", {}).get("links", {})
            print(f"🔗 Links disponíveis na API: {list(links_disponiveis.keys())}")
        else:
            print("⚠️ Resposta da API não contém dados esperados")
            print(f"Estrutura recebida: {list(data.keys()) if data else 'Resposta vazia'}")
    except Exception as e:
        print(f"❌ Erro ao acessar API Brudam: {e}")
        continue

    # Extrair informações de vencimento
    vencimento_info = None
    try:
        vencimento_raw = data.get("data", {}).get("detail", {}).get("dueDate")
        if vencimento_raw:
            vencimento_info = vencimento_raw
            print(f"📅 Vencimento: {vencimento_info}")
    except Exception as e:
        print(f"⚠️ Erro ao extrair vencimento: {e}")

    # Processar diferentes tipos de arquivo
    arquivos_baixados_do_link = []
    todos_os_links = {}

    # Extrair links da API já obtida
    links_data = data.get("data", {}).get("links", {})

    # XML CTe (transportDocumentsXml → xml-ctes)
    if links_data.get("transportDocumentsXml", {}).get("link"):
        todos_os_links['xml_cte'] = links_data["transportDocumentsXml"]["link"]

    # DACTE PDF (transportDocuments → xml-pdf)
    if links_data.get("transportDocuments", {}).get("link"):
        todos_os_links['dacte_pdf'] = links_data["transportDocuments"]["link"]

    # Fatura PDF
    outros_links = links_data.get("other", [])
    for item in outros_links:
        if item.get("label", "").lower() == "fatura pdf":
            todos_os_links['fatura_pdf'] = item.get("link")
            break

    # Boleto
    if links_data.get("paymentSlip", {}).get("link"):
        todos_os_links['boleto'] = links_data["paymentSlip"]["link"]

    print(f"🔗 Links encontrados para download: {list(todos_os_links.keys())}")

    # Processar cada tipo de arquivo encontrado
    for tipo_doc, link_download in todos_os_links.items():
        if tipo_doc == 'xml_cte':
            filename = f"brudam_cte_{bill_id}.xml"
            tipo_arquivo = "xml"
        elif tipo_doc == 'dacte_pdf':
            filename = f"brudam_dacte_{bill_id}.pdf"
            tipo_arquivo = "pdf"
        elif tipo_doc == 'fatura_pdf':
            filename = f"brudam_fatura_{bill_id}.pdf"
            tipo_arquivo = "pdf"
        elif tipo_doc == 'boleto':
            filename = f"brudam_boleto_{bill_id}.pdf"
            tipo_arquivo = "pdf"
        else:
            filename = f"brudam_{tipo_doc}_{bill_id}.pdf"
            tipo_arquivo = "pdf"
        
        # Normalizar nome do arquivo para ASCII
        filename = normalize_to_ascii(filename)
        
        resultado = processar_arquivo_brudam(
            link_download, 
            filename, 
            tipo_arquivo, 
            task_data, 
            url,
            pasta_destino,
            vencimento_info,
            total_processados
        )
        if resultado:
            arquivos_baixados_do_link.append(resultado)
    
    # Adicionar arquivos baixados deste link ao total
    todos_arquivos_baixados.extend(arquivos_baixados_do_link)
    print(f"✅ {len(arquivos_baixados_do_link)} arquivos baixados do link")

# 4. Verificar resultados e enviar tasks
print(f"\n=== RESUMO DO PROCESSAMENTO ===")
print(f"✅ Total de arquivos baixados: {len(todos_arquivos_baixados)}")

if todos_arquivos_baixados:
    print(f"🎉 {len(todos_arquivos_baixados)} arquivos baixados com sucesso!")
    
    # Atualizar total de arquivos processados
    total_processados = total_arquivos_processaveis + len(todos_arquivos_baixados)
    
    # Enviar uma task para cada arquivo baixado
    for arquivo_data in todos_arquivos_baixados:
        task_type = arquivo_data["task_type"]
        filename = arquivo_data["arquivo"]
        
        # Obter o caminho do arquivo - garantir que não seja None
        arquivo_path = arquivo_data.get("path") or arquivo_data.get("caminho")
        
        if not arquivo_path:
            print(f"⚠️ Path não encontrado para {filename}, pulando...")
            continue
        
        # Preparar payload básico com dados originais da task
        payload = {
            **task_data,  # Todos os campos originais da task
            "vencimento_info": vencimento_info,
            "filename": filename,
            "total_arquivos_processados": total_processados,
            "source": "brudam"
        }
        
        # Adicionar campos específicos baseado no tipo
        if task_type == "xml":
            payload["xml_path"] = arquivo_path
            send_task("xml", payload)
        elif task_type == "arquivo_pdf":
            payload["path"] = arquivo_path
            send_task("arquivo_pdf", payload)
        
        print(f"✅ Task '{task_type}' enviada para: {filename}")
        time.sleep(120)  # Aguardar 60 segundos entre envios de tasks
    
    print("✅ Todas as tasks enviadas com sucesso!")
    
else:
    print("❌ Nenhum arquivo encontrado")
    
    # Enviar task de erro apenas se nenhum arquivo foi baixado de todos os links
    error_payload = {
        **task_data,  # Manter todos os campos originais
        "msg_erro": "Nenhum arquivo encontrado"
    }
    send_task("erro", error_payload)
    print("📤 Task de erro enviada!")
    

task.complete()
print("🏁 Tasklet Baixar via Brudam concluído!")
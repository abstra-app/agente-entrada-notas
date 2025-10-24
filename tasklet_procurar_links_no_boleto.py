from abstra.tasks import get_trigger_task, send_task
import PyPDF2
import re
import os

def buscar_links_com_utilidade(links: list[str]) -> list[str]:
    """
    Filtra se os links contêm palavras úteis para construção do pedido de compra, removendo URLs inválidas e buscando padrões de notas, boletos, erps como:
    
    "nota", "boleto", "notafiscal", "invoice", "invoicy", "fatura", "recibo", "nfe", "nfse", "danfe", "danfse",
    "cobranca", "receipt", "payment", "pagamento", "cobrança","omie", "conta azul", "brudam", "granatum", "netsuite", 
    "sap", "asaas", "atlassian", "jira", "trello"
    """
    palavras_chave = [
        "nota", "notafiscal", "invoice", "invoicy",
        "fatura", "recibo", "nfe", "nfse", "danfe", "danfse",
        "receipt",
    ]
    
    links_uteis = []
    for link in links:
        link_lower = link.lower()
        if any(palavra in link_lower for palavra in palavras_chave):
            links_uteis.append(link)
    
    return links_uteis

print("🔍 Tasklet Procurar Links no Boleto iniciado...")

# 1. Obter a task que disparou este tasklet
task = get_trigger_task()
print(f"📥 Task recebida: {task.type}")
print(f"📋 Payload: {task.payload}")

# 2. Extrair informações da task
pdf_path = task.payload.get("path")
filename = task.payload.get("filename", "boleto_desconhecido.pdf")

print(f"📄 Procurando links no boleto: {filename}")
print(f"📂 Caminho: {pdf_path}")

try:
    # 3. Extrair texto do PDF
    print("📖 Extraindo texto do PDF...")
    text_content = ""
    
    with open(pdf_path, 'rb') as file:
        pdf_reader = PyPDF2.PdfReader(file)
        
        # Extrair texto de todas as páginas
        for page_num in range(len(pdf_reader.pages)):
            page = pdf_reader.pages[page_num]
            text_content += page.extract_text() + "\n"
    
    print(f"✅ Texto extraído ({len(text_content)} caracteres)")
    
    # 4. Procurar por links/URLs no texto
    print("🔗 Procurando por links no texto...")
    
    # Padrões para identificar URLs
    url_patterns = [
        r'https?://[^\s<>"{}|\\^`\[\]]+',  # URLs HTTP/HTTPS
        r'www\.[^\s<>"{}|\\^`\[\]]+',      # URLs começando com www
        r'[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}(?:/[^\s<>"{}|\\^`\[\]]*)?'  # Domínios gerais
    ]
    
    links_encontrados = []
    
    for pattern in url_patterns:
        matches = re.findall(pattern, text_content, re.IGNORECASE)
        for match in matches:
            # Limpar e validar o link
            link = match.strip()
            
            # Adicionar protocolo se necessário
            if link.startswith('www.'):
                link = 'http://' + link
            elif not link.startswith(('http://', 'https://')):
                # Para domínios sem protocolo, adicionar http://
                if '.' in link and not link.startswith(('mailto:', 'ftp:')):
                    link = 'http://' + link
            
            # Filtrar links muito curtos ou inválidos
            if len(link) > 10 and '.' in link:
                links_encontrados.append(link)
    
    # Remover duplicatas mantendo a ordem
    links_unicos = []
    for link in links_encontrados:
        if link not in links_unicos:
            links_unicos.append(link)
    
    print(f"🔗 Links encontrados: {len(links_unicos)}")
    for i, link in enumerate(links_unicos, 1):
        print(f"   {i}. {link}")
    
    # 5. Classificar links úteis
    if links_unicos:
        print("🔍 Classificando links úteis...")
        links_uteis = buscar_links_com_utilidade(links_unicos)
        
        print(f"✅ Links úteis filtrados: {len(links_uteis)}")
        for i, link in enumerate(links_uteis, 1):
            print(f"   {i}. {link}")
        
        # 6. Verificar se encontrou links úteis
        if links_uteis:
            print("✅ Links úteis encontrados! Enviando tasks...")
            # Montar o payload de link conforme solicitado
            link_payload = {
                "anexo_e_link": False,
                "email_body": task.payload.get("email_body"),
                "email_from": task.payload.get("email_from"),
                "email_subject": task.payload.get("email_subject"),
                "links": links_uteis
            }
            send_task("link", link_payload)
            print(f"📤 Task 'link' enviada: {link_payload}")
        else:
            print("❌ Nenhum link útil encontrado no boleto (após filtro)")
    else:
        print("❌ Nenhum link encontrado no boleto")
except Exception as e:
    print(f"❌ Erro durante processamento: {str(e)}")
    print(f"📋 Detalhes do erro: {type(e).__name__}")

# 7. Enviar task do tipo "boleto" repetindo o payload recebido
send_task("boleto", task.payload)
print(f"📤 Task 'boleto' enviada com payload: {task.payload}")
# Marcar task como concluída
task.complete()
print("🏁 Processamento de busca de links concluído!")
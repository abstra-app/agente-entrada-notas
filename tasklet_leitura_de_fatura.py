from abstra.tasks import get_trigger_task, send_task
from abstra.ai import parse_invoice
from pathlib import Path
import re

# Lista de UFs brasileiras
UFS_BRASIL = [
    "AC", "AL", "AP", "AM", "BA", "CE", "DF", "ES", "GO", "MA",
    "MT", "MS", "MG", "PA", "PB", "PR", "PE", "PI", "RJ", "RN",
    "RS", "RO", "RR", "SC", "SP", "SE", "TO"
]

def extrair_cep_do_endereco(endereco: str) -> str:
    """Extrai CEP do endereço usando regex"""
    if not endereco:
        return None
    
    # Padrões de CEP: 12345-678 ou 12345678
    padrao_cep = r'\b(\d{5})-?(\d{3})\b'
    match = re.search(padrao_cep, endereco)
    
    if match:
        cep = match.group(1) + match.group(2)
        print(f"📮 CEP extraído: {cep}")
        return cep
    
    return None

def extrair_uf_do_endereco(endereco: str) -> str:
    """Extrai UF do endereço usando lista fixa de estados"""
    if not endereco:
        return None
    
    endereco_upper = endereco.upper()
    
    # Procurar por UF na lista
    for uf in UFS_BRASIL:
        # Procurar UF como palavra isolada ou seguida de vírgula/ponto
        padrao = r'\b' + uf + r'\b'
        if re.search(padrao, endereco_upper):
            print(f"🗺️ UF extraída: {uf}")
            return uf
    
    return None

def extrair_municipio_do_endereco(endereco: str) -> str:
    """Extrai município do endereço (palavra antes da UF)"""
    if not endereco:
        return None
    
    endereco_upper = endereco.upper()
    
    # Tentar encontrar padrão: CIDADE, UF ou CIDADE - UF
    for uf in UFS_BRASIL:
        # Padrão: palavra(s) antes de vírgula/hífen + UF
        padrao = r'([A-ZÀÁÂÃÄÅÇÈÉÊËÌÍÎÏÑÒÓÔÕÖÙÚÛÜ\s]+)[,\-\s]+' + uf + r'\b'
        match = re.search(padrao, endereco_upper)
        
        if match:
            municipio = match.group(1).strip()
            # Limpar possíveis caracteres extras
            municipio = re.sub(r'\s+', ' ', municipio)
            print(f"🏙️ Município extraído: {municipio}")
            return municipio
    
    return None

def extrair_bairro_do_endereco(endereco: str) -> str:
    """Tenta extrair bairro do endereço (geralmente segunda linha)"""
    if not endereco:
        return None
    
    # Dividir por quebras de linha
    linhas = endereco.split('\n')
    
    # Se tiver mais de uma linha, a segunda geralmente é o bairro
    if len(linhas) >= 2:
        bairro = linhas[1].strip()
        # Verificar se não é CEP ou UF
        if not re.search(r'\d{5}-?\d{3}', bairro) and not any(uf in bairro.upper() for uf in UFS_BRASIL):
            print(f"🏘️ Bairro extraído: {bairro}")
            return bairro
    
    return None

def verificar_barueri_no_endereco(endereco: str) -> bool:
    """Verifica se 'Barueri' está presente no endereço (case-insensitive)"""
    if not endereco:
        return False
    
    return 'barueri' in endereco.lower()

def converter_para_centavos(valor: float) -> int:
    """Converte valor em reais para centavos"""
    if valor is None:
        return None
    
    try:
        centavos = int(valor * 100)
        print(f"💰 Valor convertido: R$ {valor} = {centavos} centavos")
        return centavos
    except Exception as e:
        print(f"⚠️ Erro ao converter valor para centavos: {e}")
        return None

print("🔎 Tasklet Leitura de Fatura iniciado...")

# Obter a task que disparou este tasklet
task = get_trigger_task()
print(f"📥 Task recebida: {task.type}")
print(f"📋 Payload: {task.payload}")

# Acessar dados do payload
pdf_path = task.payload.get("pdf_path") or task.payload.get("path")
filename = task.payload.get("filename", "arquivo_desconhecido.pdf")
classificacao = task.payload.get("classificacao", "fatura")

if not pdf_path:
    print("❌ Erro: Nenhum caminho de PDF encontrado na task.")
    exit()

print(f"📄 Lendo documento: {filename}")
print(f"📂 Caminho: {pdf_path}")
print(f"📋 Classificação: {classificacao}")

try:
    pdf_path_obj = Path(pdf_path)
    
    # Extrair dados da fatura usando parse_invoice
    print("🤖 Extraindo dados da fatura com parse_invoice...")
    invoice_data = parse_invoice(pdf_path_obj)
    
    print("\n✅ Dados extraídos do parse_invoice:")
    print(invoice_data)
    
    # Extrair campos do supplier (prestador)
    supplier_address = invoice_data.supplier_address or ""
    supplier_name = invoice_data.supplier_name or ""
    supplier_tax_id = invoice_data.supplier_tax_id or ""
    supplier_email = invoice_data.supplier_email or ""
    
    # Extrair campos do receiver (tomador)
    receiver_address = invoice_data.receiver_address or ""
    receiver_name = invoice_data.receiver_name or ""
    receiver_tax_id = invoice_data.receiver_tax_id or ""
    receiver_email = invoice_data.receiver_email or ""
    
    # Extrair campos da fatura
    invoice_id = invoice_data.invoice_id or ""
    invoice_date = invoice_data.invoice_date
    due_date = invoice_data.due_date
    total_amount = invoice_data.total_amount
    
    # Processar endereço do prestador
    print("\n🔍 Processando endereço do prestador...")
    cep_prestador = extrair_cep_do_endereco(supplier_address)
    uf_prestador = extrair_uf_do_endereco(supplier_address)
    municipio_prestador = extrair_municipio_do_endereco(supplier_address)
    bairro_prestador = extrair_bairro_do_endereco(supplier_address)
    
    # Verificar se é Barueri
    is_barueri = verificar_barueri_no_endereco(supplier_address)
    print(f"🏢 Endereço contém 'Barueri': {is_barueri}")
    
    # Se não conseguiu extrair E não é Barueri, deixa vazio
    if not uf_prestador and not is_barueri:
        uf_prestador = None
        municipio_prestador = None
    elif is_barueri:
        # Se é Barueri, força os valores
        uf_prestador = "SP"
        municipio_prestador = "Barueri"
        print("✅ Dados de Barueri aplicados ao prestador")
    
    # Processar endereço do tomador
    print("\n🔍 Processando endereço do tomador...")
    cep_tomador = extrair_cep_do_endereco(receiver_address)
    uf_tomador = extrair_uf_do_endereco(receiver_address)
    municipio_tomador = extrair_municipio_do_endereco(receiver_address)
    bairro_tomador = extrair_bairro_do_endereco(receiver_address)
    
    # Verificar se tomador é Barueri
    is_barueri_tomador = verificar_barueri_no_endereco(receiver_address)
    print(f"🏢 Endereço do tomador contém 'Barueri': {is_barueri_tomador}")
    
    # Se não conseguiu extrair E não é Barueri, deixa vazio
    if not uf_tomador and not is_barueri_tomador:
        uf_tomador = None
        municipio_tomador = None
    elif is_barueri_tomador:
        # Se é Barueri, força os valores
        uf_tomador = "SP"
        municipio_tomador = "Barueri"
        print("✅ Dados de Barueri aplicados ao tomador")
    
    # Converter valores para centavos
    valor_total_str = str(total_amount) if total_amount is not None else None
    valor_total_centavos = converter_para_centavos(total_amount)
    valor_liquido_centavos = converter_para_centavos(total_amount)  # Assumindo que valor líquido = total para faturas
    
    # Montar municipio_estado_prestador
    municipio_estado_prestador = None
    if municipio_prestador or uf_prestador:
        municipio_estado_prestador = {
            "municipio": municipio_prestador,
            "estado": uf_prestador
        }
    
    # Preparar payload para envio
    payload_fatura = {
        # Campos básicos
        "id_cnae": None,
        "filename": filename,
        "descricao": "Fatura/Invoice",
        "discriminacao": "Fatura/Invoice",
        "file_path": pdf_path,
        "tipo_nota": classificacao,
        "tipo_documento": classificacao,
        "quantidade": None,
        
        # Dados do prestador
        "cnpj_prestador": supplier_tax_id,
        "razao_social_prestador": supplier_name,
        "endereco_prestador": supplier_address,
        "bairro_prestador": bairro_prestador,
        "cep_prestador": cep_prestador,
        "uf_prestador": uf_prestador,
        "municipio_prestador": municipio_prestador,
        "municipio_estado_prestador": municipio_estado_prestador,
        "email_prestador": supplier_email,
        
        # Dados do tomador
        "cnpj_tomador": receiver_tax_id,
        "razao_social_tomador": receiver_name,
        "endereco_tomador": receiver_address,
        "bairro_tomador": bairro_tomador,
        "cep_tomador": cep_tomador,
        "uf_tomador": uf_tomador,
        "email_tomador": receiver_email,
        
        # Dados da nota
        "numero_nota": invoice_id,
        "data_emissao": invoice_date,
        "vencimento_info": due_date,
        "valor_total": valor_total_str,
        "valor_total_centavos": valor_total_centavos,
        "valor_liquido_centavos": valor_liquido_centavos,
        
        # Dados do email
        "email_from": task.payload.get("email_from"),
        "email_body": task.payload.get("email_body"),
        "email_subject": task.payload.get("email_subject"),
        
        # Identificador do processo
        "identificador_processo": task.payload.get("identificador_processo", ""),
    }
    
    print("\n📤 Enviando task 'fatura_invoice' com os dados extraídos...")
    print(f"📊 Resumo dos dados:")
    print(f"  - Prestador: {supplier_name} ({supplier_tax_id})")
    print(f"  - Tomador: {receiver_name} ({receiver_tax_id})")
    print(f"  - Nota: {invoice_id}")
    print(f"  - Valor: R$ {total_amount}")
    print(f"  - Data Emissão: {invoice_date}")
    print(f"  - Vencimento: {due_date}")
    
    send_task("fatura_invoice", payload_fatura)
    print("✅ Task enviada com sucesso!")
    
except Exception as e:
    print(f"❌ Erro ao processar fatura: {str(e)}")
    
    # Enviar task de erro
    send_task(
        "erro_fatura",
        {
            "erro": str(e),
            "pdf_path": pdf_path,
            "filename": filename,
            "email_from": task.payload.get("email_from", ""),
            "email_subject": task.payload.get("email_subject", ""),
            "email_body": task.payload.get("email_body", ""),
            "identificador_processo": task.payload.get("identificador_processo", ""),
        }
    )
    print("📤 Task de erro enviada.")

finally:
    task.complete()
    print("🏁 Leitura de fatura concluída!")

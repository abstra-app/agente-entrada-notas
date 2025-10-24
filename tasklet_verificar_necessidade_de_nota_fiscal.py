from abstra.tasks import get_trigger_task, send_task
from abstra.files import get_persistent_dir
import pandas as pd
import re
from pathlib import Path

# Get the task that triggered this script execution
task = get_trigger_task()
payload = task.get_payload()
task_type = task.type

print(f"Processing task: {task.id}")
print(f"Task type: {task_type}")
print(f"Task payload: {payload}")

def normalizar_cnpj(cnpj):
    """
    Remove formatação do CNPJ, deixando apenas números
    """
    if not cnpj:
        return ""
    return re.sub(r'\D', '', str(cnpj))

def verificar_necessidade_nota_fiscal(cnpj_prestador, task_type):
    """
    Verifica na planilha se o fornecedor precisa de nota fiscal
    Retorna o tipo de task a ser enviada baseado no tipo recebido e no documento na planilha
    """
    try:
        # Caminho para a planilha no diretório persistente
        persistent_dir = Path(get_persistent_dir())
        planilha_path = persistent_dir / "Fornecedores x documentos"
        
        # Tenta diferentes extensões de arquivo
        possible_extensions = ['.xlsx', '.xls', '.csv']
        df = None
        
        for ext in possible_extensions:
            file_path = planilha_path.with_suffix(ext)
            if file_path.exists():
                print(f"Planilha encontrada: {file_path}")
                if ext == '.csv':
                    df = pd.read_csv(file_path)
                else:
                    df = pd.read_excel(file_path)
                break
        
        if df is None:
            print(f"AVISO: Planilha 'Fornecedores x documentos' não encontrada em {persistent_dir}")
            print("Assumindo que PRECISA de nota fiscal (padrão quando planilha não encontrada)")
            # Se não encontrar planilha, assume que precisa de nota
            if task_type == 'fatura_invoice':
                return 'precisa_nota_para_add_invoice'
            elif task_type == 'boleto':
                return 'precisa_nota_para_add_boleto'
            else:
                print(f"AVISO: Tipo de task desconhecido: {task_type}")
                return 'precisa_nota_para_add_invoice'  # Padrão
        
        print(f"Planilha carregada com {len(df)} linhas")
        print(f"Colunas disponíveis: {df.columns.tolist()}")
        
        # Verifica se a coluna existe
        if 'Cadastro federal do fornecedor' not in df.columns:
            print(f"AVISO: Coluna 'Cadastro federal do fornecedor' não encontrada")
            print("Assumindo que PRECISA de nota fiscal (padrão quando coluna não encontrada)")
            if task_type == 'fatura_invoice':
                return 'precisa_nota_para_add_invoice'
            elif task_type == 'boleto':
                return 'precisa_nota_para_add_boleto'
            else:
                print(f"AVISO: Tipo de task desconhecido: {task_type}")
                return 'precisa_nota_para_add_invoice'  # Padrão
        
        # Normaliza o CNPJ recebido
        cnpj_normalizado = normalizar_cnpj(cnpj_prestador)
        print(f"CNPJ do prestador (normalizado): {cnpj_normalizado}")
        
        # Normaliza os CNPJs da planilha e busca correspondência
        for index, row in df.iterrows():
            cnpj_planilha = normalizar_cnpj(row['Cadastro federal do fornecedor'])
            
            if cnpj_planilha == cnpj_normalizado:
                print(f"Match encontrado na linha {index + 1}")
                
                # Verifica a coluna "Documento"
                tipo_documento = str(row.get('Documento', '')).strip().upper()
                print(f"Tipo de documento na planilha: {tipo_documento}")
                
                # Se o documento for NFS-E ou NFE, precisa de nota fiscal
                if tipo_documento in ['NFS-E', 'NFSE', 'NFE', 'NF-E']:
                    print("Fornecedor precisa de nota fiscal")
                    if task_type == 'fatura_invoice':
                        return 'precisa_nota_para_add_invoice'
                    elif task_type == 'boleto':
                        return 'precisa_nota_para_add_boleto'
                    else:
                        print(f"AVISO: Tipo de task desconhecido: {task_type}")
                        return 'precisa_nota_para_add_invoice'  # Padrão
                else:
                    # Qualquer outro tipo de documento (FATURA, INVOICE, vazio, etc.) não precisa de nota
                    print(f"Tipo de documento '{tipo_documento}' não requer nota fiscal")
                    return 'nao_precisa'
        
        print("CNPJ não encontrado na planilha")
        print("Assumindo que PRECISA de nota fiscal (padrão quando não encontrado)")
        # Se não encontrar o CNPJ, assume que precisa de nota (comportamento seguro)
        if task_type == 'fatura_invoice':
            return 'precisa_nota_para_add_invoice'
        elif task_type == 'boleto':
            return 'precisa_nota_para_add_boleto'
        else:
            print(f"AVISO: Tipo de task desconhecido: {task_type}")
            return 'precisa_nota_para_add_invoice'  # Padrão
        
    except Exception as e:
        print(f"Erro ao verificar planilha: {str(e)}")
        print("Por segurança, assumindo que PRECISA de nota fiscal")
        if task_type == 'fatura_invoice':
            return 'precisa_nota_para_add_invoice'
        elif task_type == 'boleto':
            return 'precisa_nota_para_add_boleto'
        else:
            print(f"AVISO: Tipo de task desconhecido: {task_type}")
            return 'precisa_nota_para_add_invoice'  # Padrão

# Extrai o CNPJ do prestador do payload
cnpj_prestador = payload.get('cnpj_prestador', '')

if not cnpj_prestador:
    print("AVISO: cnpj_prestador não encontrado no payload")
    print("Por segurança, assumindo que PRECISA de nota fiscal")
    # Define o tipo baseado na task recebida
    if task_type == 'fatura_invoice':
        tipo_task_enviar = 'precisa_nota_para_add_invoice'
    elif task_type == 'boleto':
        tipo_task_enviar = 'precisa_nota_para_add_boleto'
    else:
        print(f"AVISO: Tipo de task desconhecido: {task_type}")
        tipo_task_enviar = 'precisa_nota_para_add_invoice'  # Padrão
else:
    # Verifica a necessidade de nota fiscal baseado no tipo da task e na planilha
    tipo_task_enviar = verificar_necessidade_nota_fiscal(cnpj_prestador, task_type)

# Envia a task com o tipo apropriado
print(f"Enviando task com tipo: {tipo_task_enviar}")
send_task(tipo_task_enviar, payload)

# Marca a task como completa
task.complete()
print("Task completada com sucesso")

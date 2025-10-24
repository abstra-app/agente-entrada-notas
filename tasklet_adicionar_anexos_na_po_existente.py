"""Tasklet: Atualizar NetSuite com Boleto

FUNCIONALIDADE PRINCIPAL:
Este tasklet atualiza uma Purchase Order existente no NetSuite com:
1. Data de vencimento (due date)
2. Arquivo de boleto (upload e anexação)

FLUXO DE EXECUÇÃO:
1. Recebe task 'nota_sem_boleto' do tasklet "Verificar Duplicatas no Netsuite"
2. Identifica a PO duplicada que precisa ser atualizada
3. Extrai dados do boleto (arquivo e vencimento) do payload
4. Verifica se PO já tem boleto e due_date preenchidos
   - Compara nome do arquivo para detectar duplicação exata
   - Busca palavras-chave (boleto, payment, slip) nos arquivos anexados
5. Atualiza o campo due_date da PO PRIMEIRO (evita workflow lock)
6. Faz upload do arquivo de boleto para o File Cabinet
7. Anexa o boleto à PO usando SOAP API

NOTAS IMPORTANTES:
1. A ordem das operações foi otimizada para atualizar o due_date ANTES de anexar
   o arquivo. Isso evita problemas de workflow lock que podem ocorrer após a
   anexação de arquivos via SOAP API.

2. O sistema verifica duplicação de arquivos de duas formas:
   - Comparação exata de nomes de arquivo (evita anexar o mesmo arquivo 2x)
   - Busca por palavras-chave de boleto nos nomes dos arquivos anexados

ORIGEM DOS DADOS:
- Tasklet "Verificar Duplicatas no Netsuite" (task type: nota_sem_boleto)
- Payload contém:
  - Dados da nota fiscal (número, total, CNPJ)
  - Dados do boleto (arquivo, vencimento)
  - Informações das POs duplicadas incompletas

REQUISITOS DA CONEXÃO NETSUITE:
- suiteQL: Para consultas de dados
- fileCabinet: Para operações com arquivos
- soap: Para anexar arquivos (CRÍTICO!)
- rest/purchaseOrder: Para atualizar Purchase Orders

REFERÊNCIA:
https://www.abstra.io/docs/tools/connectors/examples/netsuite/retrieving-updating-files
https://www.abstra.io/docs/tools/connectors/examples/netsuite/attaching-files-to-records
"""

from abstra.tasks import get_trigger_task, send_task
from abstra.connectors import run_connection_action
import os
import json
import base64
import time
from datetime import datetime
from typing import Dict, Any, Optional, Callable, List

CONNECTION_NAME = os.getenv("NETSUITE_CONNECTION_NAME", "netsuite")

# Configurações de retry
MAX_RETRIES = 3
INITIAL_BACKOFF = 2  # segundos
BACKOFF_MULTIPLIER = 2  # backoff exponencial

def retry_with_backoff(func: Callable, *args, max_retries: int = MAX_RETRIES, **kwargs) -> Any:
    """
    Executa uma função com retry automático e backoff exponencial
    
    Args:
        func: Função a ser executada
        *args: Argumentos posicionais da função
        max_retries: Número máximo de tentativas
        **kwargs: Argumentos nomeados da função
    
    Returns:
        Resultado da função ou None se falhar após todas as tentativas
    """
    backoff = INITIAL_BACKOFF
    
    for attempt in range(1, max_retries + 1):
        try:
            result = func(*args, **kwargs)
            if attempt > 1:
                print(f"✅ Sucesso na tentativa {attempt}/{max_retries}")
            return result
        except Exception as e:
            error_msg = str(e).lower()
            
            # Verifica se é um erro recuperável (vale a pena tentar de novo)
            erros_recuperaveis = [
                'timeout',
                'connection',
                'network',
                'rate limit',
                'temporarily unavailable',
                'service unavailable',
                'gateway timeout',
                'bad gateway',
                'too many requests'
            ]
            
            is_recoverable = any(err in error_msg for err in erros_recuperaveis)
            
            if attempt < max_retries and is_recoverable:
                print(f"⚠️ Tentativa {attempt}/{max_retries} falhou: {e}")
                print(f"⏳ Aguardando {backoff}s antes de tentar novamente...")
                time.sleep(backoff)
                backoff *= BACKOFF_MULTIPLIER
            else:
                if attempt == max_retries:
                    print(f"❌ Falha após {max_retries} tentativas: {e}")
                else:
                    print(f"❌ Erro não recuperável (não vale retry): {e}")
                
                import traceback
                print(f"📋 Stack trace: {traceback.format_exc()}")
                return None
    
    return None

def file_to_base64(file_path: str) -> str:
    """Converte arquivo para base64"""
    with open(file_path, "rb") as f:
        return base64.b64encode(f.read()).decode("utf-8")

def upload_file_to_netsuite(file_path: str, file_type: str = "PDF") -> Optional[str]:
    """
    Upload de arquivo para o NetSuite File Cabinet
    
    Args:
        file_path: Caminho do arquivo local
        file_type: Tipo do arquivo (PDF, EXCEL, WORD, etc.)
    
    Returns:
        ID do arquivo no NetSuite ou None se falhar
    """
    if not file_path or not os.path.exists(file_path):
        print(f"❌ Arquivo não encontrado: {file_path}")
        return None
    
    file_size = os.path.getsize(file_path)
    file_size_mb = file_size / (1024 * 1024)
    
    if file_size_mb > 10:
        print(f"⚠️ AVISO: Arquivo '{os.path.basename(file_path)}' tem {file_size_mb:.2f}MB")
        print(f"   O limite da API SOAP é 10MB. O upload pode falhar.")
    
    file_name = os.path.basename(file_path)
    print(f"📤 Enviando arquivo '{file_name}' ({file_size_mb:.2f}MB) para o NetSuite...")
    
    file_content_base64 = file_to_base64(file_path)
    
    def _upload():
        result = run_connection_action(
            CONNECTION_NAME,
            "add_file",
            {
                "name": file_name,
                "content": file_content_base64,
                "fileType": file_type.upper()
            }
        )
        return result
    
    result = retry_with_backoff(_upload)
    
    if result:
        file_id = result.get("id") or result.get("internalId")
        print(f"✅ Arquivo enviado com sucesso! ID: {file_id}")
        return file_id
    else:
        print(f"❌ Falha ao enviar arquivo '{file_name}' após {MAX_RETRIES} tentativas")
        return None

def anexar_arquivo_ao_pedido(po_id: str, file_id: str, file_description: str = "Boleto") -> bool:
    """
    Anexa um arquivo a uma Purchase Order no NetSuite usando SOAP API
    
    Args:
        po_id: ID interno da Purchase Order
        file_id: ID interno do arquivo no File Cabinet
        file_description: Descrição do anexo
    
    Returns:
        True se anexado com sucesso, False caso contrário
    """
    if not po_id or not file_id:
        print(f"⚠️ IDs inválidos - PO: {po_id}, File: {file_id}")
        return False
    
    print(f"🔗 Anexando arquivo {file_id} à Purchase Order {po_id}...")
    
    def _attach():
        result = run_connection_action(
            CONNECTION_NAME,
            "attach",
            {
                "attachTo": {
                    "type": "purchaseOrder",
                    "internalId": str(po_id)
                },
                "attachedRecord": {
                    "type": "file",
                    "internalId": str(file_id)
                }
            }
        )
        return result
    
    result = retry_with_backoff(_attach)
    
    if result:
        print(f"✅ Arquivo anexado com sucesso!")
        print(f"📋 Retorno: {result}")
        return True
    else:
        print(f"❌ Falha ao anexar arquivo após {MAX_RETRIES} tentativas")
        error_msg = "Falha ao anexar arquivo à PO"
        print(f"💡 DICA: Verifique se o recurso 'soap' está habilitado na conexão NetSuite")
        print(f"💡 DICA: Verifique se o PO ID ({po_id}) e File ID ({file_id}) existem no NetSuite")
        return False

def atualizar_due_date_po(po_id: str, due_date: str) -> bool:
    """
    Atualiza a data de vencimento (due date) de uma Purchase Order
    
    Args:
        po_id: ID interno da Purchase Order
        due_date: Data de vencimento no formato YYYY-MM-DD
    
    Returns:
        True se atualizado com sucesso, False caso contrário
    """
    if not po_id or not due_date:
        print(f"⚠️ Dados inválidos - PO: {po_id}, Due Date: {due_date}")
        return False
    
    print(f"📅 Atualizando due_date da PO {po_id} para {due_date}...")
    
    # Valida formato da data
    try:
        datetime.strptime(due_date, "%Y-%m-%d")
    except ValueError:
        print(f"❌ Formato de data inválido: {due_date}. Use YYYY-MM-DD")
        return False
    
    def _update_due_date():
        result = run_connection_action(
            CONNECTION_NAME,
            "patch_purchase_order_by_id",
            {
                "id": int(po_id),
                "data": {
                    "dueDate": due_date
                }
            }
        )
        return result
    
    result = retry_with_backoff(_update_due_date)
    
    if result:
        print(f"✅ Due date atualizado com sucesso!")
        print(f"📋 Retorno: {result}")
        return True
    else:
        print(f"❌ Falha ao atualizar due_date após {MAX_RETRIES} tentativas")
        return False

def extrair_dados_boleto(payload: Dict[str, Any]) -> Dict[str, Any]:
    """
    Extrai dados do boleto do payload
    
    Args:
        payload: Payload recebido da task
    
    Returns:
        Dict com:
            - boleto_file_path: Caminho do arquivo de boleto
            - vencimento: Data de vencimento (YYYY-MM-DD)
    """
    print("🔍 Extraindo dados do boleto do payload...")
    
    boleto_info = {
        'boleto_file_path': None,
        'vencimento': None
    }
    
    # Campos possíveis para caminho do arquivo de boleto
    boleto_file_fields = [
        'boleto_filepath',      # Campo usado no payload atual
        'boleto_file_path',
        'boleto_path',
        'file_path_boleto',
        'payment_slip_path',
        'bank_slip_path'
    ]
    
    # Campos possíveis para data de vencimento
    vencimento_fields = [
        'vencimento',
        'vencimento_info',
        'data_vencimento',
        'due_date',
        'payment_due_date',
        'expiration_date'
    ]
    
    # Busca caminho do arquivo de boleto
    for field in boleto_file_fields:
        if field in payload and payload[field]:
            boleto_info['boleto_file_path'] = payload[field]
            print(f"✅ Caminho do boleto encontrado no campo '{field}': {boleto_info['boleto_file_path']}")
            break
    
    # Também verifica em objetos aninhados
    if not boleto_info['boleto_file_path']:
        nested_objects = ['dados_boleto', 'boleto', 'payment_slip', 'bank_slip']
        for obj_name in nested_objects:
            if obj_name in payload and isinstance(payload[obj_name], dict):
                for field in boleto_file_fields:
                    if field in payload[obj_name] and payload[obj_name][field]:
                        boleto_info['boleto_file_path'] = payload[obj_name][field]
                        print(f"✅ Caminho do boleto encontrado em '{obj_name}.{field}': {boleto_info['boleto_file_path']}")
                        break
                if boleto_info['boleto_file_path']:
                    break
    
    # Busca data de vencimento
    for field in vencimento_fields:
        if field in payload and payload[field]:
            vencimento_raw = payload[field]
            # Tenta formatar para YYYY-MM-DD se necessário
            boleto_info['vencimento'] = formatar_data_vencimento(vencimento_raw)
            if boleto_info['vencimento']:
                print(f"✅ Vencimento encontrado no campo '{field}': {vencimento_raw} → {boleto_info['vencimento']}")
                break
    
    # Também verifica em objetos aninhados
    if not boleto_info['vencimento']:
        nested_objects = ['dados_boleto', 'boleto', 'payment_slip', 'bank_slip']
        for obj_name in nested_objects:
            if obj_name in payload and isinstance(payload[obj_name], dict):
                for field in vencimento_fields:
                    if field in payload[obj_name] and payload[obj_name][field]:
                        vencimento_raw = payload[obj_name][field]
                        boleto_info['vencimento'] = formatar_data_vencimento(vencimento_raw)
                        if boleto_info['vencimento']:
                            print(f"✅ Vencimento encontrado em '{obj_name}.{field}': {vencimento_raw} → {boleto_info['vencimento']}")
                            break
                if boleto_info['vencimento']:
                    break
    
    return boleto_info

def formatar_data_vencimento(data_raw: Any) -> Optional[str]:
    """
    Formata data de vencimento para o padrão YYYY-MM-DD
    
    Args:
        data_raw: Data em diversos formatos possíveis
    
    Returns:
        Data formatada em YYYY-MM-DD ou None se não conseguir converter
    """
    if not data_raw:
        return None
    
    # Se já está no formato correto
    if isinstance(data_raw, str):
        try:
            # Tenta parsear como YYYY-MM-DD
            datetime.strptime(data_raw, "%Y-%m-%d")
            return data_raw
        except ValueError:
            pass
        
        # Tenta outros formatos comuns
        formatos = [
            "%d/%m/%Y",  # 31/12/2024
            "%Y/%m/%d",  # 2024/12/31
            "%d-%m-%Y",  # 31-12-2024
            "%Y-%m-%dT%H:%M:%S",  # ISO com tempo
            "%Y-%m-%dT%H:%M:%S.%f"  # ISO com microsegundos
        ]
        
        for formato in formatos:
            try:
                dt = datetime.strptime(data_raw, formato)
                return dt.strftime("%Y-%m-%d")
            except ValueError:
                continue
    
    # Se é um objeto datetime
    if isinstance(data_raw, datetime):
        return data_raw.strftime("%Y-%m-%d")
    
    print(f"⚠️ Não foi possível formatar a data: {data_raw}")
    return None

def buscar_po_id_por_numero(numero_po: str) -> Optional[str]:
    """
    Busca o ID interno de uma PO usando seu número (tranid)
    
    Args:
        numero_po: Número da PO (ex: "PO9036")
    
    Returns:
        ID interno da PO ou None se não encontrar
    """
    if not numero_po:
        return None
    
    print(f"🔍 Buscando ID interno da PO com número '{numero_po}'...")
    
    def _query_po():
        suiteql_query = f"SELECT id, tranid FROM transaction WHERE type = 'PurchOrd' AND tranid = '{numero_po}'"
        result = run_connection_action(
            CONNECTION_NAME,
            "query",
            {"query": suiteql_query}
        )
        return result
    
    result = retry_with_backoff(_query_po)
    
    if result:
        # Extrai os resultados
        items = []
        if isinstance(result, dict):
            items = result.get('items', result.get('data', result.get('records', [])))
        elif isinstance(result, list):
            items = result
        
        if items and len(items) > 0:
            po_id = str(items[0].get('id'))
            print(f"✅ PO encontrada! Número: {numero_po} → ID: {po_id}")
            return po_id
        else:
            print(f"⚠️ Nenhuma PO encontrada com o número '{numero_po}'")
            return None
    else:
        print(f"❌ Falha ao buscar PO após {MAX_RETRIES} tentativas")
        return None

def identificar_po_para_atualizar(payload: Dict[str, Any]) -> Optional[str]:
    """
    Identifica qual PO precisa ser atualizada
    
    Args:
        payload: Payload recebido da task
    
    Returns:
        ID da PO a ser atualizada ou None se não encontrar
    """
    print("🔍 Identificando PO para atualizar...")
    
    # Verifica se o payload contém informações sobre POs incompletas
    # (enviadas pelo tasklet "Verificar Duplicatas")
    
    # PRIORIDADE 1: Campos com ID interno da PO
    po_id_fields = [
        'id_po',           # Campo usado no payload atual
        'po_id',
        'purchase_order_id',
        'order_id',
        'netsuite_po_id'
    ]
    
    # Busca diretamente no payload
    for field in po_id_fields:
        if field in payload and payload[field]:
            po_id = str(payload[field])
            print(f"✅ PO ID encontrado no campo '{field}': {po_id}")
            return po_id
    
    # Busca em objetos aninhados
    nested_objects = ['pos_incompletas', 'duplicatas', 'po_info']
    for obj_name in nested_objects:
        if obj_name in payload:
            obj_data = payload[obj_name]
            
            # Se for lista, pega o primeiro item
            if isinstance(obj_data, list) and len(obj_data) > 0:
                obj_data = obj_data[0]
            
            if isinstance(obj_data, dict):
                for field in po_id_fields + ['order_id', 'id']:
                    if field in obj_data and obj_data[field]:
                        po_id = str(obj_data[field])
                        print(f"✅ PO ID encontrado em '{obj_name}.{field}': {po_id}")
                        return po_id
    
    # PRIORIDADE 2: Campos com número da PO (tranid)
    # Se não encontrou o ID, tenta buscar pelo número da PO
    numero_po_fields = [
        'numero_po',
        'po_number',
        'tranid',
        'transaction_id',
        'po_tranid'
    ]
    
    for field in numero_po_fields:
        if field in payload and payload[field]:
            numero_po = str(payload[field]).strip()
            print(f"✅ Número da PO encontrado no campo '{field}': {numero_po}")
            
            # Busca o ID interno usando o número
            po_id = buscar_po_id_por_numero(numero_po)
            if po_id:
                return po_id
    
    # Também busca em objetos aninhados
    for obj_name in nested_objects:
        if obj_name in payload:
            obj_data = payload[obj_name]
            
            if isinstance(obj_data, list) and len(obj_data) > 0:
                obj_data = obj_data[0]
            
            if isinstance(obj_data, dict):
                for field in numero_po_fields:
                    if field in obj_data and obj_data[field]:
                        numero_po = str(obj_data[field]).strip()
                        print(f"✅ Número da PO encontrado em '{obj_name}.{field}': {numero_po}")
                        
                        po_id = buscar_po_id_por_numero(numero_po)
                        if po_id:
                            return po_id
    
    print("⚠️ PO ID não encontrado no payload")
    print("💡 Campos disponíveis no payload:")
    for key in payload.keys():
        print(f"   - {key}: {type(payload[key])}")
    
    return None

def buscar_arquivos_da_po(po_id: str) -> List[dict]:
    """
    Tenta buscar arquivos anexados à PO usando expandSubResources
    
    NOTA: Esta é uma tentativa experimental. Se não funcionar, retorna lista vazia
    e o sistema continua funcionando normalmente (graceful degradation).
    
    Args:
        po_id (str): ID da Purchase Order
    
    Returns:
        List[dict]: Lista de arquivos anexados ou [] se não encontrar/falhar
    """
    print(f"📎 Tentando buscar arquivos anexados à PO {po_id}...")
    
    try:
        # Tenta usar expandSubResources para buscar anexos
        result = run_connection_action(
            CONNECTION_NAME,
            "get_purchase_order_by_id",
            {"id": int(po_id), "expandSubResources": True}
        )
        
        if not result:
            print(f"⚠️ Não foi possível obter detalhes da PO {po_id}")
            return []
        
        # Procura em campos possíveis onde arquivos podem estar
        campos_possiveis = ['files', 'attachments', 'fileAttachments', 'links', 'mediaItems']
        
        for campo in campos_possiveis:
            if campo in result and result[campo]:
                arquivos = result[campo]
                # Garante que é uma lista
                if not isinstance(arquivos, list):
                    arquivos = [arquivos]
                
                print(f"✅ Encontrados {len(arquivos)} arquivo(s) no campo '{campo}'")
                return arquivos
        
        # Se não encontrou em nenhum campo, mostra campos disponíveis para debug
        print(f"⚠️ Nenhum arquivo encontrado. Campos disponíveis na resposta:")
        print(f"   {list(result.keys())}")
        return []
        
    except Exception as e:
        error_msg = str(e).lower()
        
        # Se for erro de workflow lock, informa mas não falha
        if 'workflow' in error_msg or 'locked' in error_msg:
            print(f"⚠️ PO bloqueada por workflow - não é possível verificar arquivos")
            print(f"   Continuando sem verificação de arquivos...")
        else:
            print(f"⚠️ Erro ao buscar arquivos: {e}")
        
        # Graceful degradation: retorna lista vazia
        return []

def buscar_due_date_da_po(po_id: str) -> Optional[str]:
    """
    Busca a data de vencimento (due date) de uma Purchase Order
    
    Args:
        po_id (str): ID da Purchase Order
    
    Returns:
        str: Data de vencimento ou None se não encontrada
    """
    print(f"📅 Buscando due_date da PO {po_id}...")
    
    try:
        # Query SuiteQL para buscar due_date
        suiteql_query = f"SELECT id, duedate FROM transaction WHERE id = {po_id} AND type = 'PurchOrd'"
        
        result = retry_with_backoff(
            lambda: run_connection_action(CONNECTION_NAME, "query", {"query": suiteql_query})
        )
        
        if not result:
            print(f"⚠️ Não foi possível obter detalhes da PO {po_id}")
            return None
        
        # Extrai os resultados
        items = []
        if isinstance(result, dict):
            items = result.get('items', result.get('data', result.get('records', [])))
        elif isinstance(result, list):
            items = result
        
        if items and len(items) > 0:
            due_date = items[0].get('duedate')
            if due_date:
                print(f"✅ Due date encontrado: {due_date}")
            else:
                print(f"⚠️ Due date não encontrado na PO {po_id}")
            return due_date
        else:
            print(f"⚠️ PO {po_id} não encontrada")
            return None
        
    except Exception as e:
        print(f"❌ Erro ao buscar due_date da PO {po_id}: {e}")
        return None

def verificar_boleto_e_due_date_na_po(po_id: str, nome_arquivo_novo: Optional[str] = None) -> Dict[str, Any]:
    """
    Verifica se a PO já tem boleto anexado E due_date preenchido
    
    Esta função tenta verificar ambos os campos para evitar duplicação.
    Se a verificação de arquivos falhar (ex: PO bloqueada), continua
    normalmente verificando apenas o due_date.
    
    Args:
        po_id (str): ID da Purchase Order
        nome_arquivo_novo (Optional[str]): Nome do arquivo que será enviado,
            para verificar se já existe um arquivo com o mesmo nome anexado
    
    Returns:
        Dict com:
            - tem_boleto (bool): Se tem boleto anexado
            - tem_due_date (bool): Se tem data de vencimento
            - arquivos (List[dict]): Lista de arquivos anexados
            - due_date (str): Data de vencimento ou None
            - arquivo_duplicado (bool): Se já existe arquivo com mesmo nome
            - nome_arquivo_duplicado (str): Nome do arquivo duplicado encontrado
    """
    print(f"\n🔍 Verificando boleto e due_date na PO {po_id}...")
    print("="*60)
    
    # Busca arquivos anexados
    arquivos = buscar_arquivos_da_po(po_id)
    
    # Identifica boletos pelo nome do arquivo E verifica duplicação
    tem_boleto = False
    arquivo_duplicado = False
    nome_arquivo_duplicado = None
    
    if arquivos:
        palavras_chave_boleto = ['boleto', 'payment', 'slip', 'bank_slip', 'pagamento']
        
        print(f"🔍 Analisando {len(arquivos)} arquivo(s) anexado(s):")
        for i, arquivo in enumerate(arquivos, 1):
            nome_arquivo = arquivo.get('name', '')
            print(f"   {i}. '{nome_arquivo}'")
            
            # VERIFICAÇÃO 1: Compara nome do arquivo (evita duplicação exata)
            if nome_arquivo_novo and nome_arquivo == nome_arquivo_novo:
                arquivo_duplicado = True
                nome_arquivo_duplicado = nome_arquivo
                tem_boleto = True  # Considera que já tem o boleto se o nome é idêntico
                print(f"      ✅ ARQUIVO IDÊNTICO encontrado! (mesmo nome do arquivo a ser enviado)")
                break
            
            # VERIFICAÇÃO 2: Verifica se tem palavras-chave de boleto no nome
            if any(palavra in nome_arquivo.lower() for palavra in palavras_chave_boleto):
                tem_boleto = True
                print(f"      ✅ Identificado como BOLETO (por palavra-chave)")
                # Não faz break aqui, continua verificando outros arquivos
                # para ver se há duplicação exata
            else:
                print(f"      ⚠️ Não identificado como boleto (sem palavras-chave)")
        
        # Se não encontrou boleto mas tem arquivos, mostra aviso
        if not tem_boleto and not arquivo_duplicado and arquivos:
            print(f"\n⚠️ AVISO: {len(arquivos)} arquivo(s) encontrado(s), mas nenhum identificado como boleto")
            print(f"   Palavras-chave buscadas: {', '.join(palavras_chave_boleto)}")
            if nome_arquivo_novo:
                print(f"   Arquivo a ser enviado: '{nome_arquivo_novo}'")
            print(f"   Considere renomear o arquivo para incluir 'boleto' no nome")
    
    # Busca due_date
    due_date = buscar_due_date_da_po(po_id)
    
    resultado = {
        'tem_boleto': tem_boleto,
        'tem_due_date': due_date is not None and str(due_date).strip() != '',
        'arquivos': arquivos,
        'due_date': due_date,
        'arquivo_duplicado': arquivo_duplicado,
        'nome_arquivo_duplicado': nome_arquivo_duplicado
    }
    
    print("\n📊 Resultado da verificação:")
    print(f"   ✓ Tem boleto anexado: {'SIM' if resultado['tem_boleto'] else 'NÃO'} ({len(arquivos)} arquivo(s) encontrado(s))")
    print(f"   ✓ Tem due_date preenchido: {'SIM' if resultado['tem_due_date'] else 'NÃO'}")
    if resultado['tem_due_date']:
        print(f"   ✓ Due date atual: {due_date}")
    
    if resultado['arquivo_duplicado']:
        print(f"\n⚠️ DUPLICAÇÃO DETECTADA: Arquivo '{resultado['nome_arquivo_duplicado']}' já anexado")
    
    print("="*60)
    
    return resultado

def main():
    print("🚀 Tasklet 'Atualizar NetSuite com Boleto' iniciado.")
    print("=" * 60)

    task = get_trigger_task()
    if not task:
        print("❌ Erro: Tasklet não foi disparado por um task.")
        return

    payload = task.payload
    print(f"📦 Payload recebido:")
    print(json.dumps(payload, indent=2, ensure_ascii=False))
    
    # PASSO 1: Identificar a PO que precisa ser atualizada
    print("\n" + "="*60)
    print("🔍 PASSO 1: IDENTIFICAR PO PARA ATUALIZAR")
    print("="*60)
    
    po_id = identificar_po_para_atualizar(payload)
    
    if not po_id:
        erro_msg = "Não foi possível identificar a PO para atualizar"
        razao = "O payload não contém campos válidos de PO ID ou número da PO"
        
        print(f"\n{'='*60}")
        print(f"❌ ERRO: {erro_msg}")
        print(f"📋 RAZÃO: {razao}")
        print(f"💡 SOLUÇÃO: Verifique se o payload contém 'po_id', 'numero_po' ou campos similares")
        print(f"{'='*60}\n")
        
        # Envia task de erro
        print("📤 Enviando task de erro...")
        send_task(
            "erro",
            payload={
                "tasklet": "Atualizar NetSuite com Boleto",
                "erro": erro_msg,
                "razao": razao,
                "tipo_erro": "po_nao_identificada",
                "payload_original": payload,
                "timestamp": datetime.now().isoformat()
            }
        )
        
        print("🔚 Encerrando tasklet")
        task.complete()
        return
    
    print(f"✅ PO identificada: {po_id}")
    
    # PASSO 2: Extrair dados do boleto (para obter o nome do arquivo)
    print("\n" + "="*60)
    print("🔍 PASSO 2: EXTRAIR DADOS DO BOLETO")
    print("="*60)
    
    boleto_info = extrair_dados_boleto(payload)
    boleto_file_path = boleto_info['boleto_file_path']
    vencimento = boleto_info['vencimento']
    
    # Extrai o nome do arquivo (sem o caminho)
    nome_arquivo_boleto = None
    if boleto_file_path:
        nome_arquivo_boleto = os.path.basename(boleto_file_path)
        print(f"📝 Nome do arquivo de boleto: '{nome_arquivo_boleto}'")
    
    print(f"\n📋 Dados do boleto extraídos:")
    print(f"   Arquivo: {boleto_file_path}")
    print(f"   Vencimento: {vencimento}")
    
    # PASSO 3: VERIFICAR SE A PO JÁ TEM BOLETO E DUE_DATE
    print("\n" + "="*60)
    print("🔍 PASSO 3: VERIFICAR SE PO JÁ TEM BOLETO E DUE_DATE")
    print("="*60)
    
    verificacao = verificar_boleto_e_due_date_na_po(po_id, nome_arquivo_boleto)
    
    # Cenário 1: PO já está completa (tem boleto E due_date)
    if verificacao['tem_boleto'] and verificacao['tem_due_date']:
        print("\n" + "="*60)
        print("✅ PO JÁ ESTÁ COMPLETA")
        print("="*60)
        print(f"   ✓ Boleto já anexado")
        print(f"   ✓ Due date já preenchido: {verificacao['due_date']}")
        print("\n⏭️ Nada a fazer - pulando processamento")
        print("="*60)
        
        # Completa a task e encerra
        print("\n✅ Completando task...")
        task.complete()
        print("✅ Task completada com sucesso!")
        print("\n" + "="*60)
        print("✅ Tasklet finalizado (PO já completa).")
        print("="*60)
        return
    
    # Mostra status e continua processamento
    print("\n" + "="*60)
    print("📊 STATUS DA PO")
    print("="*60)
    print(f"   {'✓' if verificacao['tem_boleto'] else '✗'} Boleto anexado")
    print(f"   {'✓' if verificacao['tem_due_date'] else '✗'} Due date preenchido")
    if verificacao['tem_due_date']:
        print(f"   Due date existente: {verificacao['due_date']}")
    print("\n📤 Prosseguindo com processamento...")
    
    # PASSO 3: Extrair dados do boleto
    print("\n" + "="*60)
    print("🔍 PASSO 3: EXTRAIR DADOS DO BOLETO")
    print("="*60)
    
    boleto_info = extrair_dados_boleto(payload)
    
    boleto_file_path = boleto_info['boleto_file_path']
    vencimento = boleto_info['vencimento']
    
    print(f"\n📋 Dados do boleto extraídos:")
    print(f"   Arquivo: {boleto_file_path}")
    print(f"   Vencimento: {vencimento}")
    
    # Verifica se tem pelo menos um dos dados
    if not boleto_file_path and not vencimento:
        erro_msg = "Nenhum dado de boleto encontrado no payload"
        razao = "O payload não contém 'boleto_filepath' nem 'vencimento' (ou campos similares)"
        
        print(f"\n{'='*60}")
        print(f"❌ ERRO: {erro_msg}")
        print(f"📋 RAZÃO: {razao}")
        print(f"💡 SOLUÇÃO: Verifique se o payload contém dados do boleto para atualizar a PO")
        print(f"{'='*60}\n")
        
        # Envia task de erro
        print("📤 Enviando task de erro...")
        send_task(
            "erro",
            payload={
                "tasklet": "Atualizar NetSuite com Boleto",
                "erro": erro_msg,
                "razao": razao,
                "tipo_erro": "dados_boleto_ausentes",
                "po_id": po_id,
                "payload_original": payload,
                "timestamp": datetime.now().isoformat()
            }
        )
        
        print("🔚 Encerrando tasklet")
        task.complete()
        return
    
    # PASSO 4: Atualização do due_date PRIMEIRO (antes de anexar arquivo)
    # Isso evita problemas de workflow lock após anexação
    due_date_atualizado = False
    if vencimento and not verificacao['tem_due_date']:
        print("\n" + "="*60)
        print("🔍 PASSO 4: ATUALIZAÇÃO DO DUE DATE (ANTES DO ANEXO)")
        print("="*60)
        
        if atualizar_due_date_po(po_id, vencimento):
            due_date_atualizado = True
            print("✅ Due date atualizado com sucesso!")
        else:
            erro_msg = "Falha ao atualizar due date"
            razao = f"Não foi possível atualizar o campo 'dueDate' da PO (ID: {po_id}) para '{vencimento}' após {MAX_RETRIES} tentativas com retry"
            
            print(f"\n{'='*60}")
            print(f"❌ ERRO: {erro_msg}")
            print(f"📋 RAZÃO: {razao}")
            print(f"💡 SOLUÇÃO: Verifique a conexão com o NetSuite e se a PO existe")
            print(f"💡 SOLUÇÃO: Verifique se o formato da data está correto (YYYY-MM-DD)")
            print(f"{'='*60}\n")
            
            # Envia task de erro
            print("📤 Enviando task de erro...")
            send_task(
                "erro",
                payload={
                    "tasklet": "Atualizar NetSuite com Boleto",
                    "erro": erro_msg,
                    "razao": razao,
                    "tipo_erro": "falha_atualizar_due_date",
                    "po_id": po_id,
                    "vencimento": vencimento,
                    "tentativas": MAX_RETRIES,
                    "payload_original": payload,
                    "timestamp": datetime.now().isoformat()
                }
            )
    elif vencimento and verificacao['tem_due_date']:
        print("\n⚠️ PO já tem due_date preenchido - pulando atualização")
        print(f"   Due date existente: {verificacao['due_date']}")
    else:
        print("\n⚠️ Data de vencimento não informada - pulando atualização de due_date")
    
    # PASSO 5: Upload e anexação do boleto (DEPOIS de atualizar due_date)
    arquivo_anexado = False
    if boleto_file_path and not verificacao['tem_boleto']:
        print("\n" + "="*60)
        print("🔍 PASSO 5: UPLOAD E ANEXAÇÃO DO BOLETO (APÓS ATUALIZAR DUE_DATE)")
        print("="*60)
        
        # Verifica se o arquivo existe
        if not os.path.exists(boleto_file_path):
            erro_msg = f"Arquivo de boleto não encontrado"
            razao = f"O arquivo '{boleto_file_path}' não existe no sistema de arquivos"
            
            print(f"\n{'='*60}")
            print(f"❌ ERRO: {erro_msg}")
            print(f"📋 RAZÃO: {razao}")
            print(f"💡 SOLUÇÃO: Verifique se o arquivo foi baixado corretamente ou se o caminho está correto")
            print(f"{'='*60}\n")
            
            # Envia task de erro
            print("📤 Enviando task de erro...")
            send_task(
                "erro",
                payload={
                    "tasklet": "Atualizar NetSuite com Boleto",
                    "erro": erro_msg,
                    "razao": razao,
                    "tipo_erro": "arquivo_nao_encontrado",
                    "po_id": po_id,
                    "boleto_file_path": boleto_file_path,
                    "payload_original": payload,
                    "timestamp": datetime.now().isoformat()
                }
            )
        else:
            # Upload do arquivo
            file_id = upload_file_to_netsuite(boleto_file_path, file_type="PDF")
            
            if file_id:
                # Anexa à PO
                if anexar_arquivo_ao_pedido(po_id, file_id, "Boleto"):
                    arquivo_anexado = True
                    print("✅ Boleto anexado à PO com sucesso!")
                    
                    # Aguarda o NetSuite processar o anexo antes de atualizar campos
                    print("⏳ Aguardando 10 segundos para o NetSuite processar o anexo...")
                    time.sleep(10)
                else:
                    erro_msg = "Falha ao anexar boleto à PO"
                    razao = f"Não foi possível anexar o arquivo (ID: {file_id}) à PO (ID: {po_id}) após {MAX_RETRIES} tentativas com retry"
                    
                    print(f"\n{'='*60}")
                    print(f"❌ ERRO: {erro_msg}")
                    print(f"📋 RAZÃO: {razao}")
                    print(f"💡 SOLUÇÃO: Verifique se o recurso 'soap' está habilitado na conexão NetSuite")
                    print(f"💡 SOLUÇÃO: Verifique se o PO ID e File ID existem no NetSuite")
                    print(f"{'='*60}\n")
                    
                    # Envia task de erro
                    print("📤 Enviando task de erro...")
                    send_task(
                        "erro",
                        payload={
                            "tasklet": "Atualizar NetSuite com Boleto",
                            "erro": erro_msg,
                            "razao": razao,
                            "tipo_erro": "falha_anexar_boleto",
                            "po_id": po_id,
                            "file_id": file_id,
                            "boleto_file_path": boleto_file_path,
                            "tentativas": MAX_RETRIES,
                            "payload_original": payload,
                            "timestamp": datetime.now().isoformat()
                        }
                    )
            else:
                erro_msg = "Falha no upload do boleto"
                razao = f"Não foi possível fazer upload do arquivo '{os.path.basename(boleto_file_path)}' para o NetSuite após {MAX_RETRIES} tentativas com retry"
                
                print(f"\n{'='*60}")
                print(f"❌ ERRO: {erro_msg}")
                print(f"📋 RAZÃO: {razao}")
                print(f"💡 SOLUÇÃO: Verifique a conexão com o NetSuite e se o arquivo não excede 10MB")
                print(f"{'='*60}\n")
                
                # Envia task de erro
                print("📤 Enviando task de erro...")
                send_task(
                    "erro",
                    payload={
                        "tasklet": "Atualizar NetSuite com Boleto",
                        "erro": erro_msg,
                        "razao": razao,
                        "tipo_erro": "falha_upload_boleto",
                        "po_id": po_id,
                        "boleto_file_path": boleto_file_path,
                        "tentativas": MAX_RETRIES,
                        "payload_original": payload,
                        "timestamp": datetime.now().isoformat()
                    }
                )
    elif boleto_file_path and verificacao['tem_boleto']:
        print("\n⚠️ PO já tem boleto anexado - pulando upload")
        print(f"   Arquivos encontrados: {len(verificacao['arquivos'])}")
    else:
        print("\n⚠️ Caminho do arquivo de boleto não informado - pulando upload")
    
    # RESUMO FINAL
    print("\n" + "="*60)
    print("📊 RESUMO DA OPERAÇÃO")
    print("="*60)
    print(f"✅ Purchase Order ID: {po_id}")
    print(f"📎 Boleto anexado: {'SIM' if arquivo_anexado else 'NÃO'}")
    print(f"📅 Due date atualizado: {'SIM' if due_date_atualizado else 'NÃO'}")
    
    if arquivo_anexado or due_date_atualizado:
        print("\n✅ PO atualizada com sucesso!")
    else:
        print("\n⚠️ Nenhuma atualização foi realizada")
    
    # Completa a task
    print("\n✅ Completando task...")
    task.complete()
    print("✅ Task completada com sucesso!")
    
    print("\n" + "="*60)
    print("✅ Tasklet finalizado com sucesso.")
    print("="*60)

main()

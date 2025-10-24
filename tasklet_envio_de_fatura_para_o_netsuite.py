"""Tasklet: Envio de Fatura para o NetSuite

FUNCIONALIDADE PRINCIPAL:
Este tasklet anexa uma fatura (invoice/documento não fiscal) a uma Purchase Order existente no NetSuite.

FLUXO DE EXECUÇÃO:
1. Recebe task 'nota_no_netsuite' do job "Esperar Nota no NetSuite para envio de invoice"
2. Identifica a PO usando o netsuite_id do payload
3. Faz upload do arquivo da fatura para o File Cabinet
4. Anexa a fatura à PO usando SOAP API

ORIGEM DOS DADOS:
- Job "Esperar Nota no NetSuite para envio de invoice" (task type: nota_no_netsuite)
- Payload contém:
  - netsuite_id: ID interno da Purchase Order no NetSuite
  - path: Caminho do arquivo da fatura a ser anexado

REQUISITOS DA CONEXÃO NETSUITE:
- fileCabinet: Para operações com arquivos
- soap: Para anexar arquivos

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
from typing import Dict, Any, Optional, Callable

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

def anexar_arquivo_ao_pedido(po_id: str, file_id: str, file_description: str = "Fatura") -> bool:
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
        print(f"💡 DICA: Verifique se o recurso 'soap' está habilitado na conexão NetSuite")
        print(f"💡 DICA: Verifique se o PO ID ({po_id}) e File ID ({file_id}) existem no NetSuite")
        return False

def extrair_dados_do_payload(payload: Dict[str, Any]) -> Dict[str, Any]:
    """
    Extrai dados necessários do payload
    
    Args:
        payload: Payload recebido da task
    
    Returns:
        Dict com:
            - netsuite_id: ID da Purchase Order no NetSuite
            - file_path: Caminho do arquivo da fatura
    """
    print("🔍 Extraindo dados do payload...")
    
    dados = {
        'netsuite_id': None,
        'file_path': None
    }
    
    # Extrai netsuite_id
    netsuite_id_fields = ['netsuite_id', 'po_id', 'purchase_order_id', 'order_id']
    for field in netsuite_id_fields:
        if field in payload and payload[field]:
            dados['netsuite_id'] = str(payload[field])
            print(f"✅ NetSuite ID encontrado no campo '{field}': {dados['netsuite_id']}")
            break
    
    # Extrai file_path
    file_path_fields = ['path', 'file_path', 'filepath', 'invoice_path', 'nota_path', 'pdf_path']
    for field in file_path_fields:
        if field in payload and payload[field]:
            dados['file_path'] = payload[field]
            print(f"✅ Caminho do arquivo encontrado no campo '{field}': {dados['file_path']}")
            break
    
    return dados

def main():
    print("🚀 Tasklet 'Envio de Fatura para o NetSuite' iniciado.")
    print("=" * 60)

    task = get_trigger_task()
    if not task:
        print("❌ Erro: Tasklet não foi disparado por um task.")
        return

    payload = task.payload
    print(f"📦 Payload recebido:")
    print(json.dumps(payload, indent=2, ensure_ascii=False))
    
    # PASSO 1: Extrair dados do payload
    print("\n" + "="*60)
    print("🔍 PASSO 1: EXTRAIR DADOS DO PAYLOAD")
    print("="*60)
    
    dados = extrair_dados_do_payload(payload)
    netsuite_id = dados['netsuite_id']
    file_path = dados['file_path']
    
    print(f"\n📋 Dados extraídos:")
    print(f"   NetSuite ID: {netsuite_id}")
    print(f"   Arquivo: {file_path}")
    
    # Validações
    if not netsuite_id:
        erro_msg = "NetSuite ID não encontrado no payload"
        razao = "O payload não contém 'netsuite_id' ou campos similares"
        
        print(f"\n{'='*60}")
        print(f"❌ ERRO: {erro_msg}")
        print(f"📋 RAZÃO: {razao}")
        print(f"💡 SOLUÇÃO: Verifique se o job está enviando o 'netsuite_id' no payload")
        print(f"{'='*60}\n")
        
        # Envia task de erro
        print("📤 Enviando task de erro...")
        send_task(
            "erro",
            payload={
                "tasklet": "Envio de Fatura para o NetSuite",
                "erro": erro_msg,
                "razao": razao,
                "tipo_erro": "netsuite_id_ausente",
                "payload_original": payload
            }
        )
        
        print("🔚 Encerrando tasklet")
        task.complete()
        exit(1)
        return
    
    if not file_path:
        erro_msg = "Caminho do arquivo não encontrado no payload"
        razao = "O payload não contém 'path' ou campos similares"
        
        print(f"\n{'='*60}")
        print(f"❌ ERRO: {erro_msg}")
        print(f"📋 RAZÃO: {razao}")
        print(f"💡 SOLUÇÃO: Verifique se o payload contém o caminho do arquivo da fatura")
        print(f"{'='*60}\n")
        
        # Envia task de erro
        print("📤 Enviando task de erro...")
        send_task(
            "erro",
            payload={
                "tasklet": "Envio de Fatura para o NetSuite",
                "erro": erro_msg,
                "razao": razao,
                "tipo_erro": "file_path_ausente",
                "netsuite_id": netsuite_id,
                "payload_original": payload,
            }
        )
        
        print("🔚 Encerrando tasklet")
        task.complete()
        exit(1)
        return
    
    # Verifica se o arquivo existe
    if not os.path.exists(file_path):
        erro_msg = f"Arquivo não encontrado"
        razao = f"O arquivo '{file_path}' não existe no sistema de arquivos"
        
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
                "tasklet": "Envio de Fatura para o NetSuite",
                "erro": erro_msg,
                "razao": razao,
                "tipo_erro": "arquivo_nao_encontrado",
                "netsuite_id": netsuite_id,
                "file_path": file_path,
                "payload_original": payload
            }
        )
        
        print("🔚 Encerrando tasklet")
        task.complete()
        exit(1)
        return
    
    # PASSO 2: Upload do arquivo para o NetSuite
    print("\n" + "="*60)
    print("🔍 PASSO 2: UPLOAD DO ARQUIVO PARA O NETSUITE")
    print("="*60)
    
    file_id = upload_file_to_netsuite(file_path, file_type="PDF")
    
    if not file_id:
        erro_msg = "Falha no upload da fatura"
        razao = f"Não foi possível fazer upload do arquivo '{os.path.basename(file_path)}' para o NetSuite após {MAX_RETRIES} tentativas com retry"
        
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
                "tasklet": "Envio de Fatura para o NetSuite",
                "erro": erro_msg,
                "razao": razao,
                "tipo_erro": "falha_upload_fatura",
                "netsuite_id": netsuite_id,
                "file_path": file_path,
                "tentativas": MAX_RETRIES,
                "payload_original": payload
            }
        )
        
        print("🔚 Encerrando tasklet")
        task.complete()
        exit(1)
        return
    
    # PASSO 3: Anexar arquivo à Purchase Order
    print("\n" + "="*60)
    print("🔍 PASSO 3: ANEXAR ARQUIVO À PURCHASE ORDER")
    print("="*60)
    
    if not anexar_arquivo_ao_pedido(netsuite_id, file_id, "Fatura"):
        erro_msg = "Falha ao anexar fatura à PO"
        razao = f"Não foi possível anexar o arquivo (ID: {file_id}) à PO (ID: {netsuite_id}) após {MAX_RETRIES} tentativas com retry"
        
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
                "tasklet": "Envio de Fatura para o NetSuite",
                "erro": erro_msg,
                "razao": razao,
                "tipo_erro": "falha_anexar_fatura",
                "netsuite_id": netsuite_id,
                "file_id": file_id,
                "file_path": file_path,
                "tentativas": MAX_RETRIES,
                "payload_original": payload
            }
        )
        
        print("🔚 Encerrando tasklet")
        task.complete()
        exit(1)
        return
    
    # RESUMO FINAL
    print("\n" + "="*60)
    print("📊 RESUMO DA OPERAÇÃO")
    print("="*60)
    print(f"Purchase Order ID: {netsuite_id}")
    print(f"Arquivo enviado: {os.path.basename(file_path)}")
    print(f"File ID no NetSuite: {file_id}")
    print(f"✅ Fatura anexada à PO com sucesso!")
    
    # Completa a task
    print("\nCompletando task...")
    task.complete()
    print("✅ Task completada com sucesso!")
    print("="*60)

main()

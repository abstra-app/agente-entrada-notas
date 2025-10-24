"""
Script para buscar arquivos anexados em ordens de compra do NetSuite
Baseado na informação de que os arquivos ficam em File Attachments / Communications → Files
"""

import os
from abstra.connectors import run_connection_action

def buscar_ordem_compra_com_arquivos():
    """
    Busca ordens de compra e tenta encontrar arquivos anexados
    """
    connection_name = os.getenv("NETSUITE_CONNECTION_NAME", "netsuite")
    
    print("🔍 Buscando ordens de compra recentes...")
    
    # Buscar ordens de compra
    try:
        response = run_connection_action(
            connection_name, 
            "get_purchase_order", 
            {"limit": 10}
        )
        
        if response.get("status") == "success":
            orders = response["data"]["items"]
            print(f"✅ Encontradas {len(orders)} ordens de compra")
            
            for order in orders:
                order_id = order["id"]
                print(f"\n📋 Verificando ordem {order_id}...")
                
                # Buscar detalhes completos da ordem
                order_details = run_connection_action(
                    connection_name,
                    "get_purchase_order_by_id",
                    {"id": int(order_id), "expandSubResources": True}
                )
                
                if order_details.get("status") == "success":
                    order_data = order_details["data"]
                    
                    # Verificar campos que podem conter arquivos
                    print(f"   📄 Ordem: {order_data.get('tranId', 'N/A')}")
                    print(f"   📅 Data: {order_data.get('tranDate', 'N/A')}")
                    print(f"   🏢 Fornecedor: {order_data.get('entity', {}).get('refName', 'N/A')}")
                    
                    # Verificar custbody18 (campo mais provável para arquivos)
                    custbody18 = order_data.get("custbody18", {})
                    if custbody18.get("totalResults", 0) > 0:
                        print(f"   📎 ARQUIVOS ENCONTRADOS em custbody18: {custbody18['totalResults']} arquivo(s)")
                        for item in custbody18.get("items", []):
                            print(f"      - {item}")
                    
                    # Verificar custbody_psg_ei_edoc_recipient
                    edoc_recipient = order_data.get("custbody_psg_ei_edoc_recipient", {})
                    if edoc_recipient.get("totalResults", 0) > 0:
                        print(f"   📎 ARQUIVOS ENCONTRADOS em edoc_recipient: {edoc_recipient['totalResults']} arquivo(s)")
                        for item in edoc_recipient.get("items", []):
                            print(f"      - {item}")
                    
                    # Verificar outros campos que podem ter links para arquivos
                    campos_com_links = []
                    for key, value in order_data.items():
                        if isinstance(value, dict) and "links" in value and value.get("totalResults", 0) > 0:
                            campos_com_links.append(key)
                    
                    if campos_com_links:
                        print(f"   🔗 Campos com possíveis arquivos: {', '.join(campos_com_links)}")
                    
                    # Tentar acessar arquivos através de SuiteQL (se disponível)
                    try:
                        files_query = run_connection_action(
                            connection_name,
                            "suiteql",
                            {
                                "query": f"SELECT id, name, filetype FROM file WHERE attachedto = {order_id}",
                                "limit": 10
                            }
                        )
                        
                        if files_query.get("status") == "success":
                            files = files_query.get("data", {}).get("items", [])
                            if files:
                                print(f"   📁 ARQUIVOS ANEXADOS ENCONTRADOS: {len(files)} arquivo(s)")
                                for file_info in files:
                                    print(f"      - ID: {file_info.get('id')}")
                                    print(f"        Nome: {file_info.get('name')}")
                                    print(f"        Tipo: {file_info.get('filetype')}")
                            else:
                                print("   📁 Nenhum arquivo anexado encontrado via SuiteQL")
                    except Exception as e:
                        print(f"   ⚠️ Erro ao buscar arquivos via SuiteQL: {e}")
                    
                    print("   " + "="*50)
                
        else:
            print(f"❌ Erro ao buscar ordens: {response}")
            
    except Exception as e:
        print(f"❌ Erro geral: {e}")

def buscar_arquivos_especificos_ordem(order_id):
    """
    Busca arquivos específicos de uma ordem de compra
    """
    connection_name = os.getenv("NETSUITE_CONNECTION_NAME", "netsuite")
    
    print(f"🔍 Buscando arquivos da ordem {order_id}...")
    
    try:
        # Tentar diferentes abordagens para encontrar arquivos
        
        # 1. Verificar campos custbody18 e edoc_recipient
        order_details = run_connection_action(
            connection_name,
            "get_purchase_order_by_id",
            {"id": int(order_id), "expandSubResources": True}
        )
        
        if order_details.get("status") == "success":
            order_data = order_details["data"]
            
            print(f"📋 Ordem: {order_data.get('tranId', 'N/A')}")
            print(f"📅 Data: {order_data.get('tranDate', 'N/A')}")
            
            # Imprimir TODOS os campos que têm estrutura de lista/arquivo
            print("\n📎 CAMPOS COM ESTRUTURA DE ARQUIVO:")
            for key, value in order_data.items():
                if isinstance(value, dict) and all(k in value for k in ["count", "hasMore", "items", "totalResults"]):
                    print(f"   {key}:")
                    print(f"      - Total: {value.get('totalResults', 0)}")
                    print(f"      - Items: {len(value.get('items', []))}")
                    if value.get('items'):
                        for i, item in enumerate(value['items']):
                            print(f"        [{i}]: {item}")
            
            # 2. Tentar SuiteQL para buscar arquivos anexados
            try:
                # Diferentes queries para tentar encontrar arquivos
                queries = [
                    f"SELECT id, name, filetype FROM file WHERE folder = {order_id}",
                    f"SELECT id, name, filetype FROM file WHERE attachedto = {order_id}",
                    f"SELECT * FROM file WHERE name LIKE '%{order_id}%'"
                ]
                
                for i, query in enumerate(queries):
                    print(f"\n🔍 Tentativa {i+1} - Query: {query}")
                    try:
                        files_result = run_connection_action(
                            connection_name,
                            "suiteql",
                            {"query": query, "limit": 10}
                        )
                        
                        if files_result.get("status") == "success":
                            files = files_result.get("data", {}).get("items", [])
                            if files:
                                print(f"   ✅ ARQUIVOS ENCONTRADOS: {len(files)}")
                                for file_info in files:
                                    print(f"      📄 {file_info}")
                                break
                            else:
                                print("   ❌ Nenhum arquivo encontrado")
                        else:
                            print(f"   ❌ Erro na query: {files_result.get('message', 'Erro desconhecido')}")
                    except Exception as e:
                        print(f"   ❌ Erro na query {i+1}: {e}")
                        
            except Exception as e:
                print(f"❌ Erro ao executar SuiteQL: {e}")
        
    except Exception as e:
        print(f"❌ Erro geral: {e}")

if __name__ == "__main__":
    print("🚀 INICIANDO BUSCA POR ARQUIVOS NO NETSUITE")
    print("="*60)
    
    # Buscar em várias ordens
    buscar_ordem_compra_com_arquivos()
    
    print("\n" + "="*60)
    print("🎯 BUSCA ESPECÍFICA NA ORDEM 74402")
    print("="*60)
    
    # Busca específica na ordem que já consultamos
    buscar_arquivos_especificos_ordem(74402)
    
    print("\n✅ BUSCA FINALIZADA")

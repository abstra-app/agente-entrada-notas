"""
Script para buscar arquivos de nota fiscal no NetSuite File Cabinet
Baseado na descoberta de que os arquivos ficam na pasta "-14" (File Cabinet)
"""

import os
from abstra.connectors import run_connection_action

def buscar_arquivos_nota_fiscal():
    """
    Busca arquivos de nota fiscal no File Cabinet do NetSuite
    """
    connection_name = "netsuite"
    
    print("🔍 Buscando arquivos de nota fiscal no NetSuite File Cabinet...")
    
    try:
        # Query para buscar arquivos de nota fiscal na pasta -14 (File Cabinet)
        query = """
        SELECT id, name, filetype, folder, description 
        FROM file 
        WHERE folder = '-14' 
        AND (name LIKE '%nota%' OR name LIKE '%invoice%' OR name LIKE '%nf%' OR name LIKE '%fiscal%')
        """
        
        print(f"📋 Executando query: {query}")
        
        result = run_connection_action(
            connection_name,
            "suiteql",
            {"query": query}
        )
        
        if result.get("status") == "success":
            files = result.get("data", {}).get("items", [])
            total = result.get("data", {}).get("totalResults", 0)
            
            print(f"✅ Encontrados {len(files)} arquivos (total: {total})")
            
            # Agrupar por tipo de arquivo
            tipos_arquivo = {}
            for file_info in files:
                filetype = file_info.get("filetype", "UNKNOWN")
                if filetype not in tipos_arquivo:
                    tipos_arquivo[filetype] = []
                tipos_arquivo[filetype].append(file_info)
            
            print(f"\n📊 TIPOS DE ARQUIVO ENCONTRADOS:")
            for tipo, arquivos in tipos_arquivo.items():
                print(f"   {tipo}: {len(arquivos)} arquivos")
            
            # Mostrar alguns exemplos de cada tipo
            print(f"\n📄 EXEMPLOS DE ARQUIVOS:")
            for tipo, arquivos in tipos_arquivo.items():
                print(f"\n   📁 {tipo} ({len(arquivos)} arquivos):")
                for i, arquivo in enumerate(arquivos[:5]):  # Mostrar apenas os primeiros 5
                    print(f"      {i+1}. ID: {arquivo.get('id')} - {arquivo.get('name')}")
                if len(arquivos) > 5:
                    print(f"      ... e mais {len(arquivos) - 5} arquivos")
            
            return files
            
        else:
            print(f"❌ Erro na consulta: {result}")
            return []
            
    except Exception as e:
        print(f"❌ Erro geral: {e}")
        return []

def buscar_arquivos_por_purchase_order(purchase_order_id):
    """
    Busca arquivos relacionados a uma ordem de compra específica
    """
    connection_name = "netsuite"
    
    print(f"🔍 Buscando arquivos relacionados à Purchase Order {purchase_order_id}...")
    
    try:
        # Query para buscar arquivos que mencionem o ID da purchase order
        query = f"""
        SELECT id, name, filetype, folder, description 
        FROM file 
        WHERE name LIKE '%{purchase_order_id}%' 
        OR name LIKE '%PO{purchase_order_id}%'
        OR name LIKE '%PO {purchase_order_id}%'
        """
        
        print(f"📋 Executando query: {query}")
        
        result = run_connection_action(
            connection_name,
            "suiteql",
            {"query": query}
        )
        
        if result.get("status") == "success":
            files = result.get("data", {}).get("items", [])
            
            print(f"✅ Encontrados {len(files)} arquivos relacionados à PO {purchase_order_id}")
            
            for i, arquivo in enumerate(files):
                print(f"   {i+1}. ID: {arquivo.get('id')}")
                print(f"      Nome: {arquivo.get('name')}")
                print(f"      Tipo: {arquivo.get('filetype')}")
                print(f"      Pasta: {arquivo.get('folder')}")
                print(f"      Descrição: {arquivo.get('description', 'N/A')}")
                print("      " + "="*50)
            
            return files
            
        else:
            print(f"❌ Erro na consulta: {result}")
            return []
            
    except Exception as e:
        print(f"❌ Erro geral: {e}")
        return []

def buscar_arquivos_por_fornecedor(vendor_name):
    """
    Busca arquivos relacionados a um fornecedor específico
    """
    connection_name = "netsuite"
    
    print(f"🔍 Buscando arquivos relacionados ao fornecedor '{vendor_name}'...")
    
    try:
        # Query para buscar arquivos que mencionem o nome do fornecedor
        query = f"""
        SELECT id, name, filetype, folder, description 
        FROM file 
        WHERE UPPER(name) LIKE UPPER('%{vendor_name}%')
        """
        
        print(f"📋 Executando query: {query}")
        
        result = run_connection_action(
            connection_name,
            "suiteql",
            {"query": query}
        )
        
        if result.get("status") == "success":
            files = result.get("data", {}).get("items", [])
            
            print(f"✅ Encontrados {len(files)} arquivos relacionados ao fornecedor '{vendor_name}'")
            
            for i, arquivo in enumerate(files[:10]):  # Mostrar apenas os primeiros 10
                print(f"   {i+1}. ID: {arquivo.get('id')}")
                print(f"      Nome: {arquivo.get('name')}")
                print(f"      Tipo: {arquivo.get('filetype')}")
                print(f"      Pasta: {arquivo.get('folder')}")
                print("      " + "-"*30)
            
            if len(files) > 10:
                print(f"   ... e mais {len(files) - 10} arquivos")
            
            return files
            
        else:
            print(f"❌ Erro na consulta: {result}")
            return []
            
    except Exception as e:
        print(f"❌ Erro geral: {e}")
        return []

def buscar_todas_pastas_com_arquivos():
    """
    Busca todas as pastas que contêm arquivos no NetSuite
    """
    connection_name = "netsuite"
    
    print("🔍 Buscando todas as pastas com arquivos...")
    
    try:
        query = """
        SELECT DISTINCT folder, COUNT(*) as total_files
        FROM file 
        GROUP BY folder
        ORDER BY total_files DESC
        """
        
        result = run_connection_action(
            connection_name,
            "suiteql",
            {"query": query}
        )
        
        if result.get("status") == "success":
            folders = result.get("data", {}).get("items", [])
            
            print(f"✅ Encontradas {len(folders)} pastas com arquivos:")
            
            for i, folder_info in enumerate(folders[:20]):  # Mostrar apenas as primeiras 20
                folder_id = folder_info.get("folder")
                total_files = folder_info.get("total_files")
                print(f"   {i+1}. Pasta ID: {folder_id} - {total_files} arquivos")
            
            return folders
            
        else:
            print(f"❌ Erro na consulta: {result}")
            return []
            
    except Exception as e:
        print(f"❌ Erro geral: {e}")
        return []

if __name__ == "__main__":
    print("🚀 INICIANDO BUSCA DE ARQUIVOS NO NETSUITE FILE CABINET")
    print("="*70)
    
    # 1. Buscar arquivos de nota fiscal
    print("\n1️⃣ BUSCANDO ARQUIVOS DE NOTA FISCAL")
    print("-"*50)
    arquivos_nf = buscar_arquivos_nota_fiscal()
    
    # 2. Buscar arquivos relacionados a uma PO específica
    print("\n2️⃣ BUSCANDO ARQUIVOS DA PURCHASE ORDER 74402")
    print("-"*50)
    arquivos_po = buscar_arquivos_por_purchase_order("74402")
    
    # 3. Buscar arquivos de um fornecedor específico
    print("\n3️⃣ BUSCANDO ARQUIVOS DO FORNECEDOR 'SUPERARE'")
    print("-"*50)
    arquivos_fornecedor = buscar_arquivos_por_fornecedor("SUPERARE")
    
    # 4. Listar todas as pastas
    print("\n4️⃣ LISTANDO TODAS AS PASTAS COM ARQUIVOS")
    print("-"*50)
    todas_pastas = buscar_todas_pastas_com_arquivos()
    
    print("\n✅ BUSCA FINALIZADA")
    print("="*70)
    
    # Resumo
    print(f"\n📊 RESUMO:")
    print(f"   • Arquivos de nota fiscal encontrados: {len(arquivos_nf) if arquivos_nf else 0}")
    print(f"   • Arquivos da PO 74402: {len(arquivos_po) if arquivos_po else 0}")
    print(f"   • Arquivos do fornecedor SUPERARE: {len(arquivos_fornecedor) if arquivos_fornecedor else 0}")
    print(f"   • Total de pastas com arquivos: {len(todas_pastas) if todas_pastas else 0}")
    
    print(f"\n💡 CONCLUSÃO:")
    print(f"   Os arquivos de nota fiscal no NetSuite ficam armazenados no File Cabinet,")
    print(f"   principalmente na pasta com ID '-14'. Para acessar os arquivos anexados")
    print(f"   a uma Purchase Order específica, você pode:")
    print(f"   1. Buscar por arquivos que contenham o ID da PO no nome")
    print(f"   2. Buscar por arquivos que contenham o nome do fornecedor")
    print(f"   3. Usar SuiteQL para consultar a tabela 'file' com filtros específicos")

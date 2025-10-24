import os
import re
from datetime import datetime, timedelta
from abstra.tasks import get_tasks, send_task
from abstra.connectors import run_connection_action
from abstra.tables import select, insert, update, delete

NETSUITE_CONNECTION_NAME = os.getenv("NETSUITE_CONNECTION_NAME", "netsuite")
CONTROL_TABLE_NAME = "boletos_processados"
MAX_ATTEMPTS = 10
DATE_RANGE_DAYS = 5

def formatar_cnpj(cnpj: str) -> str:
    if not cnpj:
        return ""
    cnpj_numeros = re.sub(r'\D', '', str(cnpj))
    if len(cnpj_numeros) != 14:
        print(f"⚠️ CNPJ com formato inesperado: {cnpj}")
        return cnpj
    return f"{cnpj_numeros[:2]}.{cnpj_numeros[2:5]}.{cnpj_numeros[5:8]}/{cnpj_numeros[8:12]}-{cnpj_numeros[12:14]}"

def buscar_pos_no_netsuite(cnpj_prestador_formatado: str, valor_float: float, data_boleto: str = None):
    """
    Busca POs no NetSuite que correspondam ao CNPJ, data e valor do boleto.
    Retorna apenas as POs cujo valor total bate com o valor do boleto.
    """
    print(f"   - Buscando PO no NetSuite para CNPJ {cnpj_prestador_formatado}...")
    
    # Primeira query: buscar POs candidatas por CNPJ e data
    suiteql_query = f"""
        SELECT id, tranid, trandate, totalaftertaxes, status
        FROM transaction
        WHERE type = 'PurchOrd'
        AND custbody_brl_tran_t_vendor_fed_tx_reg = '{cnpj_prestador_formatado}'
        AND status NOT IN ('PurchOrd:E', 'PurchOrd:F')
    """

    if data_boleto:
        print(f"   - Filtrando pela data do boleto: {data_boleto}")
        suiteql_query += f" AND trandate = TO_DATE('{data_boleto}', 'YYYY-MM-DD')"
    else:
        print(f"   - Nenhuma data de boleto fornecida. Filtrando pelos últimos {DATE_RANGE_DAYS} dias.")
        suiteql_query += f" AND trandate >= SYSDATE - {DATE_RANGE_DAYS}"

    action_params = {"query": suiteql_query}
    try:
        result = run_connection_action(NETSUITE_CONNECTION_NAME, "query", action_params)
        items = result.get('items', []) if isinstance(result, dict) else result
        
        if not items:
            print("   - Nenhuma PO encontrada para os critérios de CNPJ e data.")
            return []
        
        print(f"   - Encontradas {len(items)} POs candidatas. Verificando valores no NetSuite...")
        
        pos_compatíveis = []
        
        # Para cada PO candidata, buscar os detalhes completos e verificar o valor
        for item in items:
            po_id = item.get('id')
            po_tranid = item.get('tranid', 'N/A')
            
            print(f"   - Verificando PO ID: {po_id} (TranID: {po_tranid})...")
            
            # Buscar detalhes completos da PO no NetSuite
            try:
                po_details_query = f"""
                    SELECT 
                        id, 
                        tranid, 
                        trandate, 
                        totalaftertaxes,
                        foreigntotal,
                        status
                    FROM transaction
                    WHERE id = {po_id}
                """
                
                po_details_result = run_connection_action(
                    NETSUITE_CONNECTION_NAME, 
                    "query", 
                    {"query": po_details_query}
                )
                
                po_details_items = po_details_result.get('items', []) if isinstance(po_details_result, dict) else po_details_result
                
                if not po_details_items:
                    print(f"      ⚠️ Não foi possível obter detalhes da PO {po_id}")
                    continue
                
                po_detail = po_details_items[0]
                
                # Tentar obter o valor total da PO de diferentes campos possíveis
                po_total = (
                    po_detail.get('totalaftertaxes') or 
                    po_detail.get('foreigntotal') or 
                    0.0
                )
                
                po_total_float = float(po_total)
                diferenca = abs(abs(po_total_float) - abs(valor_float))
                
                print(f"      - Valor da PO no NetSuite: R$ {po_total_float:.2f}")
                print(f"      - Valor do boleto: R$ {valor_float:.2f}")
                print(f"      - Diferença: R$ {diferenca:.2f}")
                
                # Verifica se os valores batem (tolerância de R$ 0.01)
                if diferenca < 0.01:
                    print(f"      ✅ PO compatível! Valores batem.")
                    pos_compatíveis.append(po_id)
                else:
                    print(f"      ❌ Valores não batem. PO descartada.")
                    
            except Exception as e:
                print(f"      ❌ Erro ao buscar detalhes da PO {po_id}: {e}")
                continue
        
        if not pos_compatíveis:
            print("   - Nenhuma PO com valor compatível foi encontrada.")
        else:
            print(f"   - Total de POs compatíveis encontradas: {len(pos_compatíveis)}")
            
        return pos_compatíveis
        
    except Exception as e:
        print(f"   - ❌ Erro ao executar a query no NetSuite: {e}")
        return []

def verificar_nota_processada(identificador_processo: str, valor_float: float):
    """
    Busca notas processadas e verifica se o valor bate.
    Retorna apenas os IDs das notas cujo valor é compatível.
    """
    print(f"   - Verificando se nota com identificador '{identificador_processo}' foi processada...")
    try:
        records = select("notas_processadas", where={"identificador_processo": identificador_processo})
        
        if not records:
            print(f"   - ❌ Nota não encontrada na tabela 'notas_processadas'.")
            return []
        
        print(f"   - Encontradas {len(records)} nota(s) processada(s). Verificando valores...")
        
        netsuite_ids_compativeis = []
        
        for rec in records:
            netsuite_id = rec.get('netsuite_id')
            if not netsuite_id:
                continue
            
            # Buscar detalhes da PO no NetSuite para verificar o valor
            try:
                po_details_query = f"""
                    SELECT 
                        id, 
                        tranid,
                        totalaftertaxes,
                        foreigntotal
                    FROM transaction
                    WHERE id = {netsuite_id}
                """
                
                po_details_result = run_connection_action(
                    NETSUITE_CONNECTION_NAME, 
                    "query", 
                    {"query": po_details_query}
                )
                
                po_details_items = po_details_result.get('items', []) if isinstance(po_details_result, dict) else po_details_result
                
                if not po_details_items:
                    print(f"      ⚠️ Não foi possível obter detalhes da PO {netsuite_id}")
                    continue
                
                po_detail = po_details_items[0]
                
                po_total = (
                    po_detail.get('totalaftertaxes') or 
                    po_detail.get('foreigntotal') or 
                    0.0
                )
                
                po_total_float = float(po_total)
                diferenca = abs(abs(po_total_float) - abs(valor_float))
                
                print(f"      - PO ID {netsuite_id}: Valor R$ {po_total_float:.2f} vs Boleto R$ {valor_float:.2f}")
                
                if diferenca < 0.01:
                    print(f"      ✅ Valores batem!")
                    netsuite_ids_compativeis.append(netsuite_id)
                else:
                    print(f"      ❌ Valores não batem (diferença: R$ {diferenca:.2f})")
                    
            except Exception as e:
                print(f"      ❌ Erro ao verificar PO {netsuite_id}: {e}")
                continue
        
        if netsuite_ids_compativeis:
            print(f"   - ✅ {len(netsuite_ids_compativeis)} PO(s) compatível(is) encontrada(s)!")
            return netsuite_ids_compativeis
        else:
            print(f"   - ❌ Nenhuma PO com valor compatível encontrada.")
            return []
            
    except Exception as e:
        print(f"   - ⚠️ Erro ao consultar tabela 'notas_processadas': {e}")
        return []

def gerenciar_tentativas(identificador_processo: str, payload_original: dict):
    print("   - Gerenciando contador de tentativas...")
    try:
        records = select(CONTROL_TABLE_NAME, where={"identificador_processo": identificador_processo})
        if records:
            record = records[0]
            novo_contador = record.get('contador', 0) + 1
            print(f"   - Tentativa {novo_contador}/{MAX_ATTEMPTS} para o processo '{identificador_processo}'.")
            update(
                CONTROL_TABLE_NAME,
                {'contador': novo_contador},
                where={"identificador_processo": identificador_processo}
            )
            if novo_contador > MAX_ATTEMPTS + 1:
                print(f"   - Contador maior que {MAX_ATTEMPTS + 1}. Não fará mais nada para este processo.")
                return "ignorar"
            if novo_contador == MAX_ATTEMPTS:
                print(f"   - 🚨 Limite de {MAX_ATTEMPTS} tentativas atingido! Enviando alerta.")
                send_task(type="alerta", payload=payload_original)
                print("   - Tarefa do tipo 'alerta' enviada.")
                delete(CONTROL_TABLE_NAME, where={"identificador_processo": identificador_processo})
                print("   - Registro de controle removido.")
                return "alerta"
        else:
            print(f"   - Primeira tentativa para o processo '{identificador_processo}'. Criando registro.")
            insert(CONTROL_TABLE_NAME, {
                "identificador_processo": identificador_processo,
                "contador": 1,
            })
        return "pendente"
    except Exception as e:
        print(f"   - ❌ Erro ao acessar a tabela de controle '{CONTROL_TABLE_NAME}': {e}")
        return "pendente"

def main():
    print(f"🚀 Job 'Esperar Nota no NetSuite' iniciado em {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}.")
    tasks = get_tasks()
    print(f"📄 Encontradas {len(tasks)} tarefas pendentes para verificação.")
    if not tasks:
        print("✅ Nenhuma tarefa para processar. Finalizando execução.")
        return
    for task in tasks:
        payload = task.payload
        identificador = payload.get("identificador_processo")
        cnpj = payload.get("cnpj_prestador")
        dados_boleto = payload.get("dados_boleto", {})
        valor_str = dados_boleto.get("cost")
        
        # Tenta extrair a data de emissão do boleto do payload
        data_boleto_str = dados_boleto.get("issue_date")

        if not all([identificador, cnpj, valor_str]):
            print(f"⚠️ Tarefa {task.id} com dados essenciais ausentes (identificador, cnpj ou valor). Pulando.")
            continue
        
        print(f"\n🔄 Processando tarefa {task.id} (Processo: '{identificador}')...")
        valor_float = float(valor_str) 
        print(f"   - Valor do boleto: R$ {valor_float:.2f}")
        if data_boleto_str:
            print(f"   - Data do boleto: {data_boleto_str}")

        cnpj_formatado = formatar_cnpj(cnpj)
        
        # Busca POs no NetSuite verificando o valor de cada uma
        pos_encontradas = buscar_pos_no_netsuite(cnpj_formatado, valor_float, data_boleto_str)
        
        if not pos_encontradas:
            print("   - Tentando buscar na tabela de notas processadas como fallback...")
            pos_encontradas = verificar_nota_processada(identificador, valor_float)
            if pos_encontradas:
                print(f"   - ✅ PO encontrada via tabela de notas processadas com valor compatível!")
        
        if pos_encontradas:
            print(f"✅ PO(s) encontrada(s) no NetSuite com valor compatível! IDs: {pos_encontradas}")
            for po_id in pos_encontradas:
                payload_envio = payload.copy()
                payload_envio["id_po"] = po_id
                send_task(type="po_encontrada", payload=payload_envio)
                print(f"   - Tarefa 'po_encontrada' enviada para PO ID: {po_id}")
            delete(CONTROL_TABLE_NAME, {"identificador_processo": identificador})
            print("   - Registro de controle removido da tabela.")
            task.complete()
            print("   - Tarefa original marcada como concluída.")
        else:
            print("❌ Nenhuma PO compatível encontrada nesta verificação.")
            resultado = gerenciar_tentativas(identificador, payload)
            if resultado == "alerta":
                task.complete()
                print("   - Tarefa original marcada como concluída após envio de alerta.")
            elif resultado == "ignorar":
                print("   - Contador excedeu o limite. Não fará mais nada para esta tarefa.")
                task.complete()
            else:
                print("   - Contador de tentativas atualizado. A tarefa permanecerá pendente.")
    print("\n🏁 Job 'Esperar Nota no NetSuite' finalizado.")

main()

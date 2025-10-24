# Job: Esperar Nota no NetSuite para Envio de Invoice
#
# FUNCIONALIDADE PRINCIPAL:
# Este job é executado periodicamente para verificar se uma nota fiscal (Invoice/Fatura)
# correspondente a um processo já foi processada e está disponível no NetSuite.
#
# FLUXO DE EXECUÇÃO PARA CADA TAREFA PENDENTE:
# 1. Extrai identificador_processo, cnpj_prestador e valor_total do payload da tarefa.
# 2. Busca no NetSuite por Purchase Orders (PO) que correspondam aos critérios:
#    - CNPJ do prestador
#    - Valor total compatível
#    - Data da transação nos últimos X dias
#
# 3. SE ENCONTRAR PO(s) NO NETSUITE:
#    a. Envia uma nova tarefa do tipo "nota_no_netsuite" com o netsuite_id para cada PO encontrada.
#    b. Remove o registro de controle da tabela.
#    c. Marca a tarefa original como concluída.
#
# 4. SE NÃO ENCONTRAR NO NETSUITE:
#    a. Tenta buscar na tabela 'notas_processadas' pelo identificador_processo (fallback).
#    b. Se encontrar na tabela, envia tarefa "nota_no_netsuite" e completa.
#    c. Se não encontrar em nenhum lugar, gerencia o contador de tentativas:
#       - Se for a primeira vez, cria um registro com contador = 1.
#       - Se já existir, incrementa o contador em +1.
#       - Se o contador atingir MAX_ATTEMPTS, envia uma tarefa do tipo "nota_nao_encontrada".
#       - Se o contador for <= MAX_ATTEMPTS, a tarefa permanece pendente.

import os
import re
from datetime import datetime
from abstra.tasks import get_tasks, send_task
from abstra.tables import select, insert, update, delete
from abstra.connectors import run_connection_action

# --- Constantes de Configuração ---
# Nome da conexão NetSuite
NETSUITE_CONNECTION_NAME = os.getenv("NETSUITE_CONNECTION_NAME", "netsuite")

# Nome da tabela que verifica se a nota/invoice foi processado
NOTAS_TABLE_NAME = "notas_processadas"

# Nome da tabela que armazena o contador de tentativas
CONTROL_TABLE_NAME = "invoices_processadas"

# Número máximo de verificações antes de enviar um alerta
MAX_ATTEMPTS = 10

# Número de dias para buscar transações no NetSuite
DATE_RANGE_DAYS = 5


def formatar_cnpj(cnpj: str) -> str:
    """
    Formata CNPJ para o padrão XX.XXX.XXX/XXXX-XX
    """
    if not cnpj:
        return ""
    
    cnpj_numeros = re.sub(r'\D', '', str(cnpj))
    
    if len(cnpj_numeros) != 14:
        print(f"⚠️ CNPJ com formato inesperado: {cnpj}")
        return cnpj
    
    return f"{cnpj_numeros[:2]}.{cnpj_numeros[2:5]}.{cnpj_numeros[5:8]}/{cnpj_numeros[8:12]}-{cnpj_numeros[12:14]}"


def buscar_pos_no_netsuite(cnpj_prestador_formatado: str, valor_float: float) -> list:
    """
    Busca Purchase Orders no NetSuite que correspondam ao CNPJ e valor fornecidos.
    
    Retorna uma lista de IDs de POs compatíveis.
    """
    print(f"   - Buscando PO no NetSuite para CNPJ {cnpj_prestador_formatado}...")
    
    suiteql_query = f"""
        SELECT id, tranid, trandate, totalaftertaxes, status
        FROM transaction
        WHERE type = 'PurchOrd'
        AND custbody_brl_tran_t_vendor_fed_tx_reg = '{cnpj_prestador_formatado}'
        AND trandate >= SYSDATE - {DATE_RANGE_DAYS}
        AND status NOT IN ('PurchOrd:E', 'PurchOrd:F')
    """
    
    action_params = {"query": suiteql_query}
    
    try:
        result = run_connection_action(NETSUITE_CONNECTION_NAME, "query", action_params)
        items = result.get('items', []) if isinstance(result, dict) else result
        
        if not items:
            print("   - Nenhuma PO encontrada para este CNPJ no período recente.")
            return []
        
        print(f"   - Encontradas {len(items)} POs para o CNPJ. Verificando valor...")
        
        pos_compatíveis = []
        for item in items:
            po_total = item.get('totalaftertaxes', item.get('basetotalaftertaxes', item.get('foreigntotal', item.get('subtotal', item.get('total', item.get('amount', 0.0))))))
            
            # Compara valores com tolerância de 1 centavo
            if abs(abs(float(po_total)) - abs(valor_float)) < 0.01:
                po_id = item.get('id')
                print(f"   - PO compatível encontrada! ID: {po_id}, Valor: {po_total}")
                pos_compatíveis.append(po_id)
        
        if not pos_compatíveis:
            print("   - Nenhuma das POs encontradas possui o valor compatível.")
        
        return pos_compatíveis
        
    except Exception as e:
        print(f"   - ❌ Erro ao executar a query no NetSuite: {e}")
        return []


def verificar_nota_processada(identificador_processo: str) -> list:
    """
    Verifica se existe um registro na tabela 'notas_processadas' 
    com o identificador_processo fornecido (fallback).
    
    Retorna uma lista de IDs do NetSuite encontrados.
    """
    print(f"   - Verificando se nota com identificador '{identificador_processo}' foi processada...")
    try:
        records = select(NOTAS_TABLE_NAME, where={"identificador_processo": identificador_processo})
        
        if records:
            netsuite_id = records[0].get('netsuite_id')
            print(f"   - ✅ Nota encontrada na tabela '{NOTAS_TABLE_NAME}'!")
            print(f"   - NetSuite ID: {netsuite_id}")
            return [netsuite_id] if netsuite_id else []
        else:
            print(f"   - ❌ Nota não encontrada na tabela '{NOTAS_TABLE_NAME}'.")
            return []
            
    except Exception as e:
        print(f"   - ⚠️ Erro ao consultar tabela '{NOTAS_TABLE_NAME}': {e}")
        return []


def gerenciar_tentativas(identificador_processo: str, payload_original: dict) -> str:
    """
    Atualiza a tabela de controle de tentativas.
    
    Retorna:
    - "alerta": se o limite foi atingido e o alerta foi enviado
    - "ignorar": se o contador já ultrapassou o limite + 1
    - "pendente": se ainda está dentro do limite
    """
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
                send_task(type="nota_nao_encontrada", payload=payload_original)
                print("   - Tarefa do tipo 'nota_nao_encontrada' enviada.")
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
    """
    Função principal que orquestra a execução do job.
    """
    print(f"🚀 Job 'Esperar Nota no NetSuite para Invoice' iniciado em {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}.")
    tasks = get_tasks()
    print(f"📄 Encontradas {len(tasks)} tarefas pendentes para verificação.")
    
    if not tasks:
        print("✅ Nenhuma tarefa para processar. Finalizando execução.")
        return
    
    for task in tasks:
        payload = task.payload
        identificador = payload.get("identificador_processo")
        cnpj = payload.get("cnpj_prestador")
        valor_str = payload.get("valor_total")
        
        if not all([identificador, cnpj, valor_str]):
            print(f"⚠️ Tarefa {task.id} com dados essenciais ausentes (identificador, cnpj ou valor). Pulando.")
            continue
        
        print(f"\n🔄 Processando tarefa {task.id} (Processo: '{identificador}')...")
        
        # Converter valor para float
        try:
            valor_float = float(valor_str)
            print(f"   - Valor da invoice: R$ {valor_float:.2f}")
        except (ValueError, TypeError):
            print(f"⚠️ Erro ao converter valor '{valor_str}' para float. Pulando tarefa.")
            continue
        
        # Formatar CNPJ
        cnpj_formatado = formatar_cnpj(cnpj)
        
        # Buscar POs no NetSuite
        pos_encontradas = buscar_pos_no_netsuite(cnpj_formatado, valor_float)
        
        if not pos_encontradas:
            print("   - Tentando buscar na tabela de notas processadas como fallback...")
            pos_encontradas = verificar_nota_processada(identificador)
            
            if pos_encontradas:
                print(f"   - ✅ PO encontrada via tabela de notas processadas! ID(s): {pos_encontradas}")
                print(f"   - ⚠️ Nota: O valor pode estar diferente, mas o identificador_processo corresponde.")
        
        if pos_encontradas:
            print(f"✅ PO(s) encontrada(s) no NetSuite! IDs: {pos_encontradas}")
            
            for po_id in pos_encontradas:
                payload_envio = payload.copy()
                payload_envio["netsuite_id"] = po_id
                send_task(type="nota_no_netsuite", payload=payload_envio)
                print(f"   - Tarefa 'nota_no_netsuite' enviada para PO ID: {po_id}")
            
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
    
    print("\n🏁 Job 'Esperar Nota no NetSuite para Invoice' finalizado.")


# Ponto de entrada para a execução do job
main()

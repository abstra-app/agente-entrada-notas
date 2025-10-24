from abstra.tasks import get_trigger_task, send_task
from abstra.connectors import run_connection_action

print("📢 Tasklet de notificação via Slack iniciado...")

def enviar_notificacao_slack(mensagem, canal="#geral"):
    """
    Envia uma notificação para o Slack usando o connector
    
    Args:
        mensagem (str): Mensagem a ser enviada
        canal (str): Canal do Slack onde enviar a mensagem
    
    Returns:
        dict: Resposta da API do Slack
    """
    try:
        print(f"📤 Enviando mensagem para o canal {canal}: {mensagem}")
        
        # Executa a ação de enviar mensagem no Slack
        resultado = run_connection_action(
            connection_name="slack",
            action="send_message",
            payload={
                "channel": canal,
                "text": mensagem
            }
        )
        
        print(f"✅ Mensagem enviada com sucesso: {resultado}")
        return resultado
        
    except Exception as e:
        print(f"❌ Erro ao enviar mensagem para o Slack: {str(e)}")
        raise e

# Execução principal do tasklet
task = get_trigger_task()
payload = task.payload

print(f"📋 Payload recebido: {payload}")

# Extrai informações do payload
mensagem = payload.get("mensagem", "")
canal = payload.get("canal", "#geral")
link = payload.get("link", "")
tipo = payload.get("tipo", "")

# Constrói a mensagem baseada no tipo de notificação
if not mensagem:
    if link and tipo:
        mensagem = f"🔗 Novo link classificado como '{tipo}': {link}"
    elif link:
        mensagem = f"🔗 Novo link recebido: {link}"
    else:
        mensagem = "📬 Nova notificação do sistema de processamento de emails"

print(f"💬 Mensagem a ser enviada: {mensagem}")
print(f"📍 Canal de destino: {canal}")

# Envia a notificação para o Slack
try:
    resultado_slack = enviar_notificacao_slack(mensagem, canal)
    
    # Marca a task como completa
    task.complete()
    
    # Opcionalmente, envia uma task de confirmação
    send_task("notificacao_enviada", {
        "status": "sucesso",
        "mensagem": mensagem,
        "canal": canal,
        "resultado_slack": resultado_slack
    })
    
    print("🏁 Tasklet de notificação via Slack concluído com sucesso.")
    
except Exception as e:
    print(f"❌ Erro durante a execução: {str(e)}")
    
    # Marca a task como completa mesmo em caso de erro
    task.complete()
    
    # Envia uma task de erro
    send_task("notificacao_erro", {
        "status": "erro",
        "mensagem": str(e),
        "payload_original": payload
    })
    
    print("🏁 Tasklet finalizado com erro.")
from abstra.tasks import get_trigger_task
from abstra.connectors import run_connection_action

print("📢 Tasklet de notificação via Slack iniciado...")

def enviar_notificacao_slack(mensagem, canal="#abstra-nf"):
    """
    Envia uma notificação para o Slack usando a action connection
    
    Args:
        mensagem (str): Mensagem a ser enviada
        canal (str): Canal do Slack onde enviar a mensagem
    
    Returns:
        dict: Resposta da API do Slack
    """
    try:
        print(f"📤 Enviando mensagem para o canal {canal}: {mensagem}")
        
        # Envia a mensagem usando a action connection
        response = run_connection_action(
            "slack",
            "chat_post_message",
            {
                "channel": canal,
                "text": mensagem
            }
        )
        
        print(f"✅ Mensagem enviada com sucesso!")
        print(f"📊 Resposta: {response}")
        
        return response
        
    except Exception as e:
        print(f"❌ Erro ao enviar mensagem para o Slack: {str(e)}")
        raise e


# Execução principal do tasklet
task = get_trigger_task()
payload = task.payload

print(f"📋 Payload recebido: {payload}")

# Extrai informações do payload
canal = "#abstra-nf"
email_subject = payload.get("email_subject")
msg_erro = payload.get("msg_erro")

mensagem_final = (
f"""*ATENÇÃO:*\n\n
    Erro ao processar links no email {email_subject}. \n
    Mensagem de erro: {msg_erro}
    """
)

print(f"💬 Mensagem final: {mensagem_final}")
print(f"📍 Canal de destino: {canal}")

# Envia a notificação para o Slack
resultado_slack = enviar_notificacao_slack(mensagem_final, canal)
    
# Marca a task como completa
task.complete()

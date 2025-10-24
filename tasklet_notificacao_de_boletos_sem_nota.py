from abstra.tasks import get_trigger_task, send_task
from abstra.connectors import run_connection_action

print("📢 Tasklet de notificação via Slack iniciado...")

def enviar_notificacao_slack(mensagem, canal="#abstra-nf"):
    """
    Envia uma notificação para o Slack usando connection action
    
    Args:
        mensagem (str): Mensagem a ser enviada
        canal (str): Canal do Slack onde enviar a mensagem
    
    Returns:
        dict: Resposta da API do Slack
    """
    try:
        print(f"📤 Enviando mensagem para o canal {canal}: {mensagem}")
        
        # Envia a mensagem usando o connection action
        response = run_connection_action(
            "slack",
            "chat_post_message",
            {
                "channel": canal,
                "text": mensagem
            }
        )
        
        print(f"✅ Mensagem enviada com sucesso!")
        print(f"📊 Detalhes da resposta: {response}")
        
        return response
        
    except Exception as e:
        print(f"❌ Erro ao enviar mensagem para o Slack: {str(e)}")
        raise e

# Execução principal do tasklet
task = get_trigger_task()
payload = task.payload

print(f"📋 Payload recebido: {payload}")

# Extrai informações do payload de forma segura
canal = "#abstra-nf"
tipo = payload.get("tipo", "desconhecido")
email_subject = payload.get("email_subject", "Sem assunto")

# Acessa dados do boleto de forma segura
dados_boleto = payload.get("dados_boleto", {})
dados_completos = dados_boleto.get("dados_completos", {})

# Extrai informações do fornecedor e vencimento
fornecedor = dados_completos.get("beneficiario", "Fornecedor não identificado")
vencimento = dados_completos.get("vencimento") or dados_boleto.get("due_date", "Data não informada")

# Extrai o caminho do arquivo (path ou boleto_filepath)
path_arquivo = payload.get("path") or dados_boleto.get("boleto_filepath", "Caminho não disponível")

# Extrai informações adicionais úteis
cnpj_prestador = payload.get("cnpj_prestador", "CNPJ não informado")
valor = dados_completos.get("valor", dados_boleto.get("cost", "Valor não informado"))
numero_documento = dados_completos.get("numero_documento", "N/A")

print(f"📊 Informações extraídas:")
print(f"   - Fornecedor: {fornecedor}")
print(f"   - Vencimento: {vencimento}")
print(f"   - Valor: {valor}")
print(f"   - Documento: {numero_documento}")
print(f"   - CNPJ Prestador: {cnpj_prestador}")

mensagem_final = (
    f"""*⚠️ ATENÇÃO: Boleto não adicionado no NetSuite*\n\n"""
    f"📧 *Email:* {email_subject}\n"
    f"🏢 *Fornecedor:* {fornecedor}\n"
    f"📅 *Vencimento:* {vencimento}\n"
    f"💰 *Valor:* R$ {valor}\n"
    f"📄 *Documento:* {numero_documento}\n"
    f"🆔 *CNPJ:* {cnpj_prestador}\n"
    f"📎 *Arquivo:* {path_arquivo}"
)

print(f"💬 Mensagem final: {mensagem_final}")
print(f"📍 Canal de destino: {canal}")

# Envia a notificação para o Slack
try:
    resultado_slack = enviar_notificacao_slack(mensagem_final, canal)
    
    # Marca a task como completa
    task.complete()
    
    # Envia uma task de confirmação
    send_task("notificacao_enviada", {
        "status": "sucesso",
        "mensagem": mensagem_final,
        "canal": canal,
        "tipo_original": tipo,
        "link_original": link,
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
        "erro": str(e),
        "payload_original": payload,
        "mensagem_tentativa": mensagem_final if 'mensagem_final' in locals() else "",
        "canal_tentativa": canal
    })
    
    print("🏁 Tasklet finalizado com erro.")
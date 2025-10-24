from abstra.tasks import get_trigger_task, send_task
from abstra.ai import prompt
from collections import Counter
from pathlib import Path
from abrir_pdf_com_senha import try_pdf_passwords_pikepdf, verificar_pdf_protegido, gerar_senhas_por_email


print("🔍 Tasklet Classificar PDF iniciado...")
task = get_trigger_task()
print(f"📥 Task recebida: {task.type}")
print(f"📋 Payload: {task.payload}")

# 2. Extrair informações do PDF
pdf_path = Path(task.payload.get("path"))
filename = task.payload.get("filename", "arquivo_desconhecido.pdf")

if not pdf_path:
    print("❌ Erro: Nenhum caminho de PDF encontrado na task.")
    exit(1)


# Verificar se o caminho do PDF é protegido por senha
esta_protegido = verificar_pdf_protegido(pdf_path)
if esta_protegido:
    email_body = task.payload.get("email_body", "")
    print(f"📧 Analisando email body (primeiros 200 chars): {email_body[:200]}...")
    
    possiveis_senhas = gerar_senhas_por_email(email_body)
    print(f"🔐 PDF protegido por senha. Possíveis senhas geradas: {possiveis_senhas}")
    resultado_abertura = try_pdf_passwords_pikepdf(str(pdf_path), possiveis_senhas, replace_original=True)
    if not resultado_abertura.get("success"):
        print(f"❌ Erro: Não foi possível abrir o PDF protegido por senha. Detalhes: {resultado_abertura.get('details')}")
        # Enviar task como "outro" e completar
        task_payload = {
            "classificacao": "outro",
            "pdf_path": str(pdf_path),  # Converter Path para string
            "filename": filename,
            "email_from": task.payload.get("email_from", ""),
            "email_subject": task.payload.get("email_subject", ""),
            "email_body": task.payload.get("email_body", ""),
            "tem_anexos": task.payload.get("tem_anexos", False),
            "source": task.payload.get("source", "email"),
            "total_arquivos_processaveis": task.payload.get("total_arquivos_processaveis", 1),
            "identificador_processo": task.payload.get("identificador_processo", ""),
            "erro_classificacao": "PDF protegido por senha e não foi possível abrir."
        }
        send_task("outro", task_payload)
        print("📤 Task enviada com tipo 'outro' devido ao erro de senha")
        task.complete()
        exit(1)


print(f"📄 Classificando PDF: {filename}")
print(f"📂 Caminho: {pdf_path}")

try:
    # 3. Classificar o arquivo usando a IA da Abstra
    prompt_text = """
    Analise este documento PDF e classifique-o em UMA das seguintes categorias EXATAS:

    - boleto
    - nfse
    - nfe ou danfe
    - danfse ou danfps
    - dacte
    - fatura
    - nota de debito
    - recibo
    - invoice
    - receipt
    - relatorio de consumo
    - darf
    - outro

    Segue dicas para encontrar cada caso:

    - boleto: Costuma conter os termos "nosso número", "beneficiário", "pagador", "vencimento", "valor do documento", "valor cobrado" ou "agência/código", escritos independente de maiúsculas ou minúsculas. 
    Também costuma conter uma sequência numérica longa chamada "linha digitável" (ex: 34191.09008 04571.542937 85596.69000 9 11256000089267) ou expressões como "Ficha de Compensação", "Recibo do Sacado", "Corte na linha pontilhada".
    Pode conter o nome ou código de um banco (ex: "Bradesco", "Itaú", "Banco do Brasil", "Santander", "237-2", "341-7").
    Mesmo que o documento tenha trechos com "extrato", "discriminação de serviços" ou "consultas efetuadas", se houver linha digitável, “Recibo do Sacado” ou campos bancários como agência, beneficiário, pagador e vencimento, classifique como "boleto" se contiver o que foi descrito anteriormente.

    - nfse: Costuma conter os termos "Discriminação dos serviços", "Código de Verificação", "Nota Fiscal Eletrônica de Serviços" ou "NFS-e".

    - nfe ou danfe: Costuma conter os termos "DANFE", "Documento Auxiliar da Nota Fiscal Eletrônica" ou "NF-e". Deve ter o formato típico de nota fiscal de produto, com tabelas contendo “Descrição do Produto”, “Quantidade”, “Valor Unitário”, “Valor Total”, e seções de “Emitente” e “Destinatário”.

    - danfse ou danfps: Costuma conter os termos "DANFSE", "DANFPS", "Documento Auxiliar da NFS-e", "Documento Auxiliar da Nota Fiscal Eletrônica de Serviços" ou "Chave de Acesso da NFS-e".

    - nota de debito: Costuma conter os termos "nota de débito" ou "nota de debito" (com ou sem acento), inclusive variações no plural.

    - dacte: Costuma conter os termos "DACTE", "Documento Auxiliar do Conhecimento de Transporte Eletrônico" ou palavras como "modal" e "transporte".

    - fatura: Costuma conter os termos "Fatura", "Cobrar de", "Número da Fatura" ou "Invoice number" quando o idioma está em português misturado com inglês, e não houver linha digitável.

    - recibo: Costuma conter o termo "Recibo" e também os termos "Pago", "Valor recebido" ou "Assinatura".

    - invoice: Costuma conter os termos "invoice", "Invoice number", "Invoice No." ou "Invoice #", normalmente acompanhados de "from" e "to" (em inglês).

    - receipt: Costuma conter os termos "receipt", "Receipt number" ou "Invoice number", mas deve conter explicitamente "receipt" para diferenciar de "invoice".

    - relatorio de consumo: Costuma conter os termos "relatório", "consumo", "detalhamento", "detalhes", "extrato", "fatura detalhada" ou "demonstrativo", e **não** deve conter linha digitável nem campos de boleto.

    - darf: Costuma conter os termos "Documento de Arrecadação de Receitas Federais", "Receita Federal", "Período de Apuração" ou "Código da Receita". Também costuma conter um qrcode com "Pague com Pix" em cima e um código de barras. Não confundir o formato com o formato de um boleto. 

    - outros: Caso o documento pareça ser um manual, relatório interno, contrato, comprovante genérico, ou não se enquadre em nenhum dos padrões acima, classifique como "outros".

    IMPORTANTE:
    1. Responda APENAS com uma das categorias acima, em letras minúsculas, sem espaços extras ou explicações.
    """

    # Usar a IA para classificar o PDF
    numero_de_classificacoes = 3
    resultados = []
    for i in range(numero_de_classificacoes):
        result = prompt([prompt_text, pdf_path])
        resultados.append(result)
    
    # Se todos os resultados são diferentes, fazer uma nova tentativa
    if len(set(resultados)) == len(resultados):
        result = prompt([prompt_text, pdf_path])
        if result in resultados:
            result = result
        else:
            result = "classificacao_nao_identificada" 
    else:
        # Se há consenso, usar o resultado mais comum
        result = Counter(resultados).most_common(1)[0][0]
    
    classificacao = result.strip().lower()
    print(f"🤖 Classificação da IA: '{classificacao}'")
    
    # 4. Validar a classificação (garantir que está na lista permitida)
    classificacoes_validas = [
        "boleto", "nfse", "nfe ou danfe", "danfse ou danfps", "dacte", 
        "fatura", "nota de debito", "recibo", "invoice", 
        "receipt", "darf", "relatorio de consumo", "outro"
    ]


    if classificacao not in classificacoes_validas:
        print(f"⚠️ Classificação '{classificacao}' não reconhecida, usando 'outro'")
        classificacao_final = "outro"

    elif classificacao == "nfe ou danfe":
        classificacao_final = "nfe"

    elif classificacao in ["fatura", "recibo", "invoice", "receipt"]:
        classificacao_final = "fatura_invoice"
    
    elif classificacao in ["nota de debito", "relatorio de consumo"]:
        classificacao_final = "documentos_nao_fiscais"
    
    elif classificacao in ["danfse ou danfps", "dacte", "nfse"]:
        classificacao_final = "nfse"
    
    elif classificacao == "boleto":
        classificacao_final = "boleto"
    
    elif classificacao == "darf":
        classificacao_final = "darf"

    else:
         classificacao_final = "outros"

    
    print(f"✅ Classificação final: {classificacao_final}")
    
    # 5. Enviar task com o tipo sendo a própria classificação
    task_payload = {
        "classificacao": classificacao,
        "data_recebimento": task.payload.get("data_recebimento", ""),
        "pdf_path": str(pdf_path),  # Converter Path para string
        "filename": filename,
        "email_from": task.payload.get("email_from", ""),
        "email_subject": task.payload.get("email_subject", ""),
        "email_body": task.payload.get("email_body", ""),
        "tem_anexos": task.payload.get("tem_anexos", False),
        "source": task.payload.get("source", "email"),
        "total_arquivos_processaveis": task.payload.get("total_arquivos_processaveis", 1),
        "identificador_processo": task.payload.get("identificador_processo", "")
    }
    
    send_task(classificacao_final, task_payload)
    print(f"📤 Task enviada com tipo '{classificacao_final}' para próximo estágio")
    task.complete()
    
except Exception as e:
    print(f"❌ Erro durante classificação: {str(e)}")
    
    # Em caso de erro, enviar como "outro"
    task_payload = {
        "classificacao": "outro",
        "pdf_path": str(pdf_path),  # Converter Path para string
        "filename": filename,
        "email_from": task.payload.get("email_from", ""),
        "email_subject": task.payload.get("email_subject", ""),
        "email_body": task.payload.get("email_body", ""),
        "attachment_index": task.payload.get("attachment_index"),
        "source": task.payload.get("source", "email"),
        "total_arquivos_processaveis": task.payload.get("total_arquivos_processaveis", 1),
        "identificador_processo": task.payload.get("identificador_processo", ""),
        "erro_classificacao": str(e)
    }
    
    send_task("outro", task_payload)
    print("📤 Task enviada com tipo 'outro' devido ao erro")
    task.complete()

print("🏁 Classificação de PDF concluída!") 
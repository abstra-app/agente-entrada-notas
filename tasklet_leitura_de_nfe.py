from abstra.tasks import get_trigger_task, send_task
from abstra.ai import parse_nfe, prompt
from pathlib import Path
from collections import Counter
import json
import re

# ==== [NOVO] Dependências leves para validação essencial ====
import unicodedata
import requests
from validate_docbr import CNPJ

# ==== [NOVO] Helpers de normalização/consulta/similaridade (sem libs extras) ====
def _only_digits(s):
    return "".join(c for c in (s or "") if c and c.isdigit())

def _norm_name(s: str) -> str:
    if not s:
        return ""
    s = unicodedata.normalize("NFKD", s.upper().strip())
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    s = re.sub(r"[^A-Z0-9\s]", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    # remove sufixos pouco relevantes
    s = re.sub(r"\b(LTDA|EPP|ME|S\.?A\.?|S\/A|EI|EIRELI|MEI)\b", "", s).strip()
    return s

def _simple_similarity(a: str, b: str) -> int:
    """0..100 – token Jaccard + bônus de substring (leve, sem libs externas)."""
    a, b = _norm_name(a), _norm_name(b)
    if not a or not b:
        return 0
    ta, tb = set(a.split()), set(b.split())
    j = 100 * len(ta & tb) / max(1, len(ta | tb))
    bonus = 20 if (a in b or b in a) else 0
    return int(min(100, j + bonus))

def _brasilapi(cnpj_digits: str):
    try:
        r = requests.get(f"https://brasilapi.com.br/api/cnpj/v1/{cnpj_digits}", timeout=6)
        return r.json() if r.status_code == 200 else None
    except Exception:
        return None

def validar_cnpj_razao_min(cnpj_str: str, razao_extr: str, min_name_score=80):
    """
    Fluxo essencial:
      1) valida DV
      2) consulta BrasilAPI por CNPJ
      3) compara razão social com similaridade leve
    Retorna:
      decision: 'ACCEPT' | 'RETRY_PROMPT' | 'TRY_NAME_SEARCH'
      reason: texto curto
      official: {cnpj, razao, situacao} ou None
    """
    val = CNPJ()
    digits = _only_digits(cnpj_str)

    # 1) Valida DV
    if len(digits) != 14 or not val.validate(digits):
        return {"decision": "RETRY_PROMPT", "reason": "CNPJ com dígito inválido.", "official": None}

    # 2) Consulta BrasilAPI
    data = _brasilapi(digits)
    if not data:
        return {"decision": "TRY_NAME_SEARCH", "reason": "CNPJ válido, porém não encontrado na base pública.", "official": None}

    # 3) Similaridade leve de razão social
    score = _simple_similarity(razao_extr or "", data.get("razao_social", ""))
    if score >= min_name_score:
        return {
            "decision": "ACCEPT",
            "reason": f"Nome compatível (score {score}).",
            "official": {"cnpj": digits, "razao": data.get("razao_social"), "situacao": data.get("situacao")}
        }
    else:
        return {"decision": "RETRY_PROMPT", "reason": f"Razão social divergente (score {score}).", "official": None}

# ==== [NOVO] Re-prompt focado exclusivamente no CNPJ do EMITENTE (NFe) ====
def _reextrair_cnpj_emitente_focado(pdf_path_obj, razao_anchor: str):
    """
    Lê o PDF e retorna APENAS o CNPJ do EMITENTE (14 dígitos). Âncora: razão social do emitente.
    Retorna: '14 dígitos' ou None
    """
    prompt_focus = f"""
    Você vai ler um PDF de NFe/DANFe. Retorne APENAS o CNPJ do EMITENTE em 14 dígitos contínuos (ex.: 31882925000137).
    Regras:
    - Use a razão social do EMITENTE como âncora: "{razao_anchor or ''}".
    - NÃO retorne o CNPJ do destinatário.
    - Se houver variações (formatado vs sem máscara), normalize para 14 dígitos.
    - Se não encontrar com segurança, retorne exatamente: NONE
    Responda apenas com os 14 dígitos ou NONE. Nada além disso.
    """
    try:
        out = prompt([prompt_focus, pdf_path_obj]).strip()
        m = re.search(r'\b(\d{14})\b', out)
        if m:
            return m.group(1)
        return None
    except Exception:
        return None


print("🔎 Tasklet Leitura de NFe iniciado...")

task = get_trigger_task()
print(f"📥 Task recebida: {task.type}")
print(f"📋 Payload: {task.payload}")

pdf_path = task.payload.get("path") or task.payload.get("pdf_path")
filename = task.payload.get("filename", "arquivo_desconhecido.pdf")
classificacao = task.payload.get("classificacao", "nfe")

if not pdf_path:
    print("❌ Erro: Nenhum caminho de PDF encontrado na task.")
    exit()

print(f"📄 Lendo documento: {filename}")
print(f"📂 Caminho: {pdf_path}")
print(f"📋 Classificação: {classificacao}")

def extrair_com_ai_prompt(pdf_path_obj):
    """Extrai dados usando ai.prompt com mecanismo de retry e verificação"""
    print("⚡️ Usando ai.prompt para extrair informações...")
    prompt_text = '''
    Extraia do PDF as seguintes informações de NFe/DANFe, se possível:
    - numero_nota: Número da nota fiscal
    - serie: Série da nota fiscal
    - chave_acesso: Chave de acesso da NFe (44 dígitos)
    - data_emissao: Data de emissão da nota
    - valor_total: Valor total da nota
    - valor_produtos: Valor dos produtos
    - valor_icms: Valor do ICMS
    - valor_ipi: Valor do IPI
    - cnpj_emitente: CNPJ do emitente (14 dígitos, pode estar no formato XX.XXX.XXX/XXXX-XX)
    - razao_social_emitente: Razão social do emitente
    - endereco_emitente: Endereço do emitente
    - nome_destinatario: Nome do destinatário
    - cpf_cnpj_destinatario: CPF/CNPJ do destinatário
    - endereco_destinatario: Endereço do destinatário
    - descricao_produto: Descrição do produto
    - codigo_produto: Código do produto
    - ncm_sh: Código NCM/SH
    - valor_unitario: Valor unitário do produto
    - razao_social_transportadora: Razão social da transportadora
    - cnpj_transportadora: CNPJ da transportadora
    - placa_veiculo: Placa do veículo
    - informacoes_adicionais: Informações adicionais

    Regras:
    1) Não confunda 8 com 9, nem 3 com 5 — mantenha consistência em todos os números.
    2) cnpj_emitente e razao_social_emitente devem pertencer à MESMA entidade (emitente).
    3) Se houver CPFs/CNPJs múltiplos, escolha o da seção do EMITENTE para cnpj_emitente.

    Responda em JSON com as chaves exatas listadas acima.
    '''
    
    # Executar o prompt 3 vezes para verificar consistência
    numero_de_tentativas = 3
    resultados = []
    
    for i in range(numero_de_tentativas):
        print(f"🔄 Tentativa {i+1}/{numero_de_tentativas}...")
        resultado_prompt = prompt([prompt_text, pdf_path_obj])
        
        try:
            # Extrai apenas o bloco JSON entre { ... }
            match = re.search(r'\{[\s\S]*\}', resultado_prompt)
            if match:
                resultado_prompt_clean = match.group(0)
            else:
                resultado_prompt_clean = resultado_prompt.strip()
            
            dados_extraidos = json.loads(resultado_prompt_clean)
            resultados.append(dados_extraidos)
            print(f"✅ Tentativa {i+1} bem-sucedida")
        except Exception as e:
            print(f"⚠️ Erro na tentativa {i+1}: {e}")
            resultados.append({})
    
    # Verificar consistência dos dados principais
    campos_principais = ['numero_nota', 'cnpj_emitente', 'razao_social_emitente', 'valor_total']
    
    # Contar quantas vezes cada valor aparece para cada campo
    dados_finais = {}
    for campo in campos_principais:
        valores = [r.get(campo) for r in resultados if r.get(campo) not in [None, '', 'null']]
        if valores:
            from collections import Counter
            valor_mais_comum = Counter(valores).most_common(1)[0][0]
            dados_finais[campo] = valor_mais_comum
            print(f"📊 Campo '{campo}': {len([v for v in valores if v == valor_mais_comum])}/{len(valores)} concordam com '{valor_mais_comum}'")
        else:
            dados_finais[campo] = None
            print(f"⚠️ Campo '{campo}': nenhum valor encontrado")
    
    # Para os demais campos, usar o primeiro resultado válido
    todos_campos = set()
    for r in resultados:
        todos_campos.update(r.keys())
    
    for campo in todos_campos:
        if campo not in dados_finais:
            for r in resultados:
                valor = r.get(campo)
                if valor not in [None, '', 'null']:
                    dados_finais[campo] = valor
                    break
    
    print("✅ Dados consolidados após verificação de consistência")
    return dados_finais

try:
    pdf_path_obj = Path(pdf_path)
    
    if classificacao in ["nfe", "danfe", "nfe ou danfe"]:
        print("🎯 Classificação NFe/DANFe - tentando parse_nfe primeiro")
        
        # Tentar usar parse_nfe primeiro
        nfe_data = None
        usar_fallback = False
        
        try:
            nfe_data = parse_nfe(pdf_path_obj)
            print('NFE Data', nfe_data)
            print(f"✅ parse_nfe executado com sucesso")
            
            # Verificar se os dados principais vieram None ou vazios
            dados_principais = [
                getattr(nfe_data, "numero_nota", None),
                getattr(nfe_data, "cnpj_emitente", None),
                getattr(nfe_data, "razao_social_emitente", None),
                getattr(nfe_data, "valor_total", None)
            ]
            
            # Se todos os dados principais estão vazios, usar fallback
            if all(x is None or x == "" for x in dados_principais):
                print("⚠️ parse_nfe não retornou dados principais, usando fallback...")
                usar_fallback = True
            else:
                print(f"✅ Dados principais extraídos: numero_nota={dados_principais[0]}, cnpj={dados_principais[1]}")
                
        except Exception as e:
            print(f"⚠️ Erro ao executar parse_nfe: {str(e)}")
            print("⚡️ Usando ai.prompt como fallback...")
            usar_fallback = True
        
        # Se precisar usar fallback, extrair com ai.prompt
        if usar_fallback:
            dados_ai = extrair_com_ai_prompt(pdf_path_obj)
            
            # Criar objeto similar ao nfe_data com os dados do AI
            class NFeDataAI:
                def __init__(self, dados):
                    for key, value in dados.items():
                        setattr(self, key, value)
            
            nfe_data = NFeDataAI(dados_ai)
            print("✅ Dados extraídos via ai.prompt aplicados como fallback")
    
    else:
        print(f"🎯 Classificação '{classificacao}' - usando ai.prompt diretamente")
        dados_ai = extrair_com_ai_prompt(pdf_path_obj)
        
        # Criar objeto similar ao nfe_data com os dados do AI
        class NFeDataAI:
            def __init__(self, dados):
                for key, value in dados.items():
                    setattr(self, key, value)
        
        nfe_data = NFeDataAI(dados_ai)

    # ==== [NOVO] Validação Essencial EMITENTE (CNPJ x Razão Social) ====
    cnpj_emit = getattr(nfe_data, "cnpj_emitente", None)
    razao_emit = getattr(nfe_data, "razao_social_emitente", None)
    check = validar_cnpj_razao_min(cnpj_emit, razao_emit, min_name_score=80)
    print(f"🔎 Validação mínima (emitente): {check['decision']} — {check['reason']}")

    # ==== [NOVO] Tratamento de RETRY_PROMPT (re-prompt focado + task auxiliar se necessário) ====
    if check["decision"] == "RETRY_PROMPT":
        print("↩️ RETRY_PROMPT: tentando re-extrair apenas o CNPJ do EMITENTE com prompt focado...")
        cnpj_focado = _reextrair_cnpj_emitente_focado(pdf_path_obj, razao_emit)
        if cnpj_focado:
            check2 = validar_cnpj_razao_min(cnpj_focado, razao_emit, min_name_score=80)
            print(f"🔁 Pós-reprompt focado: {check2['decision']} — {check2['reason']}")
            if check2["decision"] == "ACCEPT" and check2.get("official"):
                # Corrige o CNPJ/razão antes do send_task, sem mudar estrutura
                setattr(nfe_data, "cnpj_emitente", check2["official"]["cnpj"])
                setattr(nfe_data, "razao_social_emitente", check2["official"]["razao"])
        else:
            print("⛔ Não foi possível re-extrair um CNPJ confiável (retorno vazio).")

        # Se ainda não for aceitável, dispara task auxiliar informando o CNPJ incorreto
        cnpj_final = getattr(nfe_data, "cnpj_emitente", None)
        digits_final = _only_digits(cnpj_final or "")
        val_tmp = CNPJ().validate(digits_final) if len(digits_final) == 14 else False
        data_tmp = _brasilapi(digits_final) if val_tmp else None
        ok_tmp = (val_tmp and data_tmp and _simple_similarity(razao_emit or "", data_tmp.get("razao_social", "")) >= 80)

        if not ok_tmp:
            print("📣 Disparando task auxiliar 'solicitar_cnpj_correto_nfe' para revisão humana (sem alterar fluxo principal).")
            try:
                send_task(
                    "solicitar_cnpj_correto_nfe",
                    {
                        "cnpj_suspeito": cnpj_emit,
                        "razao_social_emitente": razao_emit,
                        "arquivo": filename,
                        "pdf_path": pdf_path,
                        "email_from": task.payload.get("email_from", ""),
                        "email_subject": task.payload.get("email_subject", ""),
                        "identificador_processo": task.payload.get("identificador_processo", ""),
                        "motivo": "CNPJ do emitente inválido ou divergente após re-prompt focado."
                    }
                )
            except Exception as _e:
                print(f"⚠️ Falha ao enviar task 'solicitar_cnpj_correto_nfe': {_e}")

    # (Opcional) Validação leve da TRANSPORTADORA para log (sem reprompt nem task)
    cnpj_transp = getattr(nfe_data, "cnpj_transportadora", None)
    razao_transp = getattr(nfe_data, "razao_social_transportadora", None)
    if cnpj_transp and razao_transp:
        check_t = validar_cnpj_razao_min(cnpj_transp, razao_transp, min_name_score=75)
        print(f"🚚 Validação leve (transportadora): {check_t['decision']} — {check_t['reason']}")

    # Convertendo valor_total para string (mantendo seu comportamento)
    valor_total_str = None
    if hasattr(nfe_data, 'valor_total') and nfe_data.valor_total is not None:
        try:
            valor_total_str = str(nfe_data.valor_total)
        except (ValueError, TypeError):
            valor_total_str = None

    send_task(
        "nfe_extraida",  # Mantendo o mesmo nome da task para compatibilidade
        {   "cnpj_prestador": getattr(nfe_data, "cnpj_emitente", None),  # Mapeando emitente para prestador
            "razao_social_prestador": getattr(nfe_data, "razao_social_emitente", None),
            "municipio_estado_prestador": {"municipio": None, "estado": None},  # NFe nem sempre traz claro
            "email_prestador": None,
            "cnpj_tomador": getattr(nfe_data, "cpf_cnpj_destinatario", None),  # Destinatário → tomador
            "razao_social_tomador": getattr(nfe_data, "nome_destinatario", None),
            "codigo_servico": getattr(nfe_data, "codigo_produto", None),  # Aproveitando campo de produto
            "codigo_cnae": getattr(nfe_data, "ncm_sh", None),             # NCM/SH
            "quantidade": None,
            "id_cnae": None,
            "discriminacao": getattr(nfe_data, "descricao_produto", None),
            "numero_nota": getattr(nfe_data, "numero_nota", None),
            "valor_total": valor_total_str,
            "tipo_documento": classificacao,
            "tipo_nota": classificacao,
            # Campos específicos da NFe
            "serie": getattr(nfe_data, "serie", None),
            "chave_acesso": getattr(nfe_data, "chave_acesso", None),
            "data_emissao": getattr(nfe_data, "data_emissao", None),
            "valor_produtos": getattr(nfe_data, "valor_produtos", None),
            "valor_icms": getattr(nfe_data, "valor_icms", None),
            "valor_ipi": getattr(nfe_data, "valor_ipi", None),
            "endereco_emitente": getattr(nfe_data, "endereco_emitente", None),
            "endereco_destinatario": getattr(nfe_data, "endereco_destinatario", None),
            "valor_unitario": getattr(nfe_data, "valor_unitario", None),
            "razao_social_transportadora": getattr(nfe_data, "razao_social_transportadora", None),
            "cnpj_transportadora": getattr(nfe_data, "cnpj_transportadora", None),
            "placa_veiculo": getattr(nfe_data, "placa_veiculo", None),
            "informacoes_adicionais": getattr(nfe_data, "informacoes_adicionais", None),
            "file_path": pdf_path,
            "filename": filename,
            "email_from": task.payload.get("email_from", ""),
            "email_subject": task.payload.get("email_subject", ""),
            "identificador_processo": task.payload.get("identificador_processo", ""),
        }
    )
    print("📤 Task enviada para próxima etapa com dados extraídos.")
except Exception as e:
    print(f"❌ Erro ao extrair dados: {str(e)}")
    send_task(
        "erro_nfse",  # mantive igual ao seu código original
        {
            "erro": str(e),
            "pdf_path": pdf_path,
            "filename": filename,
            "email_from": task.payload.get("email_from", ""),
            "email_subject": task.payload.get("email_subject", ""),
            "email_body": task.payload.get("email_body", ""),
            "identificador_processo": task.payload.get("identificador_processo", ""),
            "attachment_index": task.payload.get("attachment_index"),
            "source": task.payload.get("source", "email")
        }
    )
    print("📤 Task enviada para próxima etapa com erro de extração.")

finally:
    task.complete()
print("🏁 Leitura de nota concluída!")

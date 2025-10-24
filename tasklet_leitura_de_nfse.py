from abstra.tasks import get_trigger_task, send_task
from abstra.ai import parse_nfse, prompt
from pathlib import Path
from collections import Counter
import json
import re
from datetime import datetime

import unicodedata
import requests
from validate_docbr import CNPJ

# ==== [NOVO] Helpers para validação essencial (sem libs extras) ====
def _only_digits(s):
    return "".join(c for c in (s or "") if c.isdigit())

def _norm_name(s: str) -> str:
    if not s:
        return ""
    s = unicodedata.normalize("NFKD", s.upper().strip())
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    s = re.sub(r"[^A-Z0-9\s]", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    # remove sufixos pouco relevantes para comparação
    s = re.sub(r"\b(LTDA|EPP|ME|S\.?A\.?|S\/A|EI|EIRELI|MEI)\b", "", s).strip()
    return s

def _simple_similarity(a: str, b: str) -> int:
    """0..100 – token Jaccard + bônus de substring (leve, sem libs extras)."""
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

# ==== [NOVO] Re-prompt focado exclusivamente no CNPJ do PRESTADOR ====
def _reextrair_cnpj_focado(pdf_path_obj, razao_anchor: str):
    """
    Lê o PDF e retorna APENAS o CNPJ do PRESTADOR (14 dígitos). Âncora: razão social.
    Retorna: '14 dígitos' ou None
    """
    prompt_focus = f"""
    Você vai ler um PDF de NFS-e. Retorne APENAS o CNPJ do PRESTADOR (EMITENTE) em 14 dígitos contínuos (ex.: 31882925000137).
    Regras:
    - Use a razão social do PRESTADOR (EMITENTE) como âncora: "{razao_anchor or ''}".
    - NÃO retorne o CNPJ do tomador/cliente.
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


def normalizar_dados_parse_nfse(nfse_obj):
    """
    Normaliza os dados do parse_nfse para garantir compatibilidade com a estrutura esperada
    """
    # Converter datetime.date para string se necessário
    data_emissao = getattr(nfse_obj, "data_emissao", None)
    if data_emissao and hasattr(data_emissao, 'strftime'):
        data_emissao_str = data_emissao.strftime('%Y-%m-%d')
        setattr(nfse_obj, "data_emissao", data_emissao_str)
    
    # Garantir que campos esperados existam, mesmo que None
    campos_esperados = [
        'cnpj_prestador', 'razao_social_prestador', 'bairro_prestador', 'cep_prestador',
        'endereco_prestador', 'municipio_prestador', 'uf_prestador', 'email_prestador',
        'inscricao_municipal_prestador', 'cnpj_tomador', 'razao_social_tomador',
        'bairro_tomador', 'cep_tomador', 'endereco_tomador', 'uf_tomador', 'email_tomador',
        'codigo_servico', 'codigo_cnae', 'quantidade', 'descricao', 'numero_nota',
        'data_emissao', 'valor_total_centavos', 'valor_liquido_centavos'
    ]
    
    for campo in campos_esperados:
        if not hasattr(nfse_obj, campo):
            setattr(nfse_obj, campo, None)
    
    return nfse_obj

def parsear_data(data_str: str) -> str:
    """Tenta parsear uma string de data em vários formatos e retorna no formato ISO (YYYY-MM-DD)."""
    if not data_str:
        return None
    
    # Limpar a string
    data_str = data_str.strip()
    
    # Formatos comuns de data
    formatos = [
        '%d/%m/%Y',    # 31/12/2024
        '%d-%m-%Y',    # 31-12-2024
        '%d.%m.%Y',    # 31.12.2024
        '%Y-%m-%d',    # 2024-12-31 (ISO)
        '%Y/%m/%d',    # 2024/12/31
        '%d/%m/%y',    # 31/12/24
        '%d-%m-%y',    # 31-12-24
        '%d.%m.%y',    # 31.12.24
    ]
    
    for formato in formatos:
        try:
            data_obj = datetime.strptime(data_str, formato)
            # Retornar no formato ISO
            return data_obj.strftime('%Y-%m-%d')
        except ValueError:
            continue
    
    print(f"⚠️ Não foi possível parsear a data: {data_str}")
    return None

def extrair_vencimento_do_texto(texto: str) -> str:
    """Extrai data de vencimento de um texto usando padrões comuns."""
    if not texto:
        return None
    
    # Normalizar texto para facilitar busca (remove acentos de "até")
    texto_lower = texto.lower()
    
    # Padrões de vencimento seguidos de data
    # Ordem: do mais específico para o mais genérico
    padroes_vencimento = [
        r'data\s+de\s+vencimento[:\s]+([0-3]?\d[/\-\.](?:0?\d|1[0-2])[/\-\.](?:20)?\d{2,4})',
        r'vencimento\s+ate[:\s]+([0-3]?\d[/\-\.](?:0?\d|1[0-2])[/\-\.](?:20)?\d{2,4})',
        r'vencimento\s+até[:\s]+([0-3]?\d[/\-\.](?:0?\d|1[0-2])[/\-\.](?:20)?\d{2,4})',
        r'vencimento\s+em[:\s]*([0-3]?\d[/\-\.](?:0?\d|1[0-2])[/\-\.](?:20)?\d{2,4})',
        r'vencimento[:\s]+([0-3]?\d[/\-\.](?:0?\d|1[0-2])[/\-\.](?:20)?\d{2,4})',
        r'vencimento\s*-\s*([0-3]?\d[/\-\.](?:0?\d|1[0-2])[/\-\.](?:20)?\d{2,4})',
        r'vencimento\s+([0-3]?\d[/\-\.](?:0?\d|1[0-2])[/\-\.](?:20)?\d{2,4})',
        r'vencto\.?[:\s]+([0-3]?\d[/\-\.](?:0?\d|1[0-2])[/\-\.](?:20)?\d{2,4})',
        r'vcto\.?[:\s]+([0-3]?\d[/\-\.](?:0?\d|1[0-2])[/\-\.](?:20)?\d{2,4})',
        r'venc\.?[:\s]+([0-3]?\d[/\-\.](?:0?\d|1[0-2])[/\-\.](?:20)?\d{2,4})',
        r'vence\s+em[:\s]+([0-3]?\d[/\-\.](?:0?\d|1[0-2])[/\-\.](?:20)?\d{2,4})',
        r'data\s+limite[:\s]+([0-3]?\d[/\-\.](?:0?\d|1[0-2])[/\-\.](?:20)?\d{2,4})',
        r'pagamento\s+ate[:\s]+([0-3]?\d[/\-\.](?:0?\d|1[0-2])[/\-\.](?:20)?\d{2,4})',
        r'pagamento\s+até[:\s]+([0-3]?\d[/\-\.](?:0?\d|1[0-2])[/\-\.](?:20)?\d{2,4})',
        r'v[:\s]+([0-3]?\d[/\-\.](?:0?\d|1[0-2])[/\-\.](?:20)?\d{2,4})',
        r'vencimento[:\s]+((?:20)?\d{2,4}[/\-\.](?:0?\d|1[0-2])[/\-\.](?:0?\d|[12]\d|3[01]))',
        r'data\s+de\s+vencimento[:\s]+((?:20)?\d{2,4}[/\-\.](?:0?\d|1[0-2])[/\-\.](?:0?\d|[12]\d|3[01]))',
    ]
    
    for padrao in padroes_vencimento:
        match = re.search(padrao, texto_lower)
        if match:
            data_str = match.group(1)
            print(f"📅 Padrão de vencimento encontrado: {data_str}")
            
            # Tentar parsear a data encontrada
            data_parseada = parsear_data(data_str)
            if data_parseada:
                return data_parseada
    
    print("⚠️ Nenhum padrão de vencimento encontrado no texto")
    return None

print("🔎 Tasklet Leitura de Nota iniciado...")

task = get_trigger_task()
print(f"📥 Task recebida: {task.type}")
print(f"📋 Payload: {task.payload}")

pdf_path = task.payload.get("path") or task.payload.get("pdf_path")
filename = task.payload.get("filename", "arquivo_desconhecido.pdf")
classificacao = task.payload.get("classificacao", "nfse")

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
    Extraia do PDF as seguintes informações de NFSe, se possível:
    - cnpj_prestador: CNPJ do prestador de serviços (14 dígitos, pode estar no formato XX.XXX.XXX/XXXX-XX). Vem na parte que tem os dados do prestador e esta próximo aonde tá escrito cnpj.
    - razao_social_prestador: Razão social do prestador. Fica na Parte que contem prestador ou vazio (NÃO é a que contém o tomador)
    - bairro_prestador: Bairro do prestador
    - cep_prestador: CEP do prestador (apenas números)
    - endereco_prestador: Endereço completo do prestador
    - municipio_prestador: Município do prestador com estado (formato: "CIDADE - UF")
    - uf_prestador: Estado/UF do prestador. Geralmente formato de sigla. É um estado do Brasil.
    - email_prestador: Email do prestador
    - inscricao_municipal_prestador: Inscrição municipal do prestador
    - cnpj_tomador: CNPJ do tomador de serviços
    - razao_social_tomador: Razão social do tomador
    - bairro_tomador: Bairro do tomador
    - cep_tomador: CEP do tomador (apenas números)
    - endereco_tomador: Endereço completo do tomador
    - uf_tomador: Estado/UF ou cidade do tomador
    - email_tomador: Email do tomador
    - codigo_servico: Código do serviço
    - codigo_cnae: Código CNAE
    - quantidade: Quantidade de serviços
    - descricao: Descrição/discriminação do serviço
    - numero_nota: Número da nota fiscal. Vem logo ao lado direito da palavra "Numero:" ou "Numero da Nota:". Caso nao esteja do lado aí sim busque abaixo do "Numero:" ou similares.
    - data_emissao: Data de emissão da nota (formato YYYY-MM-DD)
    - valor_total_centavos: Valor total em centavos (converter para inteiro)
    - valor_liquido_centavos: Valor líquido em centavos (converter para inteiro)
    
    Leia o conteúdo cuidadosamente e mantenha a compatibilidade  entre os números quando retornar número. Por exemplo se você dizer que 8 tem esse formato números com formatos iguais devem ser 8 também e assim para qualquer número. 
    Não confunda 8 com 9 e não confunda 3 com 5.
    
    Responda em JSON com as chaves exatas: cnpj_prestador, razao_social_prestador, bairro_prestador, cep_prestador, endereco_prestador, municipio_prestador, uf_prestador, email_prestador, inscricao_municipal_prestador, cnpj_tomador, razao_social_tomador, bairro_tomador, cep_tomador, endereco_tomador, uf_tomador, email_tomador, codigo_servico, codigo_cnae, quantidade, descricao, numero_nota, data_emissao, valor_total_centavos, valor_liquido_centavos.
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
    campos_principais = ['numero_nota', 'cnpj_prestador', 'razao_social_prestador', 'valor_total_centavos']
    
    # Contar quantas vezes cada valor aparece para cada campo
    dados_finais = {}
    for campo in campos_principais:
        valores = [r.get(campo) for r in resultados if r.get(campo) not in [None, '', 'null']]
        if valores:
            # Usar o valor mais comum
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
    
    print("✅ Dados consolidados após verificação de consistência:")
    for campo, valor in dados_finais.items():
        if valor is not None:
            print(f"  - {campo}: {valor}")
    
    return dados_finais

try:
    pdf_path_obj = Path(pdf_path)
    
    if classificacao == "nfse":
        print("🎯 Classificação NFSe - usando fluxo com retry e fallback")
        
        # Tentar parse_nfse 3 vezes
        numero_de_tentativas = 3
        nfse_data = None
        usar_fallback = True
        resultados_parse = []
        
        for i in range(numero_de_tentativas):
            print(f"🔄 Tentativa {i+1}/{numero_de_tentativas} com parse_nfse...")
            try:
                nfse_temp = parse_nfse(pdf_path_obj)
                print('NFSE TEMP', nfse_temp)
                
                # Extrair dados principais para verificação
                dados_temp = {
                    'cnpj_prestador': getattr(nfse_temp, "cnpj_prestador", None),
                    'razao_social_prestador': getattr(nfse_temp, "razao_social_prestador", None),
                    'numero_nota': getattr(nfse_temp, "numero_nota", None),
                    'valor_total_centavos': getattr(nfse_temp, "valor_total_centavos", None),
                    'bairro_prestador': getattr(nfse_temp, "bairro_prestador", None),
                    'municipio_prestador': getattr(nfse_temp, "municipio_prestador", None),
                    'data_emissao': getattr(nfse_temp, "data_emissao", None)
                }
                
                resultados_parse.append({'objeto': nfse_temp, 'dados': dados_temp})
                print(f"✅ Tentativa {i+1} bem-sucedida: {dados_temp}")
                
            except Exception as e:
                print(f"⚠️ Erro na tentativa {i+1} com parse_nfse: {e}")
                resultados_parse.append({'objeto': None, 'dados': {}})
        
        # Verificar se alguma tentativa teve sucesso
        tentativas_validas = [r for r in resultados_parse if r['objeto'] is not None]
        
        if tentativas_validas:
            # Verificar consistência dos dados principais entre as tentativas válidas
            campos_principais = ['cnpj_prestador', 'razao_social_prestador', 'numero_nota', 'valor_total_centavos', 'bairro_prestador', 'municipio_prestador']
            dados_consolidados = {}
            
            for campo in campos_principais:
                valores = [r['dados'].get(campo) for r in tentativas_validas if r['dados'].get(campo) not in [None, '', 'null']]
                if valores:
                    # Usar o valor mais comum
                    valor_mais_comum = Counter(valores).most_common(1)[0][0]
                    dados_consolidados[campo] = valor_mais_comum
                    print(f"📊 Campo '{campo}': {len([v for v in valores if v == valor_mais_comum])}/{len(valores)} concordam com '{valor_mais_comum}'")
                else:
                    dados_consolidados[campo] = None
            
            # Verificar se temos dados principais suficientes
            if any(dados_consolidados.values()):
                print("✅ Dados principais encontrados via parse_nfse")
                usar_fallback = False
                
                # Usar o primeiro objeto válido e atualizar com dados consolidados
                nfse_data = tentativas_validas[0]['objeto']
                
                # Atualizar com valores consolidados
                for campo, valor in dados_consolidados.items():
                    if valor is not None:
                        setattr(nfse_data, campo, valor)
                
                # Normalizar dados para garantir compatibilidade
                nfse_data = normalizar_dados_parse_nfse(nfse_data)
            else:
                print("⚠️ parse_nfse não retornou dados principais suficientes")
        else:
            print("⚠️ Todas as tentativas com parse_nfse falharam")
        
        # Se precisar usar fallback, extrair com ai.prompt
        if usar_fallback:
            print("⚡️ Usando ai.prompt como fallback...")
            dados_ai = extrair_com_ai_prompt(pdf_path_obj)
            
            # Criar objeto similar ao nfse_data com os dados do AI
            class NFSeDataAI:
                def __init__(self, dados):
                    for key, value in dados.items():
                        setattr(self, key, value)
            
            nfse_data = NFSeDataAI(dados_ai)
            print("✅ Dados extraídos via ai.prompt aplicados como fallback")
    
    else:
        print(f"🎯 Classificação '{classificacao}' - usando ai.prompt diretamente")
        dados_ai = extrair_com_ai_prompt(pdf_path_obj)
        
        # Criar objeto similar ao nfse_data com os dados do AI
        class NFSeDataAI:
            def __init__(self, dados):
                for key, value in dados.items():
                    setattr(self, key, value)
        
        nfse_data = NFSeDataAI(dados_ai)

    # ==== [NOVO] Validação Essencial CNPJ x Razão Social (aproveitando extração já feita) ====
    cnpj_prest = getattr(nfse_data, "cnpj_prestador", None)
    razao_prest = getattr(nfse_data, "razao_social_prestador", None)
    
    print(f"📋 CNPJ extraído inicialmente: {cnpj_prest}")
    print(f"📋 Razão social extraída: {razao_prest}")
    
    check = validar_cnpj_razao_min(cnpj_prest, razao_prest, min_name_score=80)
    print(f"🔎 Validação inicial: {check['decision']} — {check['reason']}")

    # ==== [NOVO] Tratamento de RETRY_PROMPT (re-prompt focado + comparação) ====
    if check["decision"] == "RETRY_PROMPT":
        print("↩️ RETRY_PROMPT: tentando re-extrair apenas o CNPJ do PRESTADOR com prompt focado...")
        cnpj_focado = _reextrair_cnpj_focado(pdf_path_obj, razao_prest)
        
        if cnpj_focado:
            print(f"🔄 CNPJ re-extraído: {cnpj_focado}")
            
            # Comparar com o CNPJ original se existir
            if cnpj_prest and _only_digits(cnpj_prest):
                cnpj_original_digits = _only_digits(cnpj_prest)
                if cnpj_original_digits == cnpj_focado:
                    print("✅ CNPJ re-extraído é igual ao original - mantendo dados originais")
                else:
                    print(f"⚠️ CNPJ divergente: original={cnpj_original_digits}, re-extraído={cnpj_focado}")
            
            # Validar o CNPJ re-extraído
            check2 = validar_cnpj_razao_min(cnpj_focado, razao_prest, min_name_score=80)
            print(f"🔁 Validação pós-reprompt: {check2['decision']} — {check2['reason']}")
            
            if check2["decision"] == "ACCEPT" and check2.get("official"):
                # Corrige o CNPJ/razão antes do send_task, sem mudar estrutura
                setattr(nfse_data, "cnpj_prestador", check2["official"]["cnpj"])
                setattr(nfse_data, "razao_social_prestador", check2["official"]["razao"])
                print(f"✅ Dados atualizados: CNPJ={check2['official']['cnpj']}, Razão={check2['official']['razao']}")
        else:
            print("⛔ Não foi possível re-extrair um CNPJ confiável (retorno vazio).")

        # Se ainda não for aceitável, dispara task auxiliar informando o CNPJ incorreto
        cnpj_final = getattr(nfse_data, "cnpj_prestador", None)
        digits_final = _only_digits(cnpj_final or "")
        val_tmp = CNPJ().validate(digits_final) if len(digits_final) == 14 else False
        data_tmp = _brasilapi(digits_final) if val_tmp else None
        ok_tmp = (val_tmp and data_tmp and _simple_similarity(razao_prest or "", data_tmp.get("razao_social", "")) >= 80)

        if not ok_tmp:
            print("📣 Disparando task auxiliar 'solicitar_cnpj_correto' para revisão humana (sem alterar fluxo principal).")
            send_task(
                "solicitar_cnpj_correto",
                {
                    "cnpj_suspeito": cnpj_prest,
                    "razao_social_prestador": razao_prest,
                    "arquivo": filename,
                    "pdf_path": pdf_path,
                    "email_from": task.payload.get("email_from", ""),
                    "email_body": task.payload.get("email_body"),
                    "email_subject": task.payload.get("email_subject", ""),
                    "identificador_processo": task.payload.get("identificador_processo", ""),
                    "motivo": "CNPJ inválido ou divergente após re-prompt focado."
                }
            )

    # Debug: Mostrar todos os campos extraídos
    print("📊 Campos extraídos:")
    for attr_name in dir(nfse_data):
        if not attr_name.startswith('_'):
            value = getattr(nfse_data, attr_name, None)
            if not callable(value):
                print(f"  - {attr_name}: {value}")
    
    # Converter valor_total_centavos para valor_total em string
    valor_total_centavos = getattr(nfse_data, "valor_total_centavos", None)
    valor_total_str = None
    
    if valor_total_centavos is not None:
        try:
            # Converter centavos para reais (dividir por 100) e formatar como string
            valor_total_str = str(valor_total_centavos / 100)
            print(f"💰 Valor convertido: {valor_total_centavos} centavos = R$ {valor_total_str}")
        except Exception as e:
            print(f"⚠️ Erro ao converter valor_total_centavos: {e}")
            valor_total_str = None
    
    # Tentar extrair vencimento da descrição
    vencimento_info = None
    descricao = getattr(nfse_data, "descricao", None)
    if descricao:
        print(f"🔍 Buscando vencimento na descrição...")
        vencimento_info = extrair_vencimento_do_texto(descricao)
        if vencimento_info:
            print(f"✅ Vencimento encontrado: {vencimento_info}")
        else:
            print(f"⚠️ Vencimento não encontrado na descrição")
    
    send_task(
        "nfse_extraida",
        {   # Dados do Prestador
            "cnpj_prestador": getattr(nfse_data, "cnpj_prestador", None),
            "razao_social_prestador": getattr(nfse_data, "razao_social_prestador", None),
            "bairro_prestador": getattr(nfse_data, "bairro_prestador", None),
            "cep_prestador": getattr(nfse_data, "cep_prestador", None),
            "endereco_prestador": getattr(nfse_data, "endereco_prestador", None),
            "municipio_prestador": getattr(nfse_data, "municipio_prestador", None),
            "uf_prestador": getattr(nfse_data, "uf_prestador", None),
            "email_prestador": getattr(nfse_data, "email_prestador", None),
            "inscricao_municipal_prestador": getattr(nfse_data, "inscricao_municipal_prestador", None),
            
            # Dados do Tomador
            "cnpj_tomador": getattr(nfse_data, "cnpj_tomador", None),
            "razao_social_tomador": getattr(nfse_data, "razao_social_tomador", None),
            "bairro_tomador": getattr(nfse_data, "bairro_tomador", None),
            "cep_tomador": getattr(nfse_data, "cep_tomador", None),
            "endereco_tomador": getattr(nfse_data, "endereco_tomador", None),
            "uf_tomador": getattr(nfse_data, "uf_tomador", None),
            "email_tomador": getattr(nfse_data, "email_tomador", None),
            
            # Dados do Serviço
            "codigo_servico": getattr(nfse_data, "codigo_servico", None),
            "codigo_cnae": getattr(nfse_data, "codigo_cnae", None),
            "quantidade": getattr(nfse_data, "quantidade", None),
            "descricao": getattr(nfse_data, "descricao", None),
            "discriminacao": getattr(nfse_data, "descricao", None),
            
            # Dados da Nota
            "numero_nota": getattr(nfse_data, "numero_nota", None),
            "data_emissao": getattr(nfse_data, "data_emissao", None),
            "valor_total_centavos": getattr(nfse_data, "valor_total_centavos", None),
            "valor_liquido_centavos": getattr(nfse_data, "valor_liquido_centavos", None),
            "valor_total": valor_total_str,
            "vencimento_info": vencimento_info,
            
            # Compatibilidade com estrutura anterior
            "municipio_estado_prestador": {"municipio": getattr(nfse_data, "municipio_prestador", None), "estado": getattr(nfse_data, "uf_prestador", None)},
            "id_cnae": None,
            "tipo_documento": classificacao,
            "tipo_nota": classificacao,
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
        "erro_nfse",
        {
            "erro": str(e),
            "pdf_path": pdf_path,
            "filename": filename,
            "email_from": task.payload.get("email_from", ""),
            "email_subject": task.payload.get("email_subject", ""),
            "email_body": task.payload.get("email_body", ""),
            "attachment_index": task.payload.get("attachment_index"),
            "source": task.payload.get("source", "email"),
            "identificador_processo": task.payload.get("identificador_processo", ""),
        }
    )
    print("📤 Task enviada para próxima etapa com erro de extração.")

finally:
    task.complete()
print("🏁 Leitura de nota concluída!")
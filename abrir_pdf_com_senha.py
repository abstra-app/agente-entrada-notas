from pathlib import Path
from typing import Iterable, Dict, List
import pikepdf
from pikepdf import PasswordError
import os
import json
import unicodedata
import re
from dotenv import load_dotenv

load_dotenv()  # Carrega variáveis de ambiente do arquivo .env


def normalizar_texto(texto: str) -> str:
    """
    Normaliza texto removendo acentos, convertendo para minúsculas e removendo caracteres especiais.
    
    Args:
        texto (str): Texto a ser normalizado
        
    Returns:
        str: Texto normalizado
    """
    # Converter para minúsculas
    texto = texto.lower()
    
    # Remover acentos usando unicodedata
    texto = unicodedata.normalize('NFD', texto)
    texto = ''.join(char for char in texto if unicodedata.category(char) != 'Mn')
    
    # Manter apenas letras, números e espaços
    texto = re.sub(r'[^a-z0-9\s]', ' ', texto)
    
    # Normalizar espaços múltiplos para um único espaço
    texto = re.sub(r'\s+', ' ', texto).strip()
    
    return texto

def gerar_senhas_por_email(email_body: str) -> List[str]:
    """
    Gera lista de senhas candidatas baseadas no conteúdo do email.
    Procura por palavras-chave que correspondem às empresas e usa os CNPJs como senhas.
    
    Args:
        email_body (str): Corpo do email para análise
        
    Returns:
        List[str]: Lista de senhas candidatas
    """
    # Carrega o dicionário com informações das empresas da variável de ambiente
    cnpj_razao = {}
    
    
    senhas_candidatas = []
    email_normalizado = normalizar_texto(email_body)
    
    print(f"🔍 Email normalizado (primeiros 300 chars): {email_normalizado[:300]}")
    print(f"📋 Empresas disponíveis: {list(cnpj_razao.keys())}")
    
    # Procurar por cada palavra-chave no email
    for chave, dados in cnpj_razao.items():
        chave_normalizada = normalizar_texto(chave)
        print(f"🔎 Procurando '{chave_normalizada}' no email...")
        if chave_normalizada in email_normalizado:
            print(f"✅ Encontrou '{chave}'!")
            cnpj = dados["cnpj"]
            # Adicionar os primeiros 5 e 6 dígitos do CNPJ
            senhas_candidatas.append(cnpj[:5])  # primeiros 5 dígitos
            senhas_candidatas.append(cnpj[:6])  # primeiros 6 dígitos
    
    # Se não encontrou nenhuma empresa no email, incluir senhas de todas as empresas como fallback
    if not senhas_candidatas:
        print("🔄 Nenhuma empresa específica detectada no email. Incluindo senhas de todas as empresas como fallback.")
        for chave, dados in cnpj_razao.items():
            cnpj = dados["cnpj"]
            senhas_candidatas.append(cnpj[:5])  # primeiros 5 dígitos
            senhas_candidatas.append(cnpj[:6])  # primeiros 6 dígitos
    
    print(f"📝 Senhas candidatas antes da deduplicação: {senhas_candidatas}")
    
    # Remover duplicatas mantendo a ordem
    senhas_unicas = []
    for senha in senhas_candidatas:
        if senha not in senhas_unicas:
            senhas_unicas.append(senha)
    
    print(f"🎯 Senhas finais geradas: {senhas_unicas}")
    return senhas_unicas

def verificar_pdf_protegido(filepath: str) -> bool:
    """
    Verifica se um PDF é protegido por senha.
    
    Args:
        filepath (str): Caminho para o arquivo PDF
        
    Returns:
        bool: True se protegido por senha, False se não protegido ou se houver erro
    """
    path = Path(filepath)
    
    # Verificar se o arquivo existe
    if not path.exists():
        return False
    
    # Tentar abrir sem senha
    try:
        with pikepdf.open(str(path)):
            # Conseguiu abrir sem senha - não está protegido
            return False
    except PasswordError:
        # Precisa de senha - está protegido
        return True
    except Exception:
        # Erro inesperado - considera como não protegido
        return False

def try_pdf_passwords_pikepdf(filepath: str,
                              passwords: Iterable[str],
                              replace_original: bool = True) -> Dict:
    """
    Usa pikepdf para tentar abrir PDF protegido por senha e substitui o arquivo original sem senha.
    
    Args:
        filepath (str): Caminho para o arquivo PDF
        passwords (Iterable[str]): Lista de senhas para tentar
        replace_original (bool): Se True, substitui o arquivo original. Se False, apenas testa.
    
    Returns:
        Dict: Resultado da operação com informações sobre sucesso/falha
    """
    path = Path(filepath)
    if not path.exists():
        return {"protected": False, "success": False, "password": None,
                "method": None, "decrypted_path": None,
                "details": f"Arquivo não encontrado: {filepath}"}
    
    # Verificar se é um arquivo válido e legível
    try:
        file_size = path.stat().st_size
        print(f"📄 Arquivo PDF: {path.name} ({file_size} bytes)")
        if file_size == 0:
            return {"protected": False, "success": False, "password": None,
                    "method": None, "decrypted_path": None,
                    "details": f"Arquivo está vazio: {filepath}"}
    except Exception as e:
        print(f"⚠️ Erro ao verificar arquivo: {e}")
        return {"protected": False, "success": False, "password": None,
                "method": None, "decrypted_path": None,
                "details": f"Erro ao acessar arquivo: {e}"}

    # checagem rápida: tentar abrir sem senha
    try:
        print(f"🔓 Tentando abrir PDF sem senha...")
        with pikepdf.open(str(path)):
            # abriu sem senha - já está desbloqueado
            print(f"✅ PDF abriu sem senha!")
            return {"protected": False, "success": True, "password": None,
                    "method": "pikepdf", "decrypted_path": str(path),
                    "details": "PDF não protegido (já está sem senha)."}
    except PasswordError as e:
        # protegido — vamos tentar senhas
        print(f"🔐 PDF está protegido por senha: {e}")
        pass
    except Exception as e:
        print(f"❌ Erro crítico ao abrir PDF: {e}")
        return {"protected": None, "success": False, "password": None,
                "method": "pikepdf", "decrypted_path": None,
                "details": f"Erro ao testar abertura sem senha: {e}"}

    # tenta senhas - testar várias variações de tipos
    senhas_para_testar = []
    
    # Adicionar senhas comuns primeiro
    senhas_comuns = ["", "123456", "000000", "1234", "0000"]
    for senha_comum in senhas_comuns:
        senhas_para_testar.append(senha_comum)
    
    # Tentar senhas baseadas no nome do arquivo
    nome_arquivo = path.stem  # nome sem extensão
    senhas_para_testar.append(nome_arquivo)
    senhas_para_testar.append(nome_arquivo.lower())
    senhas_para_testar.append(nome_arquivo.upper())
    
    # Extrair números do nome do arquivo
    import re
    numeros_no_nome = re.findall(r'\d+', nome_arquivo)
    for num in numeros_no_nome:
        senhas_para_testar.append(num)
    
    for pw in passwords:
        pw_str = str(pw)
        senhas_para_testar.append(pw_str)  # como string
        if pw_str.isdigit():
            senhas_para_testar.append(int(pw_str))  # como int se for numérico
            senhas_para_testar.append(pw_str.encode('utf-8'))  # como bytes
            
            # Adicionar variações comuns do CNPJ
            if len(pw_str) >= 4:
                senhas_para_testar.append(pw_str[:4])  # primeiros 4 dígitos
                senhas_para_testar.append(pw_str[:6])  # primeiros 6 dígitos
                senhas_para_testar.append(pw_str[:8])  # primeiros 8 dígitos
    
    # Remover duplicatas mantendo ordem
    senhas_unicas_teste = []
    for senha in senhas_para_testar:
        if senha not in senhas_unicas_teste:
            senhas_unicas_teste.append(senha)
    
    print(f"🔐 Testando {len(senhas_unicas_teste)} variações de senhas")
    
    for i, pw in enumerate(senhas_unicas_teste):
        try:
            # Converter senha para string (pikepdf só aceita strings)
            senha_str = str(pw) if not isinstance(pw, bytes) else pw.decode('utf-8')
            print(f"🔑 [{i+1}/{len(senhas_unicas_teste)}] Tentando senha: {repr(senha_str)} (original: {repr(pw)})")
            with pikepdf.open(str(path), password=senha_str, allow_overwriting_input=True) as pdf:
                print(f"✅ SUCESSO! Senha correta: {repr(senha_str)}")
                if replace_original:
                    # Substitui o arquivo original com a versão sem senha
                    pdf.save(str(path))
                    out_path = str(path)
                else:
                    out_path = None
                return {"protected": True, "success": True, "password": senha_str,
                        "method": "pikepdf", "decrypted_path": out_path,
                        "details": "Senha correta — PDF desbloqueado com sucesso."}
        except PasswordError as e:
            print(f"❌ Senha incorreta: {repr(senha_str)} - {e}")
            continue
        except Exception as e:
            print(f"⚠️ Erro inesperado com senha {repr(senha_str)}: {e}")
            continue

    return {"protected": True, "success": False, "password": None,
            "method": "pikepdf", "decrypted_path": None,
            "details": "Nenhuma senha da lista funcionou (pikepdf)."}

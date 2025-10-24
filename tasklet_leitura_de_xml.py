# tasklet_extrair_dados_xml_generico.py
import re
import logging
from pathlib import Path
from typing import Any, Iterable
from functools import lru_cache
import xml.etree.ElementTree as ET
import time

from abstra.tasks import get_trigger_task, send_task

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

print("🧾 Tasklet de extração de dados (genérico) iniciado...")

# =============== Constantes ===============
MAX_FILE_SIZE = 50 * 1024 * 1024  # 50MB
ALLOWED_EXTENSIONS = {'.xml', '.nfe', '.nfse', '.txt'}

# Compilar regex uma vez para melhor performance
DIGIT_PATTERN = re.compile(r"\D+")
ENCODING_PATTERN = re.compile(br'encoding=[\"\'].*?[\"\']')
BR_NUMBER_PATTERN = re.compile(r"\d{1,3}(\.\d{3})*,\d+")
CLEAN_NUMBER_PATTERN = re.compile(r"[^0-9\.\-]")

# =============== Utilidades básicas ===============

def validate_file_path(file_path: str | Path) -> Path:
    """Valida se o arquivo existe e é válido para processamento."""
    if not file_path:
        raise ValueError("Caminho do arquivo não fornecido")
    
    path = Path(file_path)
    
    if not path.exists():
        raise FileNotFoundError(f"Arquivo não encontrado: {file_path}")
    
    if not path.is_file():
        raise ValueError(f"Caminho não aponta para um arquivo: {file_path}")
    
    if path.suffix.lower() not in ALLOWED_EXTENSIONS:
        logger.warning(f"Extensão não padrão para XML: {path.suffix}")
    
    try:
        file_size = path.stat().st_size
        if file_size > MAX_FILE_SIZE:
            raise ValueError(f"Arquivo muito grande: {file_size} bytes (máximo: {MAX_FILE_SIZE})")
        
        if file_size == 0:
            raise ValueError("Arquivo está vazio")
            
        logger.debug(f"Arquivo validado: {file_size} bytes")
    except OSError as e:
        raise RuntimeError(f"Erro ao acessar informações do arquivo: {e}")
    
    return path

@lru_cache(maxsize=1000)
def localname(tag: str) -> str:
    """Cache para melhorar performance na extração de localname."""
    return tag.split('}', 1)[1] if '}' in tag else tag

def load_xml_lenient(path: str | Path) -> ET.Element:
    """Carrega XML com tratamento robusto de encoding e erros."""
    path = validate_file_path(path)
    
    try:
        data = path.read_bytes()
        logger.debug(f"Arquivo lido: {len(data)} bytes")
    except (OSError, IOError, PermissionError) as e:
        raise RuntimeError(f"Erro ao ler arquivo {path}: {e}")
    
    # Tentativa 1: Parse direto
    try:
        return ET.fromstring(data)
    except ET.ParseError as e:
        logger.warning(f"Parse XML inicial falhou, tentando corrigir encoding: {e}")
    
    # Tentativa 2: Corrigir encoding no header
    try:
        data_fixed = ENCODING_PATTERN.sub(b'encoding="utf-8"', data, count=1)
        return ET.fromstring(data_fixed)
    except ET.ParseError as e:
        logger.warning(f"Correção de encoding falhou, tentando decodificação latin-1: {e}")
    
    # Tentativa 3: Forçar latin-1 -> utf-8
    try:
        txt = data.decode('latin-1', errors='ignore')
        if not txt.strip():
            raise ValueError("Arquivo contém apenas caracteres inválidos")
        
        txt_fixed = re.sub(r'encoding=[\"\'].*?[\"\']', 'encoding="utf-8"', txt, count=1)
        return ET.fromstring(txt_fixed.encode('utf-8'))
    except (ET.ParseError, UnicodeError, LookupError) as e:
        raise RuntimeError(f"Não foi possível fazer parse do XML após todas as tentativas: {e}")
    except Exception as e:
        logger.error(f"Erro inesperado no parse XML: {e}")
        raise RuntimeError(f"Erro crítico no processamento do XML: {e}")

def iter_by_local(root: ET.Element, name: str):
    """Itera por elementos com nome local específico (case-insensitive)."""
    name_l = name.lower()
    for el in root.iter():
        if localname(el.tag).lower() == name_l:
            yield el

def only_digits(s: str | None) -> str | None:
    """Extrai apenas dígitos com validação robusta."""
    if not s: 
        return None
    
    try:
        result = DIGIT_PATTERN.sub("", str(s))
        return result if result else None
    except (TypeError, AttributeError) as e:
        logger.warning(f"Erro ao extrair dígitos de '{s}': {e}")
        return None

def validate_cnpj(cnpj: str | None) -> bool:
    """Validação básica de CNPJ."""
    if not cnpj:
        return False
    
    digits = only_digits(cnpj)
    if not digits or len(digits) != 14:
        return False
    
    # Verificação básica de padrões inválidos
    if digits == digits[0] * 14:  # Todos os dígitos iguais
        return False
    
    return True

def validate_email(email: str | None) -> bool:
    """Validação básica de email."""
    if not email:
        return False
    
    email = email.strip()
    if len(email) < 5:  # Mínimo a@b.c
        return False
    
    return '@' in email and '.' in email.split('@')[-1]

def parse_number_br(val: str | None) -> float | None:
    """Parse de números brasileiros com tratamento robusto de erros."""
    if not val:
        return None
    
    try:
        s = str(val).strip()
        if not s:
            return None
        
        # Formato brasileiro (1.234.567,89)
        if BR_NUMBER_PATTERN.fullmatch(s):
            s = s.replace(".", "").replace(",", ".")
        
        # Limpar caracteres não numéricos (exceto . e -)
        s = CLEAN_NUMBER_PATTERN.sub("", s)
        
        if not s or s in ['.', '-', '-.']:
            return None
            
        result = float(s)
        
        # Validação de sanidade para valores monetários
        if abs(result) > 1e12:  # 1 trilhão
            logger.warning(f"Valor monetário suspeito (muito alto): {result}")
        elif result < 0:
            logger.warning(f"Valor monetário negativo: {result}")
        
        return result
        
    except (ValueError, OverflowError, TypeError) as e:
        logger.warning(f"Erro ao converter número '{val}': {e}")
        return None

def join_addr(parts):
    """Une partes de endereço com validação."""
    if not parts:
        return None
    
    try:
        parts = [p.strip() for p in parts if p and str(p).strip()]
        return ", ".join(parts) if parts else None
    except (TypeError, AttributeError) as e:
        logger.warning(f"Erro ao juntar endereço: {e}")
        return None

@lru_cache(maxsize=500)
def _find_text_by_path_cached(xml_str: str, path: str) -> str | None:
    """Versão cached da busca por path (para elementos que não mudam)."""
    try:
        root = ET.fromstring(xml_str)
        return _find_text_by_path_internal(root, path)
    except ET.ParseError:
        return None

def _find_text_by_path_internal(root: ET.Element, path: str) -> str | None:
    """Implementação interna da busca por path (case-insensitive, ignora namespaces)."""
    segs = [p for p in path.split("/") if p]
    if not segs: 
        return None

    def lname(el): return localname(el.tag).lower()

    first, rest = segs[0].lower(), [s.lower() for s in segs[1:]]
    # tenta iniciar a partir de QUALQUER nó que case com o primeiro segmento
    for start in root.iter():
        if lname(start) != first:
            continue
        node = start
        ok = True
        for seg in rest:
            found = next((d for d in node if lname(d) == seg), None)
            if not found:
                ok = False
                break
            node = found
        if ok and node.text and node.text.strip():
            return node.text.strip()
    return None

# Busca por caminho "A/B/C" a partir de qualquer A
def find_text_by_path_anywhere(root: ET.Element, path: str) -> str | None:
    """Busca otimizada por path XML (case-insensitive, ignora namespaces)."""
    return _find_text_by_path_internal(root, path)

# Busca preferindo um "nó pessoa" (Prestador/Tomador)
def get_person_node(root: ET.Element, candidates: Iterable[str]) -> ET.Element | None:
    """Busca nó de pessoa com cache de candidatos (case-insensitive)."""
    for c in candidates:
        el = next(iter_by_local(root, c), None)
        if el is not None:
            return el
    return None

def find_under(node: ET.Element | None, names_or_paths: Iterable[str]) -> str | None:
    """Busca otimizada em sub-árvore (case-insensitive)."""
    if node is None: 
        return None

    def lname(el): return localname(el.tag).lower()

    for spec in names_or_paths:
        try:
            if "/" in spec:
                res = _find_text_by_path_internal(node, spec)
                if res: 
                    return res
            else:
                name = spec.strip().lower()
                for el in node.iter():
                    if lname(el) == name and el.text and el.text.strip():
                        return el.text.strip()
        except Exception as e:
            logger.debug(f"Erro na busca '{spec}': {e}")
            continue
    return None

# =============== Detecção de tipo ===============

def extract_namespace_info(root: ET.Element) -> dict[str, str]:
    """Extrai informações de namespace do XML."""
    namespaces = {}
    
    # Namespace do elemento raiz
    if root.tag.startswith('{'):
        ns_end = root.tag.find('}')
        namespaces['root'] = root.tag[1:ns_end]
    
    # Outros namespaces declarados
    for key, value in root.attrib.items():
        if key.startswith('xmlns'):
            prefix = key.split(':', 1)[1] if ':' in key else 'default'
            namespaces[prefix] = value
    
    return namespaces

def detect_tipo(root: ET.Element) -> str:
    """Detecção robusta focada em NFe, CTe, NFSe e RPS."""
    rn = localname(root.tag).lower()
    names = set(localname(el.tag).lower() for el in root.iter())
    ns_info = extract_namespace_info(root)

    # 1. ROOT TAG
    if rn == "nfeproc":
        return "nfe"
    if rn == "cteproc": 
        return "cte"
    
    # 2. Por namespace
    for ns_value in ns_info.values():
        nsl = str(ns_value).lower()
        if 'portalfiscal.inf.br/nfe' in nsl:
            return 'nfe'
        elif 'portalfiscal.inf.br/cte' in nsl:
            return 'cte'
        elif any(pattern in nsl for pattern in ['nfse', 'servicos', 'iss', 'prefeitura']):
            return 'nfse'  # cobre prefeitura.sp.gov.br/nfe também
    
    # 3. Conteúdo (fallback)
    nfe_indicators = {
        'nfe', 'infnfe', 'nfeprocessada', 'processonfe', 'protocolonfe',
        'nferetorno', 'nferesultado'
    }
    if any(tag in names for tag in nfe_indicators):
        return 'nfe'
    
    cte_indicators = {
        'cte', 'infcte', 'cteprocessado', 'processocte', 'protocolocte',
        'cteretorno', 'cteresultado'
    }
    if any(tag in names for tag in cte_indicators):
        return 'cte'
    
    nfse_indicators = {
        'prestadorservico', 'tomadorservico', 'servico', 'infnfse', 'nfse',
        'prestador', 'tomador',
        'declaracaoprestacaoservico', 'declaracaoservico', 
        'compnfse', 'consultanfse', 'consultanfseresposta',
        'gerarnfse', 'gerarnfseenvio', 'gerarnfseresposta',
        'substituirnfse', 'substituirnfseenvio',
        'cancelarnfse', 'cancelarnfseenvio',
        'loterps', 'lote', 'listanfse', 'listaservicos',
        'enviarlote', 'enviarloterps', 'enviarloterpsenvio',
        'consultarlote', 'consultarloterps',
        'nfsecancelamento', 'nfsesubstituicao',
        'dadosservico', 'dadosnfse', 'informacaoservico',
        'issqn', 'issretido', 'valoriss', 'aliquotaiss',
        'requisicao', 'resposta', 'soap', 'envelope'
    }
    rps_indicators = {'rps', 'recibo', 'reciboservico', 'reciborps', 'identrps'}

    nfse_found = any(indicator in names for indicator in nfse_indicators)
    rps_found = any(indicator in names for indicator in rps_indicators)
    
    if nfse_found:
        if rps_found and not any(processed in names for processed in {'nfse', 'notafiscal', 'numeronotafiscal'}):
            return 'rps'
        return 'nfse'
    
    if rps_found or rn.startswith('enviarloterps'):
        return 'rps'
    
    has_cnpj = any('cnpj' in name for name in names)
    has_valor = any(term in names for term in ['valor', 'preco', 'total'])
    has_service_or_note = any(term in names for term in ['servico', 'nota', 'fiscal', 'documento'])
    
    if has_cnpj and has_valor and has_service_or_note:
        return 'nfse'
    
    return 'desconhecido'

def tipo_nota_canon(tipo_documento: str | None) -> str | None:
    """Mapeamento canônico focado nos tipos suportados."""
    if tipo_documento in {"nfe", "cte", "nfse"}: 
        return tipo_documento
    if tipo_documento == "rps": 
        return "nfse"
    return None

# =============== Extratores por tipo ===============

def parse_nfse_generic(root: ET.Element) -> dict[str, Any]:
    """Extrator genérico de NFS-e, cobrindo ABRASF, Prefeitura SP e xmlNfpse (Floripa)."""
    prest = get_person_node(root, ["PrestadorServico","Prestador"])
    tom   = get_person_node(root, ["TomadorServico","Tomador"])

    # ------- Prestador -------
    cnpj_prest = (
        find_under(prest, ["IdentificacaoPrestador/Cnpj", "Cnpj", "CpfCnpj/Cnpj", "cnpjPrestador"])
        or find_text_by_path_anywhere(root, "CPFCNPJPrestador/CNPJ")
        or find_text_by_path_anywhere(root, "cnpjPrestador")          # FLORIPA flat
    )

    razao_prest = (
        find_under(prest, ["RazaoSocial", "NomeFantasia", "razaoSocialPrestador"])
        or find_text_by_path_anywhere(root, "RazaoSocialPrestador")   # SP/FLORIPA flat
        or find_text_by_path_anywhere(root, "razaoSocialPrestador")   # case-insensitive já ajuda, mas deixo explícito
    )

    # Endereço/município/UF do prestador
    endnode = None
    if prest is not None:
        endnode = next((el for el in prest.iter()
                        if localname(el.tag).lower() in ("endereco","enderecoprestador","enderecoemit")), None)
    if endnode is None:
        endnode = next((el for el in root.iter() if localname(el.tag).lower() == "enderecoprestador"), None)

    municipio_prest = None
    uf_prest = None
    if endnode is not None:
        municipio_prest = find_under(endnode, ["Cidade","xMun","NomeMunicipioPrestador","nomeMunicipioPrestador"])
        uf_prest        = find_under(endnode, ["Uf","UF","ufPrestador"])
    # FLORIPA: nomeMunicipioPrestador/ufPrestador vêm flat
    if not municipio_prest:
        municipio_prest = (
            find_text_by_path_anywhere(root, "nomeMunicipioPrestador")
            or find_text_by_path_anywhere(root, "Cidade")
            or find_text_by_path_anywhere(root, "codigoMunicipioPrestador")
            or find_text_by_path_anywhere(root, "nomeMunicipioPrestador")
        )
    if not uf_prest:
        uf_prest = (
            find_text_by_path_anywhere(root, "ufPrestador")
            or find_text_by_path_anywhere(root, "Uf")
            or find_text_by_path_anywhere(root, "UF")
        )

    email_prest = (
        find_under(prest, ["Contato/Email", "Email", "emailPrestador"])
        or find_text_by_path_anywhere(root, "EmailPrestador")         # SP/FLORIPA flat
        or find_text_by_path_anywhere(root, "emailPrestador")
    )

    # ------- Tomador -------
    cnpj_tom = (
        find_under(tom, ["IdentificacaoTomador/Cnpj", "CpfCnpj/Cnpj", "Cnpj"])
        or find_text_by_path_anywhere(root, "CPFCNPJTomador/CNPJ")
        or find_text_by_path_anywhere(root, "identificacaoTomador")   # FLORIPA (CNPJ do tomador)
    )
    razao_tom = (
        find_under(tom, ["RazaoSocial", "NomeFantasia"])
        or find_text_by_path_anywhere(root, "RazaoSocialTomador")     # SP/FLORIPA flat
        or find_text_by_path_anywhere(root, "razaoSocialTomador")
    )

    # ------- Número / Identificação -------
    numero_nota = (
        find_text_by_path_anywhere(root, "CompNfse/Nfse/InfNfse/Numero")
        or find_text_by_path_anywhere(root, "Nfse/InfNfse/Numero")
        or find_text_by_path_anywhere(root, "InfNfse/Numero")
        or find_text_by_path_anywhere(root, "NumeroNfse")
        or find_text_by_path_anywhere(root, "NumeroNfe")
        or find_text_by_path_anywhere(root, "NumeroNFe")
        or find_text_by_path_anywhere(root, "Numero")
        or find_text_by_path_anywhere(root, "identificacao")          # FLORIPA flat
        or find_text_by_path_anywhere(root, "numeroAEDF")             # FLORIPA (autorização)
    )
    # Opcional: se tiver AEDF + Série, compõe um código útil
    if not numero_nota:
        num_aedf  = find_text_by_path_anywhere(root, "numeroAEDF")
        num_serie = find_text_by_path_anywhere(root, "numeroSerie")
        if num_aedf and num_serie:
            numero_nota = f"{num_aedf}/{num_serie}"

    # ------- Serviço / Códigos -------
    codigo_serv = (
        find_text_by_path_anywhere(root, "Servico/ItemListaServico")
        or find_text_by_path_anywhere(root, "Servico/CodigoServico")
        or find_text_by_path_anywhere(root, "ItemListaServico")
        or find_text_by_path_anywhere(root, "CodigoServico")
        or find_text_by_path_anywhere(root, "cfps")                   # FLORIPA: CFPS
    )

    codigo_cnae = (
        find_text_by_path_anywhere(root, "Servico/CodigoCnae")
        or find_text_by_path_anywhere(root, "CodigoCNAE")
        or find_text_by_path_anywhere(root, "CodigoCnae")
        or find_text_by_path_anywhere(root, "codigoCNAE")             # FLORIPA item
    )
    id_cnae = (
        find_text_by_path_anywhere(root, "Servico/IdCNAE")
        or find_text_by_path_anywhere(root, "IdCNAE")
        or find_text_by_path_anywhere(root, "idCNAE")
        or find_text_by_path_anywhere(root, "idCNAE")                 # FLORIPA item
    )

    discriminacao = (
        find_text_by_path_anywhere(root, "Servico/Discriminacao")
        or find_text_by_path_anywhere(root, "Discriminacao")
        or find_text_by_path_anywhere(root, "DescricaoServico")
        or find_text_by_path_anywhere(root, "descricaoServico")
        or find_text_by_path_anywhere(root, "dadosAdicionais")        # FLORIPA flat
    )

    quantidade = parse_number_br(
        find_text_by_path_anywhere(root, "Servico/QuantidadeServico")
        or find_text_by_path_anywhere(root, "QuantidadeServico")
        or find_text_by_path_anywhere(root, "Quantidade")
        or find_text_by_path_anywhere(root, "quantidade")             # FLORIPA item
    )

    # ------- Endereço prestador (CEP, bairro, endereço completo) -------
    cep_prest = None
    bairro_prest = None
    endereco_prest = None
    inscricao_municipal_prest = None
    
    if endnode is not None:
        cep_prest = find_under(endnode, ["Cep","CEP","cepPrestador"])
        bairro_prest = find_under(endnode, ["Bairro","bairroPrestador"])
        logradouro = find_under(endnode, ["Logradouro","Endereco","logradouroPrestador"])
        numero = find_under(endnode, ["Numero","numeroPrestador"])
        
        partes = []
        if logradouro: partes.append(logradouro)
        if numero: partes.append(numero)
        if bairro_prest: partes.append(f"- {bairro_prest}")
        if cep_prest: partes.append(f"- CEP: {cep_prest}")
        endereco_prest = " ".join(partes) if partes else None
    
    if not cep_prest:
        cep_prest = find_text_by_path_anywhere(root, "cepPrestador") or find_text_by_path_anywhere(root, "CEP")
    if not bairro_prest:
        bairro_prest = find_text_by_path_anywhere(root, "bairroPrestador") or find_text_by_path_anywhere(root, "Bairro")
    
    inscricao_municipal_prest = (
        find_under(prest, ["InscricaoMunicipal","inscricaoMunicipalPrestador"])
        or find_text_by_path_anywhere(root, "InscricaoMunicipalPrestador")
    )
    
    # ------- Endereço tomador (UF, CEP, bairro, endereço, email) -------
    endnode_tom = None
    if tom is not None:
        endnode_tom = next((el for el in tom.iter() if localname(el.tag).lower() in ("endereco","enderecotomador")), None)
    if endnode_tom is None:
        endnode_tom = next((el for el in root.iter() if localname(el.tag).lower() == "enderecotomador"), None)
    
    uf_tom = None
    cep_tom = None
    bairro_tom = None
    endereco_tom = None
    email_tom = None
    
    if endnode_tom is not None:
        uf_tom = find_under(endnode_tom, ["Uf","UF","ufTomador"])
        cep_tom = find_under(endnode_tom, ["Cep","CEP","cepTomador"])
        bairro_tom = find_under(endnode_tom, ["Bairro","bairroTomador"])
        logradouro_tom = find_under(endnode_tom, ["Logradouro","Endereco","logradouroTomador"])
        numero_tom = find_under(endnode_tom, ["Numero","numeroTomador"])
        
        partes_tom = []
        if logradouro_tom: partes_tom.append(logradouro_tom)
        if numero_tom: partes_tom.append(numero_tom)
        if bairro_tom: partes_tom.append(f"- {bairro_tom}")
        if cep_tom: partes_tom.append(f"- CEP: {cep_tom}")
        endereco_tom = " ".join(partes_tom) if partes_tom else None
    
    if not uf_tom:
        uf_tom = find_text_by_path_anywhere(root, "ufTomador") or find_text_by_path_anywhere(root, "Uf")
    if not cep_tom:
        cep_tom = find_text_by_path_anywhere(root, "cepTomador") or find_text_by_path_anywhere(root, "Cep")
    if not bairro_tom:
        bairro_tom = find_text_by_path_anywhere(root, "bairroTomador") or find_text_by_path_anywhere(root, "Bairro")
    
    email_tom = (
        find_under(tom, ["Contato/Email", "Email", "emailTomador"])
        or find_text_by_path_anywhere(root, "EmailTomador")
    )
    
    # ------- Data de emissão -------
    data_emissao = (
        find_text_by_path_anywhere(root, "CompNfse/Nfse/InfNfse/DataEmissao")
        or find_text_by_path_anywhere(root, "DataEmissao")
        or find_text_by_path_anywhere(root, "dataEmissao")
        or find_text_by_path_anywhere(root, "dhEmi")
    )
    if data_emissao and len(data_emissao) > 10:
        data_emissao = data_emissao[:10]

    # ------- Valor total e líquido -------
    valor_total = parse_number_br(
        find_text_by_path_anywhere(root, "Servico/Valores/ValorServicos")
        or find_text_by_path_anywhere(root, "ValorTotalServicos")
        or find_text_by_path_anywhere(root, "ValorServicos")
        or find_text_by_path_anywhere(root, "ValorTotal")
    )
    
    valor_liquido = parse_number_br(
        find_text_by_path_anywhere(root, "Servico/Valores/ValorLiquidoNfse")
        or find_text_by_path_anywhere(root, "ValorLiquidoNfse")
        or find_text_by_path_anywhere(root, "ValorLiquido")
    )

    return {
        "cnpj_prestador": only_digits(cnpj_prest),
        "razao_social_prestador": razao_prest,
        "municipio_prestador": municipio_prest,
        "uf_prestador": uf_prest,
        "cep_prestador": only_digits(cep_prest) if cep_prest else None,
        "bairro_prestador": bairro_prest,
        "endereco_prestador": endereco_prest,
        "inscricao_municipal_prestador": inscricao_municipal_prest,
        "email_prestador": email_prest,
        "cnpj_tomador": only_digits(cnpj_tom),
        "razao_social_tomador": razao_tom,
        "uf_tomador": uf_tom,
        "cep_tomador": only_digits(cep_tom) if cep_tom else None,
        "bairro_tomador": bairro_tom,
        "endereco_tomador": endereco_tom,
        "email_tomador": email_tom,
        "codigo_servico": codigo_serv,
        "codigo_cnae": codigo_cnae,
        "quantidade": quantidade,
        "id_cnae": id_cnae,
        "discriminacao": discriminacao,
        "numero_nota": numero_nota,
        "data_emissao": data_emissao,
        "valor_total": valor_total,
        "valor_liquido": valor_liquido,
    }


def parse_rps(root: ET.Element) -> dict[str, Any]:
    d = parse_nfse_generic(root)
    d["numero_nota"] = None  # RPS não tem NF autorizada
    return d

def parse_nfe(root: ET.Element) -> dict[str, Any]:
    emit = next(iter_by_local(root, "emit"), None)
    dest = next(iter_by_local(root, "dest"), None)

    cnpj_prest = next((el.text.strip() for el in emit.iter() if localname(el.tag)=="CNPJ" and el.text), None) if emit else None
    razao_prest = next((el.text.strip() for el in emit.iter() if localname(el.tag)=="xNome" and el.text), None) if emit else None
    municipio_prest = next((el.text.strip() for el in emit.iter() if localname(el.tag)=="xMun" and el.text), None) if emit else None
    uf_prest        = next((el.text.strip() for el in emit.iter() if localname(el.tag)=="UF" and el.text), None) if emit else None
    email_prest = next((el.text.strip() for el in emit.iter() if localname(el.tag)=="email" and el.text), None) if emit else None

    cnpj_tom = next((el.text.strip() for el in dest.iter() if localname(el.tag)=="CNPJ" and el.text), None) if dest else None
    razao_tom = next((el.text.strip() for el in dest.iter() if localname(el.tag)=="xNome" and el.text), None) if dest else None

    numero_nota = next((el.text.strip() for el in root.iter() if localname(el.tag)=="nNF" and el.text), None)
    valor_total = parse_number_br(next((el.text.strip() for el in root.iter() if localname(el.tag)=="vNF" and el.text), None))

    codigos, descrs, qsum = [], [], 0.0
    for det in iter_by_local(root, "det"):
        prod = next((c for c in det if localname(c.tag)=="prod"), None)
        if not prod: continue
        c = next((e.text.strip() for e in prod.iter() if localname(e.tag)=="cProd" and e.text), None)
        if c: codigos.append(c)
        d = next((e.text.strip() for e in prod.iter() if localname(e.tag)=="xProd" and e.text), None)
        if d: descrs.append(d)
        q = next((e.text.strip() for e in prod.iter() if localname(e.tag)=="qCom" and e.text), None)
        if q:
            try: qsum += float(q)
            except: pass

    discriminacao = " | ".join(descrs)[:1500] if descrs else None
    quantidade = qsum if qsum else None

    return {
        "cnpj_prestador": only_digits(cnpj_prest),
        "razao_social_prestador": razao_prest,
        "municipio_prestador": municipio_prest,
        "uf_prestador": uf_prest,
        "email_prestador": email_prest,
        "cnpj_tomador": only_digits(cnpj_tom),
        "razao_social_tomador": razao_tom,
        "codigo_servico": codigos or None,  # lista de cProd
        "codigo_cnae": None,
        "quantidade": quantidade,
        "id_cnae": None,
        "discriminacao": discriminacao,
        "numero_nota": numero_nota,
        "valor_total": valor_total,
    }

def parse_cte(root: ET.Element) -> dict[str, Any]:
    emit = next(iter_by_local(root, "emit"), None)
    dest = next(iter_by_local(root, "dest"), None)

    cnpj_prest = next((el.text.strip() for el in emit.iter() if localname(el.tag)=="CNPJ" and el.text), None) if emit else None
    razao_prest = next((el.text.strip() for el in emit.iter() if localname(el.tag)=="xNome" and el.text), None) if emit else None
    municipio_prest = next((el.text.strip() for el in emit.iter() if localname(el.tag)=="xMun" and el.text), None) if emit else None
    uf_prest        = next((el.text.strip() for el in emit.iter() if localname(el.tag)=="UF" and el.text), None) if emit else None
    email_prest = next((el.text.strip() for el in emit.iter() if localname(el.tag)=="email" and el.text), None) if emit else None

    cnpj_tom = next((el.text.strip() for el in dest.iter() if localname(el.tag)=="CNPJ" and el.text), None) if dest else None
    razao_tom = next((el.text.strip() for el in dest.iter() if localname(el.tag)=="xNome" and el.text), None) if dest else None

    discriminacao = next((el.text.strip() for el in root.iter() if localname(el.tag)=="xObs" and el.text), None)
    numero_nota   = next((el.text.strip() for el in root.iter() if localname(el.tag)=="nCT" and el.text), None)
    valor_total   = parse_number_br(next((el.text.strip() for el in root.iter() if localname(el.tag)=="vTPrest" and el.text), None))

    return {
        "cnpj_prestador": only_digits(cnpj_prest),
        "razao_social_prestador": razao_prest,
        "municipio_prestador": municipio_prest,
        "uf_prestador": uf_prest,
        "email_prestador": email_prest,
        "cnpj_tomador": only_digits(cnpj_tom),
        "razao_social_tomador": razao_tom,
        "codigo_servico": None,
        "codigo_cnae": None,
        "quantidade": None,
        "id_cnae": None,
        "discriminacao": discriminacao,
        "numero_nota": numero_nota,
        "valor_total": valor_total,
    }

def validate_extracted_data(dados: dict[str, Any], tipo_documento: str) -> dict[str, Any]:
    """Valida e melhora dados extraídos."""
    warnings = []
    
    # Validar CNPJ do prestador
    cnpj_prestador = dados.get("cnpj_prestador")
    if cnpj_prestador and not validate_cnpj(cnpj_prestador):
        warnings.append(f"CNPJ prestador inválido: {cnpj_prestador}")
        logger.warning(f"CNPJ prestador inválido: {cnpj_prestador}")
    
    # Validar CNPJ do tomador
    cnpj_tomador = dados.get("cnpj_tomador")
    if cnpj_tomador and not validate_cnpj(cnpj_tomador):
        warnings.append(f"CNPJ tomador inválido: {cnpj_tomador}")
        logger.warning(f"CNPJ tomador inválido: {cnpj_tomador}")
    
    # Validar email
    email_prestador = dados.get("email_prestador")
    if email_prestador and not validate_email(email_prestador):
        warnings.append(f"Email prestador inválido: {email_prestador}")
        logger.warning(f"Email prestador inválido: {email_prestador}")
    
    # Validar valor total
    valor_total = dados.get("valor_total")
    if valor_total is not None:
        if valor_total < 0:
            warnings.append(f"Valor total negativo: {valor_total}")
        elif valor_total == 0:
            warnings.append("Valor total é zero")
        elif valor_total > 1000000:  # 1 milhão
            warnings.append(f"Valor total muito alto: {valor_total}")
    
    # Verificar campos críticos por tipo
    critical_fields = {
        'nfe': ['cnpj_prestador', 'numero_nota', 'valor_total'],
        'cte': ['cnpj_prestador', 'numero_nota', 'valor_total'],
        'nfse': ['cnpj_prestador', 'valor_total'],
        'rps': ['cnpj_prestador']
    }
    
    missing_fields = []
    if tipo_documento in critical_fields:
        for field in critical_fields[tipo_documento]:
            if not dados.get(field):
                missing_fields.append(field)
    
    if missing_fields:
        warnings.append(f"Campos críticos não encontrados: {missing_fields}")
        logger.warning(f"Campos críticos não encontrados para {tipo_documento}: {missing_fields}")
    
    # Limitar tamanho de strings
    for key, value in dados.items():
        if isinstance(value, str) and len(value) > 2000:
            dados[key] = value[:1997] + "..."
            warnings.append(f"Campo '{key}' truncado por ser muito longo")
    
    dados['_validation_warnings'] = warnings
    return dados

def parse_generic(path: str | Path) -> tuple[str, dict[str, Any]]:
    """Parse genérico com tratamento de erros e validação."""
    start_time = time.time()
    
    try:
        root = load_xml_lenient(path)
        processing_time = time.time() - start_time
        logger.info(f"XML carregado em {processing_time:.2f}s")
        
        tipo = detect_tipo(root)
        logger.info(f"Tipo detectado: {tipo}")
        
        if tipo == "nfse":
            dados = parse_nfse_generic(root)
        elif tipo == "rps":
            dados = parse_rps(root)
        elif tipo == "nfe":
            dados = parse_nfe(root)
        elif tipo == "cte":
            dados = parse_cte(root)
        else:
            logger.warning(f"Tipo desconhecido: {tipo}")
            dados = {}
        
        # Adicionar metadados de processamento
        dados['_processing_time'] = time.time() - start_time
        dados['_file_size'] = Path(path).stat().st_size
        
        # Validar dados extraídos
        dados = validate_extracted_data(dados, tipo)
        
        return tipo, dados
        
    except Exception as e:
        logger.error(f"Erro no parse_generic: {e}")
        raise

# =============== Execução (top-level) ===============

def main():
    """Função principal com tratamento robusto de erros."""
    start_time = time.time()
    
    try:
        task = get_trigger_task()
        payload = task.payload if task else {}

        # Extrair parâmetros com fallback
        file_path = payload.get("file_path") or payload.get("xml_path") or payload.get("path")
        filename = payload.get("filename") or (Path(file_path).name if file_path else None)
        email_from = payload.get("email_from", "")
        email_subject = payload.get("email_subject", "")
        identificador_processo = payload.get("identificador_processo", "")

        logger.info(f"Iniciando processamento: {file_path}")
        logger.debug(f"Payload recebido: {payload}")

        # Validação inicial
        if not file_path:
            error_msg = "file_path não fornecido no payload"
            logger.error(error_msg)
            if task: task.complete()
            raise ValueError(error_msg)

        # Validar arquivo antes do processamento
        try:
            validate_file_path(file_path)
        except Exception as e:
            logger.error(f"Arquivo inválido: {e}")
            if task: task.complete()
            raise

        print(f"🗂️ Lendo: {file_path}")

        # Processar XML
        tipo_documento, dados = parse_generic(file_path)
        tipo_nota = tipo_nota_canon(tipo_documento)

        logger.info(f"Documento processado: tipo={tipo_documento}, campos extraídos={len(dados)}")

        # Garantir chaves padronizadas
        wanted = [
            "cnpj_prestador","razao_social_prestador","email_prestador",
            "cnpj_tomador","razao_social_tomador","codigo_servico",
            "codigo_cnae","quantidade","id_cnae","discriminacao",
            "numero_nota","valor_total","municipio_prestador","uf_prestador",
            "cep_prestador","bairro_prestador","endereco_prestador",
            "inscricao_municipal_prestador","uf_tomador","cep_tomador",
            "bairro_tomador","endereco_tomador","email_tomador",
            "data_emissao","valor_liquido"
        ]
        for k in wanted:
            dados.setdefault(k, None)

        # Construir campo municipio_estado_prestador
        municipio_estado = {
            "municipio": dados.get("municipio_prestador"),
            "estado": dados.get("uf_prestador"),
        }
        
        # Converter valores para formato esperado
        valor_total = dados.get("valor_total")
        valor_total_str = str(valor_total) if valor_total is not None else None
        valor_total_centavos = int(valor_total * 100) if valor_total is not None else None
        
        valor_liquido = dados.get("valor_liquido")
        valor_liquido_centavos = int(valor_liquido * 100) if valor_liquido is not None else None
        
        descricao = dados.get("discriminacao")

        # Construir output final no formato esperado
        out = {
            "id_cnae": dados.get("id_cnae"),
            "filename": filename,
            "descricao": descricao,
            "file_path": file_path,
            "tipo_nota": tipo_nota,
            "email_from": email_from,
            "quantidade": dados.get("quantidade"),
            "uf_tomador": dados.get("uf_tomador"),
            "cep_tomador": dados.get("cep_tomador"),
            "codigo_cnae": dados.get("codigo_cnae"),
            "numero_nota": dados.get("numero_nota"),
            "valor_total": valor_total_str,
            "cnpj_tomador": dados.get("cnpj_tomador"),
            "data_emissao": dados.get("data_emissao"),
            "uf_prestador": dados.get("uf_prestador"),
            "cep_prestador": dados.get("cep_prestador"),
            "discriminacao": dados.get("discriminacao"),
            "email_subject": email_subject,
            "email_tomador": dados.get("email_tomador"),
            "bairro_tomador": dados.get("bairro_tomador"),
            "cnpj_prestador": dados.get("cnpj_prestador"),
            "codigo_servico": dados.get("codigo_servico"),
            "tipo_documento": tipo_documento,
            "email_prestador": dados.get("email_prestador"),
            "vencimento_info": None,
            "bairro_prestador": dados.get("bairro_prestador"),
            "endereco_tomador": dados.get("endereco_tomador"),
            "endereco_prestador": dados.get("endereco_prestador"),
            "municipio_prestador": dados.get("municipio_prestador"),
            "razao_social_tomador": dados.get("razao_social_tomador"),
            "valor_total_centavos": valor_total_centavos,
            "identificador_processo": identificador_processo,
            "razao_social_prestador": dados.get("razao_social_prestador"),
            "valor_liquido_centavos": valor_liquido_centavos,
            "municipio_estado_prestador": municipio_estado,
            "inscricao_municipal_prestador": dados.get("inscricao_municipal_prestador"),
            "_processing_time": dados.get("_processing_time"),
            "_file_size": dados.get("_file_size"),
            "_validation_warnings": dados.get("_validation_warnings", [])
        }

        print("✓ Extração concluída. Resumo:")
        for k in [
            "tipo_documento","tipo_nota","cnpj_prestador","razao_social_prestador",
            "email_prestador","cnpj_tomador","razao_social_tomador",
            "numero_nota","valor_total","valor_total_centavos","data_emissao","filename"
        ]:
            print(f"  - {k}: {out.get(k)}")

        # Log de warnings se houver
        warnings = out.get("_validation_warnings", [])
        if warnings:
            print(f"⚠️ Avisos de validação: {len(warnings)}")
            for warning in warnings:
                print(f"   - {warning}")

        total_time = time.time() - start_time
        logger.info(f"Processamento concluído em {total_time:.2f}s")

        # Enviar resultado
        tempo_para_processar_pdfs_segundos = 300
        time.sleep(tempo_para_processar_pdfs_segundos)
        print('Dados nota', out)
        send_task("dados_nota", out)
        print("✅ Task enviada: tipo='dados_nota'.")

        if task: 
            task.complete()
        
        print("🏁 Tasklet concluído.")
        logger.info("Tasklet concluído com sucesso")

    except Exception as e:
        logger.error(f"Erro crítico no tasklet: {e}", exc_info=True)
        print(f"❌ Erro: {e}")
        
        if task:
            task.complete()
        
        raise

main()
# tasklet_baixar_xml.py
import os
import re
import uuid
import unicodedata
import traceback
from pathlib import Path
from urllib.parse import urlparse, unquote

import requests
import xml.etree.ElementTree as ET

from abstra.tasks import get_trigger_task, send_task
from abstra.files import get_persistent_dir

print("⬇️ Tasklet de download de XML iniciado...")

# =========================
# Utilidades
# =========================

def normalize_to_ascii(text: str) -> str:
    text = text.replace('\ufffd', 'A')
    # Normalize to NFKD form and remove combining marks
    nfkd = unicodedata.normalize('NFKD', text)
    return ''.join([c for c in nfkd if not unicodedata.combining(c)])

def normalizar_url(url: str) -> str:
    url = (url or "").strip()
    if url.startswith("www."):
        url = "http://" + url
    return url

def safe_filename(name: str) -> str:
    name = (name or "").strip().replace("\x00", "")
    name = re.sub(r"[\\/:*?\"<>|\r\n]", "_", name)
    return name or f"download_{uuid.uuid4().hex}.xml"

def filename_from_content_disposition(cd: str | None) -> str | None:
    if not cd:
        return None
    m = re.search(r"filename\*\s*=\s*(?:UTF-8''|utf-8'')?([^;]+)", cd, re.IGNORECASE)
    if m:
        return safe_filename(unquote(m.group(1).strip().strip('"\'')))
    m = re.search(r'filename\s*=\s*"([^"]+)"', cd, re.IGNORECASE)
    if m:
        return safe_filename(m.group(1))
    m = re.search(r"filename\s*=\s*([^;]+)", cd, re.IGNORECASE)
    if m:
        return safe_filename(m.group(1).strip().strip('"\''))

def guess_filename_from_url(url: str) -> str:
    parsed = urlparse(url)
    candidate = os.path.basename(parsed.path) or ""
    candidate = candidate.split("?")[0].split("#")[0]
    candidate = safe_filename(unquote(candidate))
    if not candidate:
        candidate = f"download_{uuid.uuid4().hex}.xml"
    if not candidate.lower().endswith(".xml"):
        candidate += ".xml"
    return candidate

def is_xml_content_type(content_type: str | None) -> bool:
    if not content_type:
        return False
    ct = content_type.lower().split(";")[0].strip()
    return ct in {"application/xml", "text/xml"} or ct.endswith("+xml")

def looks_like_xml(head: bytes) -> bool:
    h = head.lstrip()[:200].lower()
    return h.startswith(b"<?xml") or (b"<" in h and b">" in h)

def validate_xml_bytes(data: bytes) -> bool:
    try:
        ET.fromstring(data)
        return True
    except Exception:
        return False

def stream_and_cap(resp: requests.Response, max_bytes: int = 50 * 1024 * 1024) -> bytes:
    chunks = []
    size = 0
    for chunk in resp.iter_content(chunk_size=64 * 1024):
        if not chunk:
            continue
        chunks.append(chunk)
        size += len(chunk)
        if size > max_bytes:
            raise ValueError(f"Arquivo excede limite de {max_bytes // (1024*1024)} MB")
    return b"".join(chunks)

def baixar_xml(url: str, timeout=(10, 30)) -> tuple[Path | None, str | None]:
    """
    Baixa a URL, confirma que o conteúdo é XML (parse real) e salva no storage persistente.
    Retorna (file_path, filename) ou (None, None) se não for XML/erro.
    """
    try:
        url_norm = normalizar_url(url)
        headers = {
            "User-Agent": "Abstra-XML-Downloader/1.0",
            "Accept": "application/xml, text/xml;q=0.9, */*;q=0.8",
        }

        with requests.get(url_norm, headers=headers, stream=True, allow_redirects=True, timeout=timeout) as resp:
            status = resp.status_code
            print(f"↪ GET {url_norm} → {status}")
            if status >= 400:
                print(f"✗ HTTP error {status}")
                return None, None

            content_type = resp.headers.get("Content-Type", "")
            cd = resp.headers.get("Content-Disposition")
            filename = filename_from_content_disposition(cd) or guess_filename_from_url(url_norm)
            print(f"↪ Content-Type: {content_type or 'N/A'} | filename: {filename}")

            data = stream_and_cap(resp, max_bytes=50 * 1024 * 1024)

            # validação de fato (independe de header/extensão)
            xml_valido = validate_xml_bytes(data)
            if not (xml_valido or is_xml_content_type(content_type) or looks_like_xml(data[:2048])):
                print("✗ Não parece XML e falhou a validação. Ignorando.")
                return None, None
            if not xml_valido:
                # Header/sniff sugeriu XML mas parsing falhou → trata como inválido
                print("✗ Conteúdo indicado como XML, mas parsing falhou. Ignorando.")
                return None, None

            if not filename.lower().endswith(".xml"):
                filename += ".xml"

            # Normaliza o nome do arquivo para ASCII antes de salvar
            filename = normalize_to_ascii(filename)
            print(f"↪ Nome normalizado: {filename}")

            persistent_dir = get_persistent_dir()
            persistent_dir.mkdir(parents=True, exist_ok=True)
            file_path = persistent_dir / filename

            if file_path.exists():
                stem, ext = os.path.splitext(filename)
                filename = f"{stem}_{uuid.uuid4().hex[:8]}{ext or '.xml'}"
                file_path = persistent_dir / filename

            with open(file_path, "wb") as f:
                f.write(data)

            print(f"✓ XML salvo no storage persistente: {file_path}")
            return file_path, filename

    except requests.exceptions.Timeout:
        print("✗ Timeout ao baixar o arquivo.")
    except requests.exceptions.SSLError as e:
        print(f"✗ SSL error: {e}")
    except requests.exceptions.RequestException as e:
        print(f"✗ Erro de requisição: {e}")
    except Exception as e:
        print(f"✗ Erro inesperado: {e}\n{traceback.format_exc()}")

    return None, None

def extrair_links(payload: dict) -> list[str]:
    if not isinstance(payload, dict):
        return []
    if "links" in payload and isinstance(payload["links"], list):
        return [str(x) for x in payload["links"] if x]
    if "link" in payload and payload["link"]:
        return [str(payload["link"])]
    return []

# =========================
# Execução (top-level)
# =========================

task = get_trigger_task()
payload = task.payload if task else {}

links = extrair_links(payload)
email_from = payload.get("email_from", "")
email_subject = payload.get("email_subject", "")
identificador_processo = payload.get("identificador_processo", "")
path = payload.get("path")

if path:
    print("Um caminho para o arquivo já existe, pulando para leitura de xml...")
    payload_xml = {
        "file_path": path,
        "email_from": email_from,
        "email_subject": email_subject,
        "identificador_processo": identificador_processo,
        "filename": payload.get("file_path") or (Path(path).name if path else None)
    }
    send_task("arquivo_xml", payload_xml)
    print("Task arquivo xml enviada para Leitura de XML")
    task.complete()
    exit(0)

if not links:
    print("⚠️ Nenhum link recebido no payload ('link' ou 'links'). Encerrando.")
    if task:
        task.complete()
    raise SystemExit()

print(f"🔗 Total de links a processar: {len(links)}")

processados = 0
enviados = 0

for i, link in enumerate(links, start=1):
    print(f"\n[{i}] Processando: {link}")
    file_path, filename = baixar_xml(link)
    processados += 1

    if file_path and filename:
        send_task("arquivo_xml", {
            "xml_path": str(file_path),
            "filename": filename,
            "email_from": email_from,
            "email_subject": email_subject,
            "identificador_processo": identificador_processo,
        })
        enviados += 1
        print(f"✅ Task enviada: tipo='arquivo_xml', xml_path='{file_path.name}'")
    else:
        print("⏭️ Ignorado (não é XML válido ou falhou o download).")

print(f"\n📊 Resumo: processados={processados}, enviados={enviados}")
if task:
    task.complete()
print("🏁 Tasklet concluído.")

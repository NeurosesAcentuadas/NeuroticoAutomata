"""Acesso ao Google Sheets e ao Google Drive com uma conta de serviço.

O JSON da chave da conta de serviço fica no segredo GOOGLE_SERVICE_ACCOUNT_JSON.
A planilha e a pasta de mídia precisam estar compartilhadas com o e-mail
da conta de serviço (client_email no JSON).
"""
import json
import os
import re
import time

import jwt  # PyJWT
import requests

ESCOPOS = " ".join([
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive.readonly",
])
SHEETS = "https://sheets.googleapis.com/v4/spreadsheets"
DRIVE = "https://www.googleapis.com/drive/v3/files"

_token = {"valor": None, "expira": 0}


def _credenciais() -> dict:
    bruto = os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON")
    if not bruto:
        raise RuntimeError("Falta o segredo GOOGLE_SERVICE_ACCOUNT_JSON no GitHub.")
    try:
        return json.loads(bruto)
    except json.JSONDecodeError as e:
        raise RuntimeError("O segredo GOOGLE_SERVICE_ACCOUNT_JSON não é um JSON válido. "
                           "Cole o conteúdo inteiro do arquivo baixado.") from e


def email_da_conta() -> str:
    return _credenciais().get("client_email", "")


def _access_token() -> str:
    if _token["valor"] and time.time() < _token["expira"] - 60:
        return _token["valor"]
    cred = _credenciais()
    agora = int(time.time())
    assinatura = jwt.encode(
        {
            "iss": cred["client_email"],
            "scope": ESCOPOS,
            "aud": cred.get("token_uri", "https://oauth2.googleapis.com/token"),
            "iat": agora,
            "exp": agora + 3600,
        },
        cred["private_key"],
        algorithm="RS256",
        headers={"kid": cred.get("private_key_id")},
    )
    r = requests.post(
        cred.get("token_uri", "https://oauth2.googleapis.com/token"),
        data={"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
              "assertion": assinatura},
        timeout=30,
    )
    if r.status_code != 200:
        raise RuntimeError(f"O Google recusou a conta de serviço: {r.text[:300]}")
    dados = r.json()
    _token.update(valor=dados["access_token"], expira=agora + int(dados.get("expires_in", 3600)))
    return _token["valor"]


def _req(metodo: str, url: str, **kw) -> requests.Response:
    cab = kw.pop("headers", {})
    cab["Authorization"] = f"Bearer {_access_token()}"
    r = requests.request(metodo, url, headers=cab, timeout=kw.pop("timeout", 60), **kw)
    if r.status_code == 403 and "sheets" in url:
        raise RuntimeError(f"Sem acesso à planilha. Compartilhe a planilha como Editor com "
                           f"{email_da_conta()}.")
    if r.status_code in (403, 404) and "drive" in url:
        raise RuntimeError(f"Sem acesso ao arquivo do Drive. Compartilhe a pasta de mídia com "
                           f"{email_da_conta()} (Leitor basta).")
    if r.status_code >= 400:
        raise RuntimeError(f"Google HTTP {r.status_code}: {r.text[:300]}")
    return r


# ---------------- Planilha ----------------

def ler_aba(planilha_id: str, aba: str) -> list[list[str]]:
    r = _req("GET", f"{SHEETS}/{planilha_id}/values/{requests.utils.quote(aba)}",
             params={"valueRenderOption": "FORMATTED_VALUE"})
    return r.json().get("values", [])


def formatar_aba_texto(linhas: list[list[str]]) -> str:
    """Transforma uma aba de instruções em texto corrido para o Gemini.

    Linhas com vários rótulos curtos viram cabeçalho; nas linhas seguintes,
    cada célula sai com o rótulo da coluna entre colchetes.
    """
    saida, rotulos = [], []
    for linha in linhas:
        cel = [str(c).strip() for c in linha]
        cheias = [c for c in cel if c]
        if not cheias:
            rotulos = []
            continue
        if len(cheias) >= 2 and all(len(c) <= 40 for c in cheias):
            rotulos = cel
            saida.append("\n## " + " | ".join(cheias))
            continue
        if len(cheias) == 1:
            saida.append(cheias[0])
            continue
        partes = []
        for i, c in enumerate(cel):
            if not c:
                continue
            rot = rotulos[i] if i < len(rotulos) and rotulos[i] and i > 0 else ""
            partes.append(f"[{rot}] {c}" if rot else c)
        saida.append("\n".join(partes))
    return "\n".join(saida).strip()


def escrever_celulas(planilha_id: str, atualizacoes: list[tuple[str, str]],
                     entrada: str = "RAW") -> None:
    """atualizacoes: [("Posts!H5", "texto"), ...].

    entrada RAW grava como texto puro; USER_ENTERED interpreta como se alguém
    tivesse digitado (usado para datas, que precisam virar data de verdade).
    """
    if not atualizacoes:
        return
    _req("POST", f"{SHEETS}/{planilha_id}/values:batchUpdate", json={
        "valueInputOption": entrada,
        "data": [{"range": faixa, "values": [[valor]]} for faixa, valor in atualizacoes],
    })


# ---------------- Drive ----------------

_RE_ID = [
    re.compile(r"/file/d/([A-Za-z0-9_-]{10,})"),
    re.compile(r"[?&]id=([A-Za-z0-9_-]{10,})"),
    re.compile(r"/d/([A-Za-z0-9_-]{10,})"),
]


def id_do_link(link: str) -> str:
    link = link.strip()
    for padrao in _RE_ID:
        m = padrao.search(link)
        if m:
            return m.group(1)
    if re.fullmatch(r"[A-Za-z0-9_-]{10,}", link):
        return link
    raise RuntimeError(f"Não reconheci o link do Drive: {link[:80]}. Use 'Copiar link' no arquivo.")


def info_arquivo(arquivo_id: str) -> dict:
    r = _req("GET", f"{DRIVE}/{arquivo_id}",
             params={"fields": "id,name,mimeType,size", "supportsAllDrives": "true"})
    return r.json()


def link_publico(arquivo_id: str) -> str:
    """Plano A: link direto de download (funciona se o arquivo estiver público)."""
    return f"https://drive.usercontent.google.com/download?id={arquivo_id}&export=download&confirm=t"


def link_publico_funciona(url: str) -> bool:
    """Confere se o link entrega o arquivo em si, e não uma página de login ou aviso."""
    try:
        r = requests.get(url, headers={"Range": "bytes=0-1023"}, stream=True,
                         allow_redirects=True, timeout=30)
        tipo = r.headers.get("Content-Type", "")
        r.close()
        return r.status_code in (200, 206) and "text/html" not in tipo
    except requests.RequestException:
        return False


def listar_pasta(pasta_id: str, caminho: str = "", profundidade: int = 0) -> list[dict]:
    """Lista os arquivos da pasta e das subpastas (até 4 níveis).

    Cada item traz id, name, mimeType, size, modifiedTime e "pasta" (nome da
    pasta onde está) e "caminho" (pastas desde a raiz).
    """
    arquivos, token = [], None
    while True:
        params = {
            "q": f"'{pasta_id}' in parents and trashed = false",
            "fields": "nextPageToken, files(id,name,mimeType,size,modifiedTime,createdTime)",
            "pageSize": "1000",
            "supportsAllDrives": "true",
            "includeItemsFromAllDrives": "true",
        }
        if token:
            params["pageToken"] = token
        dados = _req("GET", DRIVE, params=params).json()
        for f in dados.get("files", []):
            if f["mimeType"] == "application/vnd.google-apps.folder":
                if profundidade < 4:
                    arquivos += listar_pasta(f["id"], f"{caminho}/{f['name']}".strip("/"),
                                             profundidade + 1)
                continue
            f["pasta"] = caminho.split("/")[-1] if caminho else ""
            f["pasta_id"] = pasta_id
            f["caminho"] = caminho
            arquivos.append(f)
        token = dados.get("nextPageToken")
        if not token:
            return arquivos


def baixar(arquivo_id: str) -> bytes:
    """Plano B: baixa o arquivo pela conta de serviço (funciona mesmo se não estiver público)."""
    r = _req("GET", f"{DRIVE}/{arquivo_id}",
             params={"alt": "media", "supportsAllDrives": "true"}, timeout=300)
    return r.content

"""Publicação pelo Buffer (API GraphQL, disponível no plano grátis).

Documentação: https://developers.buffer.com
"""
import base64
import os
import time

import requests

API = "https://api.buffer.com"
UPLOAD_URL = "https://uploads.buffer.com/uploads/url"
UPLOAD_ARQUIVO = "https://uploads.buffer.com/uploads"


def _chave() -> str:
    chave = os.environ.get("BUFFER_API_KEY")
    if not chave:
        raise RuntimeError("Falta o segredo BUFFER_API_KEY no GitHub.")
    return chave


def _gql(query: str, variables: dict | None = None) -> dict:
    r = requests.post(
        API,
        headers={"Authorization": f"Bearer {_chave()}", "Content-Type": "application/json"},
        json={"query": query, "variables": variables or {}},
        timeout=60,
    )
    if r.status_code != 200:
        raise RuntimeError(f"Buffer HTTP {r.status_code}: {r.text[:400]}")
    dados = r.json()
    if dados.get("errors"):
        raise RuntimeError(f"Buffer: {dados['errors']}")
    return dados["data"]


def organizacoes() -> list[dict]:
    return _gql("query { account { organizations { id name } } }")["account"]["organizations"]


def canais(org_id: str) -> list[dict]:
    q = 'query { channels(input: { organizationId: "%s" }) { id name displayName service } }'
    return _gql(q % org_id.replace('"', ""))["channels"]


def _esperar_asset(asset_id: str, org_id: str) -> None:
    q = 'query { assets(input: { ids: ["%s"], organizationId: "%s" }) { id status } }' % (
        asset_id.replace('"', ""), org_id.replace('"', ""))
    espera = 5
    for _ in range(12):
        time.sleep(espera)
        try:
            itens = _gql(q)["assets"]
        except RuntimeError as e:
            print(f"Aviso: não consegui consultar o status da mídia ({e}). Sigo em frente.")
            time.sleep(30)
            return
        status = (itens[0].get("status") if itens else "") or ""
        if status.lower() == "ready":
            return
        if status.lower() == "failed":
            raise RuntimeError("O Buffer não conseguiu processar a mídia.")
        espera = min(espera * 2, 60)
    raise RuntimeError("A mídia demorou demais para ficar pronta no Buffer.")


def _subir_por_url(url: str, nome: str, org_id: str) -> str:
    r = requests.post(
        UPLOAD_URL,
        headers={
            "Authorization": f"Bearer {_chave()}",
            "Content-Type": "application/json",
            "Prefer": "wait=60",
        },
        json={"url": url, "metadata": {"name": nome, "organizationId": org_id}},
        timeout=180,
    )
    if r.status_code not in (200, 201, 202):
        raise RuntimeError(f"Buffer não baixou o link (HTTP {r.status_code}): {r.text[:200]}")
    asset = r.json()
    if r.status_code == 202 or str(asset.get("status", "")).lower() == "processing":
        _esperar_asset(asset["id"], org_id)
    return asset["id"]


def _b64(texto: str) -> str:
    return base64.b64encode(texto.encode("utf-8")).decode("ascii")


def _subir_arquivo(conteudo: bytes, nome: str, org_id: str) -> str:
    """Envio direto do arquivo (protocolo tus, um pedido só, até 100 MB)."""
    if len(conteudo) > 100 * 1024 * 1024:
        raise RuntimeError(f"{nome} tem mais de 100 MB. Exporte o vídeo menor.")
    r = requests.post(
        UPLOAD_ARQUIVO,
        headers={
            "Authorization": f"Bearer {_chave()}",
            "Tus-Resumable": "1.0.0",
            "Content-Type": "application/offset+octet-stream",
            "Upload-Length": str(len(conteudo)),
            "Upload-Metadata": f"filename {_b64(nome)},organizationId {_b64(org_id)}",
        },
        data=conteudo,
        timeout=600,
    )
    if r.status_code not in (200, 201):
        raise RuntimeError(f"Envio direto ao Buffer falhou: HTTP {r.status_code} {r.text[:300]}")
    asset = r.json()
    if str(asset.get("status", "")).lower() == "processing":
        _esperar_asset(asset["id"], org_id)
    return asset["id"]


def subir_midia(midia: dict, org_id: str) -> tuple[str, str]:
    """Plano A: o Buffer baixa pelo link público. Plano B: o agente baixa e envia o arquivo.

    midia: {"nome", "url" (ou None), "baixar" (função que devolve bytes)}.
    Devolve (asset_id, "A" ou "B").
    """
    if midia.get("url"):
        try:
            return _subir_por_url(midia["url"], midia["nome"], org_id), "A"
        except RuntimeError as e:
            print(f"Plano A falhou para {midia['nome']} ({e}). Usando o plano B.")
    return _subir_arquivo(midia["baixar"](), midia["nome"], org_id), "B"


def publicar(rede: str, canal_id: str, texto: str, midias: list[dict], tipo: str,
             teste: bool) -> str:
    """midias: [{"nome", "url", "baixar", "video"}]. Devolve (id do post, planos usados)."""
    if not canal_id:
        raise RuntimeError(f"Falta o ID do canal de {rede} no config.yml (buffer.canal_{rede}).")
    if os.environ.get("SIMULAR") == "1":
        print(f"[simulação] Buffer/{rede}: {len(midias)} mídia(s), tipo {tipo}, teste={teste}")
        return "simulado", "A"

    org_id = os.environ.get("BUFFER_ORG_ID") or organizacoes()[0]["id"]
    assets = []
    planos = []
    for m in midias:
        asset_id, plano = subir_midia(m, org_id)
        planos.append(plano)
        assets.append({"video": {"id": asset_id}} if m["video"] else {"image": {"id": asset_id}})

    metadata = {}
    if rede == "instagram":
        metadata["instagram"] = {
            "type": "reel" if tipo == "reel" else "post",
            "shouldShareToFeed": True,
        }

    entrada = {
        "channelId": canal_id,
        "text": texto,
        "schedulingType": "automatic",
        "assets": assets,
    }
    if metadata:
        entrada["metadata"] = metadata
    if teste:
        entrada["mode"] = "addToQueue"
        entrada["saveToDraft"] = True
    else:
        entrada["mode"] = "shareNow"

    q = """mutation($input: CreatePostInput!) {
      createPost(input: $input) {
        ... on PostActionSuccess { post { id } }
        ... on MutationError { message }
      }
    }"""
    res = _gql(q, {"input": entrada})["createPost"]
    if "message" in res and not res.get("post"):
        raise RuntimeError(f"Buffer recusou o post: {res['message']}")
    return res["post"]["id"], "B" if "B" in planos else "A"

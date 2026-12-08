"""Publicação direta pela API oficial do Instagram (Instagram API with Instagram Login).

Documentação: https://developers.facebook.com/docs/instagram-platform/content-publishing
Exige conta profissional (Criador ou Comercial) e um token com a permissão
instagram_business_content_publish.
"""
import os
import time

import requests

HOST = "https://graph.instagram.com"


def _token() -> str:
    t = os.environ.get("IG_ACCESS_TOKEN")
    if not t:
        raise RuntimeError("Falta o segredo IG_ACCESS_TOKEN no GitHub.")
    return t


def _req(metodo: str, caminho: str, versao: str, **params) -> dict:
    url = f"{HOST}/{versao}/{caminho}" if versao else f"{HOST}/{caminho}"
    params["access_token"] = _token()
    r = requests.request(metodo, url, params=params, timeout=120)
    dados = r.json() if r.content else {}
    if r.status_code != 200 or "error" in dados:
        raise RuntimeError(f"Instagram HTTP {r.status_code}: {dados.get('error', r.text[:300])}")
    return dados


def id_da_conta(versao: str) -> str:
    return _req("GET", "me", versao, fields="user_id,username")["user_id"]


def _esperar(container_id: str, versao: str, minutos: int = 10) -> None:
    fim = time.time() + minutos * 60
    while time.time() < fim:
        status = _req("GET", container_id, versao, fields="status_code").get("status_code")
        if status == "FINISHED":
            return
        if status in ("ERROR", "EXPIRED"):
            raise RuntimeError(f"O Instagram não processou a mídia (status {status}).")
        time.sleep(30)
    raise RuntimeError("O Instagram demorou demais para processar a mídia.")


def publicar(texto: str, midias: list[dict], tipo: str, versao: str, teste: bool) -> str:
    """midias: [{"url", "video", ...}]. Devolve (id da publicação, "A").

    Esta rota só tem o plano A: a API com login do Instagram não aceita envio de
    arquivo local, então a mídia precisa estar com link público no Drive.
    """
    if os.environ.get("SIMULAR") == "1":
        print(f"[simulação] Instagram direto: {len(midias)} mídia(s), tipo {tipo}, teste={teste}")
        return "simulado", "A"
    sem_link = [m["nome"] for m in midias if not m.get("url")]
    if sem_link:
        raise RuntimeError("Na rota direta do Instagram a mídia precisa estar pública no Drive "
                           f"(qualquer pessoa com o link). Sem link público: {', '.join(sem_link)}. "
                           "Ou mude instagram.via para buffer, que tem o plano B.")

    ig = id_da_conta(versao)

    if len(midias) == 1:
        m = midias[0]
        if m["video"]:
            c = _req("POST", f"{ig}/media", versao, media_type="REELS", video_url=m["url"],
                     caption=texto, share_to_feed="true")
        else:
            c = _req("POST", f"{ig}/media", versao, image_url=m["url"], caption=texto)
        container = c["id"]
    else:
        filhos = []
        for m in midias[:10]:
            if m["video"]:
                f = _req("POST", f"{ig}/media", versao, media_type="VIDEO", video_url=m["url"],
                         is_carousel_item="true")
            else:
                f = _req("POST", f"{ig}/media", versao, image_url=m["url"], is_carousel_item="true")
            _esperar(f["id"], versao)
            filhos.append(f["id"])
        c = _req("POST", f"{ig}/media", versao, media_type="CAROUSEL",
                 children=",".join(filhos), caption=texto)
        container = c["id"]

    _esperar(container, versao)
    if teste:
        print(f"[modo teste] Contêiner {container} pronto, mas não publicado.")
        return f"teste-{container}", "A"
    return _req("POST", f"{ig}/media_publish", versao, creation_id=container)["id"], "A"


def renovar_token(token_atual: str) -> tuple[str, int]:
    """Troca um token de longa duração por outro novo (vale 60 dias)."""
    r = requests.get(
        f"{HOST}/refresh_access_token",
        params={"grant_type": "ig_refresh_token", "access_token": token_atual},
        timeout=60,
    )
    dados = r.json()
    if r.status_code != 200 or "access_token" not in dados:
        raise RuntimeError(f"Não consegui renovar o token: {dados}")
    return dados["access_token"], int(dados.get("expires_in", 0))

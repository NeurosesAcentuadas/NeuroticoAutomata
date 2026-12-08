"""Avisos no Telegram (opcional). Sem os segredos, só escreve no log do GitHub."""
import os

import requests


def avisar(texto: str) -> None:
    print(f"AVISO: {texto}")
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    chat = os.environ.get("TELEGRAM_CHAT_ID")
    if not token or not chat or os.environ.get("SIMULAR") == "1":
        return
    try:
        requests.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            json={"chat_id": chat, "text": texto[:4000], "disable_web_page_preview": True},
            timeout=30,
        )
    except requests.RequestException as e:
        print(f"Não consegui avisar no Telegram: {e}")

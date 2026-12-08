"""Mostra os grupos e conversas que mandaram mensagem para o bot, com o ID de cada um.

Antes de rodar, mande no grupo uma mensagem começando com barra e o nome do bot,
por exemplo /start@NomeDoBot. O número do grupo (negativo, com o sinal de menos)
vai no segredo TELEGRAM_CHAT_ID.
"""
import os
import sys

import requests

token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
if not token:
    sys.exit("Falta o segredo TELEGRAM_BOT_TOKEN no GitHub.")

r = requests.get(f"https://api.telegram.org/bot{token}/getUpdates", timeout=30)
dados = r.json()
if not dados.get("ok"):
    if r.status_code == 401:
        sys.exit("O Telegram recusou o token. Copie de novo do @BotFather (/mybots > API Token).")
    if r.status_code == 409:
        sys.exit("O bot está com webhook ativo. Desative o webhook e rode de novo.")
    sys.exit(f"Erro do Telegram: {dados}")

chats = {}
for upd in dados.get("result", []):
    for chave in ("message", "edited_message", "my_chat_member", "channel_post"):
        chat = (upd.get(chave) or {}).get("chat")
        if chat:
            chats[chat["id"]] = chat

if not chats:
    sys.exit("Nenhuma mensagem recebida. No grupo, mande /start@NomeDoBot e rode de novo.")

print("Conversas que o bot recebeu:\n")
for cid, chat in chats.items():
    nome = chat.get("title") or chat.get("first_name") or ""
    tipo = chat.get("type")
    dica = "  <- use este no TELEGRAM_CHAT_ID" if tipo in ("group", "supergroup") else ""
    print(f"  {tipo:<11} {nome:<35} id: {cid}{dica}")
print("\nSe aparecerem dois grupos com o mesmo nome, use o id que começa com -100.")

"""Mostra a organização e os canais conectados no Buffer, com os IDs.

Rode pelo workflow "Listar canais do Buffer" (aba Actions) e copie os IDs
para o config.yml (buffer.canal_instagram e buffer.canal_tiktok).
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agente import buffer  # noqa: E402

for org in buffer.organizacoes():
    print(f"Organização: {org['name']}  ·  id: {org['id']}")
    for c in buffer.canais(org["id"]):
        nome = c.get("displayName") or c.get("name")
        print(f"   {c['service']:<12} {nome:<30} id: {c['id']}")

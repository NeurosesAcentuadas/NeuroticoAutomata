"""Renova o token do Instagram (só para instagram.via: graph).

Escreve o token novo no arquivo indicado (nunca no log). O workflow
"Renovar token do Instagram" grava esse arquivo de volta no segredo
IG_ACCESS_TOKEN usando o GitHub CLI.
"""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agente import instagram  # noqa: E402

destino = Path(sys.argv[1])
novo, expira = instagram.renovar_token(os.environ["IG_ACCESS_TOKEN"])
destino.write_text(novo, encoding="utf-8")
print(f"Token renovado. Vale por mais {expira // 86400} dias.")

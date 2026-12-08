"""Confere a conta de serviço: mostra o e-mail dela e lê o cabeçalho da planilha."""
import sys
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agente import google_api, main  # noqa: E402

cfg = yaml.safe_load((Path(__file__).resolve().parent.parent / "config.yml").read_text("utf-8"))
print(f"E-mail da conta de serviço: {google_api.email_da_conta()}")
print("(compartilhe a planilha como Editor e a pasta de mídia como Leitor com este e-mail)\n")
linhas = google_api.ler_aba(cfg["planilha"]["id"], cfg["planilha"].get("aba", "Posts"))
main.mapear_colunas(linhas[0])
posts = [l for l in linhas[1:] if any(c.strip() for c in l)]
print(f"Planilha OK: {len(linhas[0])} colunas reconhecidas, {len(posts)} linha(s) preenchida(s).")

"""Catálogo automático: olha a pasta de mídia no Drive e cria as linhas na planilha.

Regras:
- Só entram arquivos (ou pastas de imagens) com o marcador no nome (padrão 🟢).
  Com marcador vazio no config.yml, entra tudo.
- Vídeo vira um post Reel. Pasta só de imagens vira um carrossel, com os slides
  na ordem do nome do arquivo (01_, 02_...).
- O episódio sai do nome da pasta ou do arquivo ("Cortes Ep2" -> 2).
- A data entra na próxima vaga livre da grade de horários.
- O briefing é preenchido depois, pelo agente: transcrição para arquivos com
  "corte" no nome, descrição dos slides para carrossel. Outros vídeos ficam
  esperando o briefing de vocês.
O que já está na planilha (pelo link do arquivo) é ignorado.
"""
import datetime as dt
import json
import re
import subprocess
import tempfile
import unicodedata
from pathlib import Path
from zoneinfo import ZoneInfo

from . import avisos, gemini, google_api

MAX_SLIDES = 10


def _norm(texto: str) -> str:
    texto = unicodedata.normalize("NFKD", texto or "").encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", texto).strip().lower()


def limpar_nome(nome: str, marcador: str) -> str:
    """Tira o marcador e a extensão: '🟢Corte_08.mp4' -> 'Corte_08'."""
    if marcador:
        nome = nome.replace(marcador, "")
    return Path(nome.strip()).stem.strip(" _-")


def episodio_de(*textos: str) -> str:
    for t in textos:
        m = re.search(r"\bep(?:is[oó]dio)?[\s._-]*0*(\d+)", t or "", re.IGNORECASE)
        if m:
            return m.group(1)
    return ""


def eh_corte(nome: str) -> bool:
    return "corte" in _norm(nome)


def titulo_de(nome_limpo: str, ep: str) -> str:
    m = re.match(r"corte[\s._-]*0*(\d+)", _norm(nome_limpo))
    base = f"Corte {m.group(1).zfill(2)}" if m else nome_limpo.replace("_", " ")
    return f"{base} · Ep {ep}" if ep else base


def ids_ja_usados(linhas: list[list[str]], col_midia: int) -> set[str]:
    usados = set()
    for linha in linhas[1:]:
        if col_midia < len(linha):
            for parte in re.split(r"[\s,;]+", linha[col_midia]):
                try:
                    usados.add(google_api.id_do_link(parte))
                except RuntimeError:
                    continue
    return usados


def montar_itens(arquivos: list[dict], marcador: str, usados: set[str]) -> list[dict]:
    """Agrupa os arquivos em posts. Cada item: titulo, ep, tipo, arquivos, auto."""
    por_pasta: dict[str, list[dict]] = {}
    for f in arquivos:
        por_pasta.setdefault(f.get("pasta_id", ""), []).append(f)

    itens = []
    for _, fs in por_pasta.items():
        pasta = fs[0].get("pasta", "")
        caminho = fs[0].get("caminho", "")
        videos = [f for f in fs if f["mimeType"].startswith("video/")]
        imagens = sorted([f for f in fs if f["mimeType"].startswith("image/")],
                         key=lambda f: _norm(f["name"]))

        for v in videos:
            if marcador and marcador not in v["name"]:
                continue
            if v["id"] in usados:
                continue
            nome = limpar_nome(v["name"], marcador)
            ep = episodio_de(nome, pasta, caminho)
            itens.append({"titulo": titulo_de(nome, ep), "ep": ep, "tipo": "Reel",
                          "arquivos": [v], "nome": nome,
                          "auto": "transcrever" if eh_corte(nome) else "briefing"})

        if not imagens:
            continue
        pasta_marcada = (not marcador) or (marcador in pasta)
        if pasta_marcada and not videos and len(imagens) >= 2:
            if any(i["id"] in usados for i in imagens):
                continue
            ep = episodio_de(pasta, caminho)
            nome = limpar_nome(pasta, marcador) or "Carrossel"
            itens.append({"titulo": nome, "ep": ep, "tipo": "Carrossel",
                          "arquivos": imagens[:MAX_SLIDES], "nome": nome,
                          "auto": "descrever", "pasta_imagens": True})
            continue
        for img in imagens:
            if (marcador and marcador not in img["name"] and not pasta_marcada) or img["id"] in usados:
                continue
            nome = limpar_nome(img["name"], marcador)
            ep = episodio_de(nome, pasta, caminho)
            itens.append({"titulo": titulo_de(nome, ep), "ep": ep, "tipo": "Imagem",
                          "arquivos": [img], "nome": nome, "auto": "descrever"})

    itens.sort(key=lambda i: (int(i["ep"]) if i["ep"].isdigit() else 999, _norm(i["nome"])))
    return itens


def pronto_para_cadastrar(item: dict, agora_utc: dt.datetime, espera_min: int = 30) -> bool:
    """Carrossel só entra quando a pasta ficou parada por um tempo (upload terminado)."""
    if not item.get("pasta_imagens"):
        return True
    mais_recente = max(dt.datetime.fromisoformat(f["modifiedTime"].replace("Z", "+00:00"))
                       for f in item["arquivos"])
    criado = max(dt.datetime.fromisoformat(f.get("createdTime", f["modifiedTime"]).replace("Z", "+00:00"))
                 for f in item["arquivos"])
    return agora_utc - max(mais_recente, criado) > dt.timedelta(minutes=espera_min)


def proxima_vaga(ocupados: set[str], horarios: list[str], agora: dt.datetime,
                 antecedencia_h: float) -> dt.datetime:
    limite = agora + dt.timedelta(hours=antecedencia_h)
    dia = agora.date()
    for _ in range(120):
        for h in horarios:
            hh, mm = (int(x) for x in h.split(":"))
            quando = dt.datetime.combine(dia, dt.time(hh, mm), tzinfo=agora.tzinfo)
            chave = quando.strftime("%d/%m/%Y %H:%M")
            if quando >= limite and chave not in ocupados:
                ocupados.add(chave)
                return quando
        dia += dt.timedelta(days=1)
    raise RuntimeError("Não achei vaga na grade de horários nos próximos 120 dias.")


def horarios_ocupados(linhas: list[list[str]], col_quando: int) -> set[str]:
    ocupados = set()
    for linha in linhas[1:]:
        if col_quando < len(linha):
            valor = linha[col_quando].strip()
            for fmt in ("%d/%m/%Y %H:%M:%S", "%d/%m/%Y %H:%M"):
                try:
                    ocupados.add(dt.datetime.strptime(valor, fmt).strftime("%d/%m/%Y %H:%M"))
                    break
                except ValueError:
                    continue
    return ocupados


def catalogar(cfg: dict, planilha, linhas: list[list[str]], col: dict, agora: dt.datetime) -> int:
    """Cria as linhas novas. Devolve quantas criou."""
    ccfg = cfg.get("catalogo", {}) or {}
    if not ccfg.get("ativo") or not ccfg.get("pasta_id"):
        return 0
    marcador = ccfg.get("marcador", "🟢") or ""
    try:
        arquivos = google_api.listar_pasta(ccfg["pasta_id"])
    except RuntimeError as e:
        print(f"Catálogo: não consegui ler a pasta de mídia ({e}).")
        return 0

    usados = ids_ja_usados(linhas, col["midia"])
    agora_utc = dt.datetime.now(dt.timezone.utc)
    itens = [i for i in montar_itens(arquivos, marcador, usados)
             if pronto_para_cadastrar(i, agora_utc)]
    itens = itens[: int(ccfg.get("max_novos_por_rodada", 10))]
    if not itens:
        print("Catálogo: nenhum arquivo novo.")
        return 0

    ocupados = horarios_ocupados(linhas, col["quando"])
    horarios = ccfg.get("horarios", ["08:00", "12:30", "19:30"])
    antecedencia = float(ccfg.get("antecedencia_horas", 3))
    plataformas = ccfg.get("plataformas_padrao", "Instagram e TikTok")

    # Primeira linha livre depois da última linha com conteúdo.
    ultima = 1
    for n, linha in enumerate(linhas, start=1):
        if any(str(c).strip() for i, c in enumerate(linha) if i != col.get("aprovado")):
            ultima = n
    proxima = ultima + 1

    texto_rows, datas, resumo = [], [], []
    for item in itens:
        quando = proxima_vaga(ocupados, horarios, agora, antecedencia)
        links = "\n".join(f"https://drive.google.com/file/d/{f['id']}/view" for f in item["arquivos"])
        redes = plataformas
        if item["tipo"] == "Carrossel" and any(f["mimeType"].startswith("video/") for f in item["arquivos"]):
            redes = "Só Instagram"
        controle = {"auto": item["auto"]}
        valores = {"titulo": item["titulo"], "plataformas": redes, "tipo": item["tipo"],
                   "midia": links, "episodio": item["ep"],
                   "controle": json.dumps(controle, ensure_ascii=False)}
        if item["auto"] == "briefing":
            valores["status"] = "📝 Escreva o briefing"
        else:
            valores["status"] = "🎧 Preparando o briefing" if item["auto"] == "transcrever" else "🖼️ Preparando o briefing"
        for chave, valor in valores.items():
            if chave in col:
                texto_rows.append((proxima, col[chave], valor))
        datas.append((proxima, col["quando"], quando.strftime("%d/%m/%Y %H:%M")))
        resumo.append(f"• {item['titulo']} → {quando:%d/%m %H:%M}")
        proxima += 1

    planilha.escrever(texto_rows)
    planilha.escrever(datas, entrada="USER_ENTERED")
    avisos.avisar("📥 Novos posts na agenda, a partir da pasta de mídia:\n" + "\n".join(resumo) +
                  "\n\nAs legendas chegam aqui assim que o briefing ficar pronto.")
    return len(itens)


# ---------------- Briefing automático ----------------

def _rodar_ffmpeg(args: list[str]) -> None:
    r = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *args],
                       capture_output=True, timeout=600)
    if r.returncode != 0:
        raise RuntimeError(f"ffmpeg falhou: {r.stderr.decode(errors='ignore')[:300]}")


def briefing_de_corte(arquivo_id: str, episodio: str, cfg: dict) -> str:
    with tempfile.TemporaryDirectory() as tmp:
        video = Path(tmp) / "video"
        audio = Path(tmp) / "audio.mp3"
        video.write_bytes(google_api.baixar(arquivo_id))
        _rodar_ffmpeg(["-i", str(video), "-vn", "-ac", "1", "-ar", "16000", "-b:a", "48k",
                       str(audio)])
        r = gemini.transcrever(audio.read_bytes(), "audio/mp3", cfg)
    ep = f" do ep. {episodio}" if episodio else ""
    return (f"Corte{ep}. {str(r.get('resumo', '')).strip()}\n"
            f"Frase mais forte: \"{str(r.get('frase_forte', '')).strip()}\"\n\n"
            f"Transcrição automática (pode ter erros):\n{str(r.get('transcricao', '')).strip()}")


def briefing_de_imagens(arquivo_ids: list[str], cfg: dict) -> str:
    imagens = []
    with tempfile.TemporaryDirectory() as tmp:
        for i, fid in enumerate(arquivo_ids[:MAX_SLIDES]):
            origem = Path(tmp) / f"in{i}"
            destino = Path(tmp) / f"out{i}.jpg"
            origem.write_bytes(google_api.baixar(fid))
            _rodar_ffmpeg(["-i", str(origem), "-vf", "scale='min(768,iw)':-2", "-q:v", "4",
                           str(destino)])
            imagens.append((destino.read_bytes(), "image/jpeg"))
    r = gemini.descrever_slides(imagens, cfg)
    slides = r.get("slides") or []
    linhas = [f"Slide {i + 1}: {str(s).strip()}" for i, s in enumerate(slides)]
    tipo = "Carrossel" if len(arquivo_ids) > 1 else "Imagem"
    return f"{tipo}. {str(r.get('resumo', '')).strip()}\n" + "\n".join(linhas)

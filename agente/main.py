"""Agente de publicação do Neuróses Acentuadas.

A cada execução (GitHub Actions):
 1. Lê os posts em fila/*/post.yml.
 2. Se faltar legenda, gera com o Gemini e avisa para revisar.
 3. Se chegou a hora (e o post está aprovado, quando exigido), publica no
    Instagram e no TikTok e move a pasta para publicados/.
O estado de cada post fica em fila/<post>/estado.json.
"""
import datetime as dt
import json
import os
import shutil
import sys
import traceback
from pathlib import Path
from zoneinfo import ZoneInfo

import requests
import yaml

from . import avisos, buffer, gemini, instagram

RAIZ = Path(__file__).resolve().parent.parent
FILA = RAIZ / "fila"
PUBLICADOS = RAIZ / "publicados"

EXT_VIDEO = {".mp4", ".mov", ".m4v"}
EXT_IMAGEM = {".jpg", ".jpeg", ".png"}
REDES = ("instagram", "tiktok")


def carregar_config() -> dict:
    return yaml.safe_load((RAIZ / "config.yml").read_text(encoding="utf-8"))


def ler_estado(pasta: Path) -> dict:
    arq = pasta / "estado.json"
    return json.loads(arq.read_text(encoding="utf-8")) if arq.exists() else {}


def salvar_estado(pasta: Path, estado: dict) -> None:
    (pasta / "estado.json").write_text(
        json.dumps(estado, ensure_ascii=False, indent=2), encoding="utf-8")


def arquivos_de_midia(pasta: Path, post: dict) -> list[Path]:
    if post.get("midia"):
        arqs = [pasta / nome for nome in post["midia"]]
        faltando = [a.name for a in arqs if not a.exists()]
        if faltando:
            raise RuntimeError(f"Arquivo(s) de mídia não encontrado(s) na pasta: {', '.join(faltando)}")
        return arqs
    return sorted(a for a in pasta.iterdir()
                  if a.suffix.lower() in EXT_VIDEO | EXT_IMAGEM)


def deduzir_tipo(post: dict, midias: list[Path]) -> str:
    if post.get("tipo"):
        return post["tipo"]
    if any(m.suffix.lower() in EXT_VIDEO for m in midias):
        return "reel"
    return "carrossel" if len(midias) > 1 else "imagem"


def horario(post: dict, fuso: str) -> dt.datetime:
    valor = post.get("quando")
    if isinstance(valor, dt.datetime):
        quando = valor
    else:
        quando = dt.datetime.strptime(str(valor).strip(), "%Y-%m-%d %H:%M")
    if quando.tzinfo is None:
        quando = quando.replace(tzinfo=ZoneInfo(fuso))
    return quando


def url_publica(cfg: dict, arquivo: Path) -> str:
    rel = arquivo.relative_to(RAIZ).as_posix()
    return f"{cfg['media_base_url'].rstrip('/')}/{requests.utils.quote(rel)}"


def url_no_ar(url: str) -> bool:
    if os.environ.get("SIMULAR") == "1":
        return True
    try:
        r = requests.head(url, allow_redirects=True, timeout=30)
        return r.status_code == 200
    except requests.RequestException:
        return False


def caminho_legenda(pasta: Path, rede: str) -> Path:
    return pasta / f"legenda-{rede}.txt"


def preparar_legendas(pasta: Path, post: dict, redes: list[str], cfg: dict,
                      estado: dict) -> None:
    faltando = [r for r in redes if not caminho_legenda(pasta, r).exists()]
    if not faltando:
        return
    if post.get("legenda"):
        for r in faltando:
            caminho_legenda(pasta, r).write_text(post["legenda"].strip() + "\n", encoding="utf-8")
        return
    textos, alertas = gemini.gerar_legendas(post, faltando, cfg.get("gemini", {}))
    for rede, texto in textos.items():
        caminho_legenda(pasta, rede).write_text(texto + "\n", encoding="utf-8")
    estado["legendas_geradas_em"] = dt.datetime.now(dt.timezone.utc).isoformat()
    partes = [f"✍️ Legendas prontas: {pasta.name}"]
    for rede, texto in textos.items():
        partes.append(f"\n— {rede.upper()} —\n{texto}")
    if alertas:
        partes.append("\n⚠️ " + "\n⚠️ ".join(alertas))
    if cfg.get("exigir_aprovacao", True):
        partes.append(f"\nPara liberar: mude 'aprovado: false' para 'aprovado: true' em "
                      f"fila/{pasta.name}/post.yml. Pode editar os arquivos legenda-*.txt antes.")
    avisos.avisar("\n".join(partes))


def publicar_em(rede: str, pasta: Path, post: dict, cfg: dict, midias: list[Path],
                tipo: str) -> str:
    texto = caminho_legenda(pasta, rede).read_text(encoding="utf-8").strip()
    itens = [{"url": url_publica(cfg, m), "nome": m.name,
              "video": m.suffix.lower() in EXT_VIDEO} for m in midias]
    teste = bool(cfg.get("modo_teste", False))
    via = cfg.get(rede, {}).get("via", "buffer")
    if rede == "instagram" and via == "graph":
        return instagram.publicar(texto, itens, tipo, cfg["instagram"].get("api_version", ""), teste)
    canal = cfg.get("buffer", {}).get(f"canal_{rede}", "")
    return buffer.publicar(rede, canal, texto, itens, tipo, teste)


def processar(pasta: Path, cfg: dict, agora: dt.datetime) -> None:
    post = yaml.safe_load((pasta / "post.yml").read_text(encoding="utf-8")) or {}
    if post.get("exemplo"):
        return
    estado = ler_estado(pasta)
    redes = [r for r in post.get("plataformas", list(REDES)) if r in REDES]
    if not redes:
        raise RuntimeError("Nenhuma plataforma válida em 'plataformas' (use instagram e/ou tiktok).")

    midias = arquivos_de_midia(pasta, post)
    if not midias:
        raise RuntimeError("A pasta não tem vídeo (.mp4/.mov) nem imagem (.jpg/.png).")
    tipo = deduzir_tipo(post, midias)

    try:
        preparar_legendas(pasta, post, redes, cfg, estado)
    finally:
        salvar_estado(pasta, estado)

    quando = horario(post, cfg.get("fuso", "America/Sao_Paulo"))
    if agora < quando:
        return

    if cfg.get("exigir_aprovacao", True) and not post.get("aprovado"):
        if not estado.get("aviso_aprovacao"):
            avisos.avisar(f"⏰ {pasta.name} já passou do horário ({quando:%d/%m %H:%M}) "
                          "e está esperando aprovação no post.yml.")
            estado["aviso_aprovacao"] = True
            salvar_estado(pasta, estado)
        return

    for m in midias:
        url = url_publica(cfg, m)
        if not url_no_ar(url):
            print(f"{pasta.name}: mídia ainda não está no GitHub Pages ({url}). Tento na próxima rodada.")
            return

    max_tent = int(cfg.get("max_tentativas", 3))
    teste = bool(cfg.get("modo_teste", False))
    for rede in redes:
        # No modo teste o resultado fica separado: quando o teste for desligado,
        # o post é publicado de verdade.
        info = estado.setdefault(f"{rede}_teste" if teste else rede, {})
        if info.get("ok"):
            continue
        if info.get("tentativas", 0) >= max_tent:
            continue
        try:
            pid = publicar_em(rede, pasta, post, cfg, midias, tipo)
            info.update(ok=True, id=pid, em=dt.datetime.now(dt.timezone.utc).isoformat())
            info.pop("erro", None)
            avisos.avisar(f"🧪 {pasta.name}: teste no {rede} ok (rascunho, nada foi ao ar)."
                          if teste else f"✅ {pasta.name} publicado no {rede}.")
        except Exception as e:  # noqa: BLE001 - qualquer falha vira aviso e nova tentativa
            info["tentativas"] = info.get("tentativas", 0) + 1
            info["erro"] = str(e)[:800]
            final = info["tentativas"] >= max_tent
            avisos.avisar(f"❌ {pasta.name} falhou no {rede} "
                          f"(tentativa {info['tentativas']}/{max_tent}"
                          f"{', desisti: publique à mão' if final else ''}).\n{e}")
        finally:
            salvar_estado(pasta, estado)

    if not teste and all(estado.get(r, {}).get("ok") for r in redes):
        destino = PUBLICADOS / quando.strftime("%Y-%m") / pasta.name
        destino.parent.mkdir(parents=True, exist_ok=True)
        if destino.exists():
            shutil.rmtree(destino)
        shutil.move(str(pasta), str(destino))
        print(f"{pasta.name}: movido para {destino.relative_to(RAIZ)}")


def main() -> int:
    cfg = carregar_config()
    agora = dt.datetime.now(ZoneInfo(cfg.get("fuso", "America/Sao_Paulo")))
    if not FILA.exists():
        print("Pasta fila/ vazia.")
        return 0
    pastas = sorted(p for p in FILA.iterdir() if p.is_dir() and (p / "post.yml").exists())
    print(f"{agora:%d/%m/%Y %H:%M} · {len(pastas)} post(s) na fila.")
    erros = 0
    for pasta in pastas:
        try:
            processar(pasta, cfg, agora)
        except Exception as e:  # noqa: BLE001
            erros += 1
            traceback.print_exc()
            estado = ler_estado(pasta) if pasta.exists() else {}
            if estado.get("ultimo_erro") != str(e):
                avisos.avisar(f"⚠️ Problema no post {pasta.name}: {e}")
                estado["ultimo_erro"] = str(e)
                if pasta.exists():
                    salvar_estado(pasta, estado)
    return 1 if erros else 0


if __name__ == "__main__":
    sys.exit(main())

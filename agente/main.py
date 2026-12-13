"""Agente de publicação do Neuróses Acentuadas.

A cada execução (GitHub Actions):
 1. Lê a aba "Posts" da planilha no Google Sheets (uma linha por post).
 2. Se faltar legenda, gera com o Gemini, grava na planilha e avisa.
 3. Se chegou a hora (e a caixa "Aprovado" estiver marcada, quando exigido),
    pega a mídia no Google Drive e publica no Instagram e no TikTok.
    Plano A: o Buffer baixa pelo link público do Drive.
    Plano B: se o link falhar, o agente baixa o arquivo e envia direto ao Buffer.
 4. Escreve o resultado na coluna "Status".
O estado de cada linha fica na coluna "Controle (não editar)".
"""
import datetime as dt
import json
import os
import re
import sys
import traceback
import unicodedata
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml

from . import avisos, buffer, catalogo, gemini, google_api, instagram

RAIZ = Path(__file__).resolve().parent.parent
REDES = ("instagram", "tiktok")
NOME_REDE = {"instagram": "Instagram", "tiktok": "TikTok"}

# Cabeçalhos da planilha (a ordem das colunas pode mudar; o nome, não).
COLUNAS = {
    "id": "id",
    "titulo": "titulo",
    "quando": "data e hora",
    "plataformas": "plataformas",
    "tipo": "tipo",
    "midia": "midia",
    "episodio": "episodio",
    "briefing": "briefing",
    "legenda_instagram": "legenda instagram",
    "legenda_tiktok": "legenda tiktok",
    "aprovado": "aprovado",
    "status": "status",
    "controle": "controle",
}

EXT_POR_MIME = {"video/mp4": ".mp4", "video/quicktime": ".mov", "image/jpeg": ".jpg",
                "image/png": ".png"}


def _norm(texto: str) -> str:
    texto = unicodedata.normalize("NFKD", texto or "").encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", texto).strip().lower()


def _letra(indice: int) -> str:
    letras = ""
    indice += 1
    while indice:
        indice, resto = divmod(indice - 1, 26)
        letras = chr(65 + resto) + letras
    return letras


# ---------------- Acesso à planilha (real ou simulado) ----------------

class Planilha:
    def __init__(self, cfg: dict):
        self.id = cfg["planilha"]["id"]
        self.aba = cfg["planilha"].get("aba", "Posts")
        self.aba_tom = cfg["planilha"].get("aba_tom", "Tom de voz")
        self._tom = None
        self.local = os.environ.get("PLANILHA_LOCAL") if os.environ.get("SIMULAR") == "1" else None

    def ler(self) -> list[list[str]]:
        if self.local:
            return json.loads(Path(self.local).read_text(encoding="utf-8"))
        return google_api.ler_aba(self.id, self.aba)

    def tom_de_voz(self) -> str:
        """Lê a aba "Tom de voz". Se ela não existir ou der erro, segue sem."""
        nome = self.aba_tom
        try:
            if self.local:
                arq = Path(self.local).with_name("tom.json")
                linhas = json.loads(arq.read_text(encoding="utf-8")) if arq.exists() else []
            else:
                linhas = google_api.ler_aba(self.id, nome)
            texto = google_api.formatar_aba_texto(linhas)
            print(f"Tom de voz: {len(texto)} caracteres lidos da aba '{nome}'.")
            return texto
        except Exception as e:  # noqa: BLE001
            print(f"Aviso: não consegui ler a aba '{nome}' ({e}). Sigo com o guia do repositório.")
            return ""

    def escrever(self, celulas: list[tuple[int, int, str]], entrada: str = "RAW") -> None:
        """celulas: [(linha_1_based, coluna_0_based, valor)]"""
        if not celulas:
            return
        if self.local:
            dados = json.loads(Path(self.local).read_text(encoding="utf-8"))
            for lin, col, val in celulas:
                while len(dados) < lin:
                    dados.append([])
                linha = dados[lin - 1]
                while len(linha) <= col:
                    linha.append("")
                linha[col] = val
            Path(self.local).write_text(json.dumps(dados, ensure_ascii=False, indent=1),
                                        encoding="utf-8")
            return
        google_api.escrever_celulas(
            self.id, [(f"'{self.aba}'!{_letra(c)}{l}", v) for l, c, v in celulas], entrada)


def mapear_colunas(cabecalho: list[str]) -> dict:
    mapa = {}
    for i, nome in enumerate(cabecalho):
        n = _norm(nome)
        for chave, prefixo in COLUNAS.items():
            if chave not in mapa and n.startswith(prefixo):
                mapa[chave] = i
    faltando = [COLUNAS[c] for c in ("quando", "midia", "aprovado", "status", "controle")
                if c not in mapa]
    if faltando:
        raise RuntimeError(f"A planilha não tem as colunas: {', '.join(faltando)}. "
                           "Confira a linha 1 da aba Posts.")
    return mapa


# ---------------- Interpretação de cada linha ----------------

def ler_data(texto: str, fuso: str) -> dt.datetime:
    texto = (texto or "").strip()
    for formato in ("%d/%m/%Y %H:%M:%S", "%d/%m/%Y %H:%M", "%Y-%m-%d %H:%M:%S",
                    "%Y-%m-%d %H:%M", "%d/%m/%y %H:%M"):
        try:
            return dt.datetime.strptime(texto, formato).replace(tzinfo=ZoneInfo(fuso))
        except ValueError:
            continue
    raise RuntimeError(f"Data e hora inválida: '{texto}'. Use o formato 15/12/2026 08:00.")


def ler_redes(texto: str) -> list[str]:
    n = _norm(texto)
    redes = [r for r in REDES if r in n]
    return redes or list(REDES)


def ler_tipo(texto: str) -> str:
    n = _norm(texto)
    for t in ("reel", "imagem", "carrossel"):
        if n.startswith(t):
            return t
    return ""


def marcado(texto: str) -> bool:
    return _norm(texto) in ("true", "verdadeiro", "sim", "x", "1", "ok")


def links_de_midia(texto: str) -> list[str]:
    return [p for p in re.split(r"[\s,;]+", texto or "") if p.strip()]


def preparar_midias(links: list[str]) -> list[dict]:
    """Para cada link: nome com extensão, se é vídeo, link público (plano A) e download (plano B)."""
    midias = []
    for link in links:
        arquivo_id = google_api.id_do_link(link)
        if os.environ.get("SIMULAR") == "1":
            midias.append({"nome": f"{arquivo_id}.mp4", "video": True,
                           "url": google_api.link_publico(arquivo_id),
                           "baixar": lambda: b"simulado"})
            continue
        info = google_api.info_arquivo(arquivo_id)
        mime = info.get("mimeType", "")
        if not (mime.startswith("video/") or mime.startswith("image/")):
            raise RuntimeError(f"O arquivo '{info.get('name')}' não é vídeo nem imagem ({mime}). "
                               "O link precisa ser do arquivo, não da pasta.")
        nome = info.get("name") or arquivo_id
        if not Path(nome).suffix:
            nome += EXT_POR_MIME.get(mime, "")
        url = google_api.link_publico(arquivo_id)
        if not google_api.link_publico_funciona(url):
            print(f"{nome}: o link público do Drive não entregou o arquivo. Vai direto para o plano B.")
            url = None
        midias.append({
            "nome": nome,
            "video": mime.startswith("video/"),
            "url": url,
            "baixar": (lambda i=arquivo_id: google_api.baixar(i)),
        })
    return midias


def deduzir_tipo(tipo: str, midias: list[dict]) -> str:
    if tipo:
        return tipo
    if any(m["video"] for m in midias):
        return "reel" if len(midias) == 1 else "carrossel"
    return "carrossel" if len(midias) > 1 else "imagem"


# ---------------- Processamento ----------------

def processar_linha(n_linha: int, valores: dict, col: dict, cfg: dict, planilha: Planilha,
                    agora: dt.datetime) -> None:
    def pegar(chave: str) -> str:
        return valores.get(chave, "") or ""

    escritas: list[tuple[int, int, str]] = []
    estado = {}
    if pegar("controle").strip():
        try:
            estado = json.loads(pegar("controle"))
        except json.JSONDecodeError:
            estado = {}
    estado_inicial = json.dumps(estado, sort_keys=True)
    status_inicial = pegar("status")
    status = status_inicial

    nome = pegar("titulo").strip() or f"linha {n_linha}"
    pid = pegar("id").strip()
    titulo = f"Post #{pid} · {nome}" if pid else nome
    fuso = cfg.get("fuso", "America/Sao_Paulo")
    teste = bool(cfg.get("modo_teste", False))
    exigir = cfg.get("exigir_aprovacao", True)

    def gravar_fim():
        if json.dumps(estado, sort_keys=True) != estado_inicial:
            escritas.append((n_linha, col["controle"], json.dumps(estado, ensure_ascii=False)))
        if status != status_inicial:
            escritas.append((n_linha, col["status"], status))
        planilha.escrever(escritas)

    try:
        if estado.get("concluido"):
            return
        redes = ler_redes(pegar("plataformas"))
        quando = ler_data(pegar("quando"), fuso)
        links = links_de_midia(pegar("midia"))
        if not links:
            raise RuntimeError("Falta o link da mídia.")
        post = {"tipo": ler_tipo(pegar("tipo")) or "reel", "episodio": pegar("episodio"),
                "briefing": pegar("briefing")}

        # 0. Briefing automático das linhas criadas pelo catálogo
        auto = estado.get("auto")
        if auto and not post["briefing"].strip():
            if auto == "briefing":
                status = "📝 Escreva o briefing"
                return
            if auto in ("transcrever", "descrever"):
                if ORCAMENTO["briefings"] <= 0:
                    return  # fica para a próxima rodada
                ORCAMENTO["briefings"] -= 1
                try:
                    ids = [google_api.id_do_link(l) for l in links]
                    if auto == "transcrever":
                        texto = catalogo.briefing_de_corte(ids[0], post["episodio"],
                                                           cfg.get("gemini", {}))
                    else:
                        texto = catalogo.briefing_de_imagens(ids, cfg.get("gemini", {}))
                except Exception as e:  # noqa: BLE001
                    estado["auto_tentativas"] = estado.get("auto_tentativas", 0) + 1
                    if estado["auto_tentativas"] >= 3:
                        estado["auto"] = "falhou"
                        status = "⚠️ Não consegui preparar o briefing: escreva à mão"
                        avisos.avisar(f"⚠️ {titulo}: não consegui preparar o briefing "
                                      f"automático ({e}). Escreva o briefing na planilha.")
                    else:
                        status = f"🔁 Briefing automático falhou, tento de novo: {str(e)[:120]}"
                    return
                post["briefing"] = texto
                escritas.append((n_linha, col["briefing"], texto))
                estado["auto"] = "feito"
        elif auto in ("transcrever", "descrever", "briefing"):
            estado["auto"] = "feito"

        # 1. Legendas
        legendas = {r: pegar(f"legenda_{r}").strip() for r in redes}
        faltando = [r for r in redes if not legendas[r] and f"legenda_{r}" in col]
        if faltando:
            if planilha._tom is None:
                planilha._tom = planilha.tom_de_voz()
            textos, alertas = gemini.gerar_legendas(post, faltando, cfg.get("gemini", {}),
                                                    planilha._tom)
            for r, t in textos.items():
                legendas[r] = t
                escritas.append((n_linha, col[f"legenda_{r}"], t))
            partes = [f"✍️ Legendas prontas: {titulo} ({quando:%d/%m %H:%M})"]
            partes += [f"\n— {NOME_REDE[r].upper()} —\n{t}" for r, t in textos.items()]
            if alertas:
                partes.append("\n⚠️ " + "\n⚠️ ".join(alertas))
            if pid:
                partes.append(f"\nNo grupo: /ajustar {pid} <o que mudar> · /ig {pid} <texto> · "
                              f"/tt {pid} <texto> · /aprovar {pid} · /ajuda")
            elif exigir:
                partes.append("\nRevise na planilha e marque a caixa Aprovado.")
            avisos.avisar("\n".join(partes))

        aprovado = marcado(pegar("aprovado"))

        # 2. Ainda não é hora
        if agora < quando:
            if exigir and not aprovado:
                status = "📝 Esperando aprovação"
            else:
                status = f"🕗 Agendado para {quando:%d/%m %H:%M}" + (" (modo teste)" if teste else "")
            return

        # 3. Passou da hora sem aprovação
        if exigir and not aprovado:
            status = "⏰ Passou do horário: falta aprovar"
            if not estado.get("aviso_aprovacao"):
                avisos.avisar(f"⏰ {titulo} passou do horário ({quando:%d/%m %H:%M}) "
                              "e está esperando aprovação"
                              + (f": /aprovar {pid}" if pid else " na planilha."))
                estado["aviso_aprovacao"] = True
            return

        # 4. Publicar
        midias = preparar_midias(links)
        tipo = deduzir_tipo(ler_tipo(pegar("tipo")), midias)
        max_tent = int(cfg.get("max_tentativas", 3))
        resultados = []
        for rede in redes:
            info = estado.setdefault(f"{rede}_teste" if teste else rede, {})
            if info.get("ok") or info.get("tentativas", 0) >= max_tent:
                continue
            try:
                via = cfg.get(rede, {}).get("via", "buffer")
                if rede == "instagram" and via == "graph":
                    pid, plano = instagram.publicar(legendas[rede], midias, tipo,
                                                    cfg["instagram"].get("api_version", ""), teste)
                else:
                    canal = cfg.get("buffer", {}).get(f"canal_{rede}", "")
                    pid, plano = buffer.publicar(rede, canal, legendas[rede], midias, tipo, teste)
                info.update(ok=True, id=pid, plano=plano,
                            em=dt.datetime.now(dt.timezone.utc).isoformat())
                info.pop("erro", None)
                resultados.append(f"{NOME_REDE[rede]}{' (plano B)' if plano == 'B' else ''}")
            except Exception as e:  # noqa: BLE001
                info["tentativas"] = info.get("tentativas", 0) + 1
                info["erro"] = str(e)[:500]
                final = info["tentativas"] >= max_tent
                avisos.avisar(f"❌ {titulo} falhou no {NOME_REDE[rede]} "
                              f"(tentativa {info['tentativas']}/{max_tent}"
                              f"{', desisti: publique à mão' if final else ''}).\n{e}")

        chave = (lambda r: f"{r}_teste") if teste else (lambda r: r)
        ok = [r for r in redes if estado.get(chave(r), {}).get("ok")]
        falhas = [r for r in redes if r not in ok]
        hora = dt.datetime.now(ZoneInfo(fuso)).strftime("%d/%m %H:%M")
        if resultados:
            avisos.avisar(f"{'🧪 Teste ok (rascunho, nada foi ao ar)' if teste else '✅ Publicado'}: "
                          f"{titulo} → {', '.join(resultados)}")
        if not falhas:
            if teste:
                status = f"🧪 Teste ok {hora} (rascunho no Buffer)"
            else:
                status = f"✅ Publicado {hora}"
                planos = {estado[r].get("plano") for r in redes}
                if "B" in planos:
                    status += " · plano B"
                estado["concluido"] = True
        else:
            desistiu = all(estado.get(chave(r), {}).get("tentativas", 0) >= max_tent for r in falhas)
            erro = estado.get(chave(falhas[0]), {}).get("erro", "")
            prefixo = "❌ Desisti" if desistiu else "🔁 Vai tentar de novo"
            parte_ok = f" · ok: {', '.join(NOME_REDE[r] for r in ok)}" if ok else ""
            status = f"{prefixo} ({', '.join(NOME_REDE[r] for r in falhas)}){parte_ok}: {erro[:150]}"
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        novo = f"⚠️ {e}"[:300]
        if novo != status_inicial:
            avisos.avisar(f"⚠️ Problema em '{titulo}' (linha {n_linha}): {e}")
        status = novo
    finally:
        gravar_fim()


ORCAMENTO = {"briefings": 6}


def main() -> int:
    cfg = yaml.safe_load((RAIZ / "config.yml").read_text(encoding="utf-8"))
    agora = dt.datetime.now(ZoneInfo(cfg.get("fuso", "America/Sao_Paulo")))
    ORCAMENTO["briefings"] = int((cfg.get("catalogo") or {}).get("max_briefings_por_rodada", 6))
    planilha = Planilha(cfg)
    linhas = planilha.ler()
    if not linhas:
        print("Planilha vazia.")
        return 0
    col = mapear_colunas(linhas[0])
    try:
        if catalogo.catalogar(cfg, planilha, linhas, col, agora):
            linhas = planilha.ler()
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        print(f"Catálogo: erro ({e}). Sigo com o resto.")
    usados = []
    if "id" in col:
        for linha in linhas[1:]:
            v = linha[col["id"]].strip() if col["id"] < len(linha) else ""
            if v.isdigit():
                usados.append(int(v))
    proximo = max(usados, default=0) + 1
    total = 0
    for n, linha in enumerate(linhas[1:], start=2):
        valores = {chave: (linha[i] if i < len(linha) else "") for chave, i in col.items()}
        if not (valores.get("midia", "").strip() or valores.get("briefing", "").strip()):
            continue  # linha vazia
        if _norm(valores.get("titulo", "")).startswith("exemplo"):
            continue
        if "id" in col and not valores.get("id", "").strip():
            valores["id"] = str(proximo)
            planilha.escrever([(n, col["id"], str(proximo))])
            proximo += 1
        total += 1
        processar_linha(n, valores, col, cfg, planilha, agora)
    print(f"{agora:%d/%m/%Y %H:%M} · {total} post(s) olhados.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

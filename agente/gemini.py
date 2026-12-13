"""Gera as legendas com o Gemini, seguindo o guia de voz do programa."""
import base64
import json
import os
import time
from pathlib import Path

import requests

RAIZ = Path(__file__).resolve().parent.parent
URL = "https://generativelanguage.googleapis.com/v1beta/models/{modelo}:generateContent"

LIMITES = {"instagram": 2200, "tiktok": 2200}

JARGAO_PROIBIDO = [
    "virar a chave", "mindset", "melhor versão", "melhor versao", "jornada",
    "a verdade é que", "o importante é", "lembre-se", "permita-se", "você merece",
    "cada um tem seu tempo", "respeite seu processo", "às vezes a gente",
]

REGRAS_POR_REDE = {
    "instagram": (
        "INSTAGRAM: linha 1 = frase real do episódio entre aspas (ou uma cena concreta). "
        "Depois um ou dois parágrafos curtos contando a cena, com autoironia, sem moral da "
        "história. Depois a chamada (episódio, estreia, mandar pra alguém), variando a frase. "
        "Depois a pergunta no formato 'E você: ...? 👇'. Termine com 5 hashtags. "
        "Máximo de 1.200 caracteres."
    ),
    "tiktok": (
        "TIKTOK: uma ou duas frases rápidas, engraçadas, com no máximo um emoji, mais uma "
        "chamada curta. Depois 5 hashtags. Máximo de 300 caracteres."
    ),
}


def _ler(caminho: Path) -> str:
    return caminho.read_text(encoding="utf-8") if caminho.exists() else ""


def _instrucao_sistema(tom: str = "") -> str:
    guia = _ler(RAIZ / "contexto" / "guia-de-voz.md")
    frases = _ler(RAIZ / "contexto" / "banco-de-frases.md")
    bloco_tom = ""
    if tom.strip():
        bloco_tom = f"""
===== TOM DE VOZ ATUAL (aba "Tom de voz" da planilha; vale mais que tudo abaixo) =====
{tom.strip()}
Os exemplos aprovados mostram o tom. Não copie frases deles em posts de outro assunto.
"""
    return f"""Você é o redator de redes sociais do podcast Neuróses Acentuadas.
Escreva SEMPRE em português do Brasil, na voz do programa.
Quem fala são dois caras admitindo as próprias neuroses e rindo delas, nunca um coach:
nada de lição, moral da história, conselho, consolo ou promessa de solução.
{bloco_tom}
Regras que não podem ser quebradas:
- Uma ideia por peça. Termina devolvendo uma pergunta para quem lê. Um CTA só.
- Ácido com ideias, nunca com pessoas. Nenhum nome de pessoa real além de Jeff e Dani.
- Sem jargão de autoajuda ("virar a chave", "mindset", "sua melhor versão", "jornada",
  "propósito" como solução), a não ser para tirar sarro.
- Sem frases de coach: "a verdade é que", "às vezes a gente", "o importante é", "lembre-se",
  "permita-se", "você merece", "cada um tem seu tempo", "respeite seu processo".
- Não repita sempre a mesma chamada final; varie.
- Palavrão só na versão leve ("pra cacete", "pra caramba") e nunca na primeira linha.
- Use frases reais do banco de frases sempre que couber, sem inventar falas.
- Não invente dados, estudos, números nem datas que não estejam no briefing.
- Se o tema tocar em suicídio: sem humor sobre o fato e inclua no fim
  "Se você estiver em sofrimento, o CVV atende 24h pelo 188 ou em cvv.org.br."
- Grafia do nome: "Neuróses Acentuadas"; o @ é @neurosesacentuadas.

===== GUIA DE VOZ E COPY =====
{guia}

===== BANCO DE FRASES =====
{frases}
"""


def _pedido(post: dict, redes: list[str]) -> str:
    regras = "\n".join(REGRAS_POR_REDE[r] for r in redes)
    chaves = ", ".join(f'"{r}"' for r in redes)
    return f"""Escreva a legenda deste post.

Tipo de peça: {post.get('tipo', 'reel')}
Episódio: {post.get('episodio', 'não informado')}
Briefing (o que é o post e o que queremos):
{post.get('briefing', '').strip() or '(sem briefing: use o tema da temporada)'}

{regras}

Responda APENAS com um objeto JSON com as chaves {chaves} e mais a chave
"frase_usada" (a frase do banco de frases que serviu de gancho, ou "" se nenhuma).
"""


def _corrigir(texto: str, rede: str, post: dict) -> tuple[str, list[str]]:
    alertas = []
    texto = texto.strip()
    baixo = texto.lower()
    for termo in JARGAO_PROIBIDO:
        if termo in baixo:
            alertas.append(f"{rede}: a legenda usa '{termo}', que soa como coach. Confira.")
    tema = (post.get("briefing", "") + " " + texto).lower()
    if "suic" in tema and "188" not in texto:
        texto += "\n\nSe você estiver em sofrimento, o CVV atende 24h pelo 188 ou em cvv.org.br."
        alertas.append(f"{rede}: tema sensível, a linha do CVV foi acrescentada.")
    limite = LIMITES[rede]
    if len(texto) > limite:
        corte = texto[:limite].rsplit("\n", 1)[0]
        texto = corte
        alertas.append(f"{rede}: legenda passou de {limite} caracteres e foi cortada.")
    return texto, alertas


def gerar_legendas(post: dict, redes: list[str], cfg: dict, tom: str = "") -> tuple[dict, list[str]]:
    """Devolve ({rede: legenda}, [alertas])."""
    if os.environ.get("SIMULAR") == "1":
        textos = {r: f"[simulação] Legenda de teste para {r}.\nE você?\n#podcast" for r in redes}
        return textos, []

    chave = os.environ.get("GEMINI_API_KEY")
    if not chave:
        raise RuntimeError("Falta o segredo GEMINI_API_KEY no GitHub.")

    corpo = {
        "systemInstruction": {"parts": [{"text": _instrucao_sistema(tom)}]},
        "contents": [{"role": "user", "parts": [{"text": _pedido(post, redes)}]}],
        "generationConfig": {
            "temperature": cfg.get("temperatura", 0.8),
            "responseMimeType": "application/json",
        },
    }

    ultimo_erro = None
    for modelo in cfg.get("modelos", ["gemini-2.5-flash"]):
        for tentativa in range(2):
            try:
                r = requests.post(
                    URL.format(modelo=modelo),
                    headers={"x-goog-api-key": chave, "Content-Type": "application/json"},
                    json=corpo,
                    timeout=120,
                )
            except requests.RequestException as e:
                ultimo_erro = f"{modelo}: {e}"
                time.sleep(5)
                continue
            if r.status_code == 200:
                dados = r.json()
                try:
                    bruto = dados["candidates"][0]["content"]["parts"][0]["text"]
                    resposta = json.loads(bruto)
                except (KeyError, IndexError, json.JSONDecodeError) as e:
                    ultimo_erro = f"{modelo}: resposta inesperada ({e})"
                    continue
                textos, alertas = {}, []
                for rede in redes:
                    texto, al = _corrigir(str(resposta.get(rede, "")), rede, post)
                    if not texto:
                        raise RuntimeError(f"O Gemini não devolveu legenda para {rede}.")
                    textos[rede] = texto
                    alertas += al
                print(f"Legendas geradas com {modelo}.")
                return textos, alertas
            ultimo_erro = f"{modelo}: HTTP {r.status_code} {r.text[:300]}"
            if r.status_code in (404, 400):
                break  # modelo não existe ou não aceita o pedido: tenta o próximo
            time.sleep(20 if r.status_code == 429 else 5)
    raise RuntimeError(f"Nenhum modelo do Gemini respondeu. Último erro: {ultimo_erro}")


# ---------------- Transcrição e descrição de mídia ----------------

def _chamar_json(partes: list[dict], cfg: dict, temperatura: float = 0.2) -> dict:
    """Manda texto + mídia ao Gemini e devolve o JSON da resposta."""
    chave = os.environ.get("GEMINI_API_KEY")
    if not chave:
        raise RuntimeError("Falta o segredo GEMINI_API_KEY no GitHub.")
    corpo = {
        "contents": [{"role": "user", "parts": partes}],
        "generationConfig": {"temperature": temperatura, "responseMimeType": "application/json"},
    }
    ultimo = None
    for modelo in cfg.get("modelos", ["gemini-2.5-flash"]):
        for _ in range(2):
            try:
                r = requests.post(URL.format(modelo=modelo),
                                  headers={"x-goog-api-key": chave,
                                           "Content-Type": "application/json"},
                                  json=corpo, timeout=300)
            except requests.RequestException as e:
                ultimo = f"{modelo}: {e}"
                time.sleep(5)
                continue
            if r.status_code == 200:
                try:
                    texto = r.json()["candidates"][0]["content"]["parts"][0]["text"]
                    return json.loads(texto)
                except (KeyError, IndexError, json.JSONDecodeError) as e:
                    ultimo = f"{modelo}: resposta inesperada ({e})"
                    break
            ultimo = f"{modelo}: HTTP {r.status_code} {r.text[:200]}"
            if r.status_code in (400, 404):
                break
            time.sleep(20 if r.status_code == 429 else 5)
    raise RuntimeError(f"O Gemini não respondeu. Último erro: {ultimo}")


def transcrever(audio: bytes, mime: str, cfg: dict) -> dict:
    """Devolve {"transcricao", "frase_forte", "resumo"} de um corte."""
    if os.environ.get("SIMULAR") == "1":
        return {"transcricao": "[simulação] transcrição", "frase_forte": "[simulação] frase",
                "resumo": "[simulação] resumo"}
    pedido = (
        "Este é o áudio de um corte do podcast Neuróses Acentuadas, com Jeff Barcellos e "
        "Dani Hype, em português do Brasil. Faça três coisas:\n"
        "1. transcricao: transcreva a fala inteira, com pontuação. Corrija só erros óbvios "
        "de reconhecimento; não resuma nem invente.\n"
        "2. frase_forte: a frase mais forte do trecho para usar como gancho, exatamente como "
        "foi dita (pode limpar 'né', 'tipo' e repetições).\n"
        "3. resumo: uma linha dizendo quem fala e o que acontece no trecho.\n"
        'Responda APENAS com JSON: {"transcricao": "...", "frase_forte": "...", "resumo": "..."}'
    )
    partes = [{"text": pedido},
              {"inlineData": {"mimeType": mime, "data": base64.b64encode(audio).decode()}}]
    return _chamar_json(partes, cfg)


def descrever_slides(imagens: list[tuple[bytes, str]], cfg: dict) -> dict:
    """Devolve {"slides": ["...", ...], "resumo": "..."} de um carrossel."""
    if os.environ.get("SIMULAR") == "1":
        return {"slides": [f"[simulação] slide {i + 1}" for i in range(len(imagens))],
                "resumo": "[simulação] carrossel"}
    pedido = (
        "Estas imagens são os slides de um carrossel do podcast Neuróses Acentuadas, na ordem. "
        "Para cada slide, escreva uma linha dizendo o que ele mostra e transcreva o texto que "
        "aparece nele. Depois, uma linha de resumo do carrossel inteiro.\n"
        'Responda APENAS com JSON: {"slides": ["slide 1 ...", "slide 2 ..."], "resumo": "..."}'
    )
    partes = [{"text": pedido}]
    for conteudo, mime in imagens:
        partes.append({"inlineData": {"mimeType": mime,
                                      "data": base64.b64encode(conteudo).decode()}})
    return _chamar_json(partes, cfg)

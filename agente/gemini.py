"""Gera as legendas com o Gemini, seguindo o guia de voz do programa."""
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
]

REGRAS_POR_REDE = {
    "instagram": (
        "INSTAGRAM: linha 1 = gancho que funciona sozinho antes do 'mais' "
        "(de preferência uma frase real do banco de frases). Depois 2 a 4 linhas "
        "curtas de contexto. Depois uma pergunta que devolve a neurose para quem lê. "
        "Depois UM CTA (ordem de preferência: comentar > mandar pra um amigo > "
        "salvar > ouvir, link na bio). Termine com 3 a 5 hashtags em minúsculas. "
        "Máximo de 1.500 caracteres."
    ),
    "tiktok": (
        "TIKTOK: mais curta que a do Instagram. Linha 1 = gancho. Uma linha de "
        "contexto no máximo. Uma pergunta. UM CTA (de preferência comentar). "
        "3 a 5 hashtags em minúsculas. Máximo de 400 caracteres."
    ),
}


def _ler(caminho: Path) -> str:
    return caminho.read_text(encoding="utf-8") if caminho.exists() else ""


def _instrucao_sistema() -> str:
    guia = _ler(RAIZ / "contexto" / "guia-de-voz.md")
    frases = _ler(RAIZ / "contexto" / "banco-de-frases.md")
    return f"""Você é o redator de redes sociais do podcast Neuróses Acentuadas.
Escreva SEMPRE em português do Brasil, na voz do programa descrita no guia abaixo.

Regras que não podem ser quebradas:
- Uma ideia por peça. Termina devolvendo uma pergunta para quem lê. Um CTA só.
- Ácido com ideias, nunca com pessoas. Nenhum nome de pessoa real além de Jeff e Dani.
- Sem jargão de autoajuda ("virar a chave", "mindset", "sua melhor versão", "jornada",
  "propósito" como solução), a não ser para tirar sarro.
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
            alertas.append(f"{rede}: a legenda usa '{termo}'. Confira se é ironia.")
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


def gerar_legendas(post: dict, redes: list[str], cfg: dict) -> tuple[dict, list[str]]:
    """Devolve ({rede: legenda}, [alertas])."""
    if os.environ.get("SIMULAR") == "1":
        textos = {r: f"[simulação] Legenda de teste para {r}.\nE você?\n#podcast" for r in redes}
        return textos, []

    chave = os.environ.get("GEMINI_API_KEY")
    if not chave:
        raise RuntimeError("Falta o segredo GEMINI_API_KEY no GitHub.")

    corpo = {
        "systemInstruction": {"parts": [{"text": _instrucao_sistema()}]},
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

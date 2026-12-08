# Agente de publicação · Neuróses Acentuadas

Publica posts no Instagram e no TikTok do @neurosesacentuadas a partir de uma fila de pastas neste repositório. Roda de graça no GitHub Actions, escreve as legendas com o Gemini na voz do programa e publica pelo Buffer (plano grátis) ou pela API oficial do Instagram.

O passo a passo completo de configuração está no guia que acompanha este repositório.

## Como funciona

```
fila/2026-12-15-corte-ep2/
   post.yml              ← data, redes, briefing, aprovado
   corte.mp4             ← a mídia
   legenda-instagram.txt ← o agente escreve (você pode editar)
   legenda-tiktok.txt    ← o agente escreve (você pode editar)
   estado.json           ← o agente controla
```

1. Você cria a pasta com o `post.yml` e sobe a mídia.
2. Em poucos minutos o agente gera as legendas com o Gemini e avisa no Telegram.
3. Você revisa, edita se quiser, e muda `aprovado: false` para `aprovado: true`.
4. No horário marcado, o agente publica nas duas redes e move a pasta para `publicados/`.

## Arquivos

| Arquivo | Para quê |
|---|---|
| `config.yml` | Liga e desliga aprovação, modo teste, escolhe Buffer ou API direta, IDs dos canais |
| `contexto/` | Guia de voz e banco de frases que o Gemini lê antes de escrever |
| `agente/` | O código (Python) |
| `ferramentas/` | Listar canais do Buffer e renovar o token do Instagram |
| `.github/workflows/` | Agendamentos do GitHub Actions |

## Segredos (Settings > Secrets and variables > Actions)

| Segredo | Obrigatório? |
|---|---|
| `GEMINI_API_KEY` | Sim |
| `BUFFER_API_KEY` | Sim, se alguma rede usa `via: buffer` |
| `IG_ACCESS_TOKEN` | Só com `instagram.via: graph` |
| `GH_PAT` | Só com `instagram.via: graph` (renovação automática do token) |
| `TELEGRAM_BOT_TOKEN` e `TELEGRAM_CHAT_ID` | Opcional, para receber avisos |

## Testar no próprio computador

```bash
pip install -r requirements.txt
SIMULAR=1 python -m agente.main   # não chama nenhuma API
```

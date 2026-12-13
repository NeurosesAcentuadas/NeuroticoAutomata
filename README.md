# Agente de publicação · Neuróses Acentuadas

Publica posts no Instagram e no TikTok do @neurosesacentuadas a partir de uma planilha no Google Sheets. Roda de graça no GitHub Actions, escreve as legendas com o Gemini na voz do programa e publica pelo Buffer (plano grátis) ou pela API oficial do Instagram.

O passo a passo completo de configuração está no guia que acompanha este repositório.

## Como funciona

1. Vocês sobem o vídeo numa pasta do Google Drive e preenchem uma linha na aba **Posts** da planilha (data, redes, link do Drive, briefing).
2. Na rodada seguinte, o agente escreve as legendas nas colunas da planilha e avisa no Telegram.
3. Vocês revisam, editam na célula se quiserem e marcam a caixa **Aprovado**.
4. No horário, o agente publica e escreve o resultado na coluna **Status**.

### Plano A e plano B para a mídia

- **Plano A:** o Buffer baixa o vídeo direto pelo link público do Drive.
- **Plano B:** se o link não funcionar (arquivo não público, página de aviso do Drive, recusa do Buffer), o agente baixa o arquivo com a conta de serviço e envia direto ao Buffer. A coluna Status mostra "· plano B" quando isso acontece.

A rota direta do Instagram (`instagram.via: graph`) só tem o plano A.

## Cadastro automático pela pasta de mídia

Com `catalogo.ativo: true` no `config.yml`, o agente olha a pasta "Mídias para post" no Drive a cada rodada. Cada vídeo marcado com 🟢 no nome vira uma linha na planilha (pasta de imagens com 🟢 no nome vira um carrossel), com título, episódio, tipo, link e a próxima vaga da grade de horários (08:00, 12:30 e 19:30). Em arquivos com "Corte" no nome, o briefing é a transcrição do áudio feita pelo Gemini; em carrosséis, a descrição dos slides.

## Comandos no grupo do Telegram

Com o bot do Apps Script ligado (pasta `telegram-bot/`), o grupo aceita: `/ver N`, `/ajustar N <pedido>`, `/ig N <texto>`, `/tt N <texto>`, `/ambas N <texto>`, `/aprovar N`, `/publicar N` e `/ajuda`. N é o número da coluna ID, que o agente preenche sozinho.

## Arquivos

| Arquivo | Para quê |
|---|---|
| `config.yml` | ID da planilha, aprovação, modo teste, Buffer ou API direta, IDs dos canais |
| `contexto/` | Guia de voz e banco de frases que o Gemini lê antes de escrever |
| `agente/` | O código (Python) |
| `ferramentas/` | Testar o acesso ao Google, listar canais do Buffer, descobrir o ID do grupo do Telegram, renovar o token do Instagram |
| `.github/workflows/` | Agendamentos do GitHub Actions |
| `telegram-bot/` | Bot de comandos do grupo (Google Apps Script, colado dentro da planilha) |

## Segredos (Settings > Secrets and variables > Actions)

| Segredo | Obrigatório? |
|---|---|
| `GOOGLE_SERVICE_ACCOUNT_JSON` | Sim (conteúdo inteiro do arquivo JSON da conta de serviço) |
| `GEMINI_API_KEY` | Sim |
| `BUFFER_API_KEY` | Sim, se alguma rede usa `via: buffer` |
| `IG_ACCESS_TOKEN` e `GH_PAT` | Só com `instagram.via: graph` |
| `TELEGRAM_BOT_TOKEN` e `TELEGRAM_CHAT_ID` | Opcional, para receber avisos |

## Testar no próprio computador

```bash
pip install -r requirements.txt
SIMULAR=1 PLANILHA_LOCAL=planilha.json python -m agente.main   # não chama nenhuma API
```
`planilha.json` é uma lista de linhas (a primeira é o cabeçalho), no mesmo formato da aba Posts.

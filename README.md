# Resumos de vídeos do YouTube

Scripts usados para verificar canais do YouTube, obter legendas, gerar resumos em português e enviar novidades pelo Telegram.

## Branches

- `antigo-bedrock`: versão anterior, que pedia resumos ao AWS Bedrock.
- `atual-luna`: versão atual, que pede resumos ao GPT-6 Luna pelo Gateway autenticado do OpenClaw.

Cada branch contém `scripts/monitor_channel.py` (pipeline canônico das quatro automações horárias) e `scripts/youtube_news_monitor.py` (entrada de compatibilidade que delega ao pipeline canônico).

## Configuração

Os scripts leem `TELEGRAM_BOT_TOKEN_YASMIN` e `TELEGRAM_CHAT_ID_YASMIN` do ambiente. A versão antiga também dependia do perfil AWS local `llm-bedrock`. A versão atual requer o OpenClaw instalado e autenticado no host; ela usa o Node incluído no OpenClaw e solicita explicitamente `openai/gpt-6-luna`. A URI do MongoDB deve ficar no ambiente `YOUTUBE_NEWS_MONGODB_URI` ou no arquivo privado `~/.config/youtube-news-monitor/mongodb-uri`. O pipeline grava metadados e transcrição integral em `Noticias.news`, gera o resumo lendo essa transcrição salva, e grava logs completos em `Noticias.run_logs`. Se o modelo falhar, nenhum trecho bruto da legenda é enviado; o vídeo fica pendente para a próxima execução.

Não coloque tokens, arquivos `.env`, credenciais AWS ou dados de estado do monitor neste repositório.

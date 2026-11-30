# Resumos de vídeos do YouTube

Scripts usados para verificar canais do YouTube, obter legendas, gerar resumos em português e enviar novidades pelo Telegram.

## Branches

- `antigo-bedrock`: versão anterior, que pedia resumos ao AWS Bedrock.
- `atual-luna`: versão atual, que pede resumos ao GPT-6 Luna pelo Gateway autenticado do OpenClaw.

Cada branch contém `scripts/monitor_channel.py` (usado pelas quatro automações horárias) e `scripts/youtube_news_monitor.py` (monitor agregado legado).

## Configuração

Os scripts leem `TELEGRAM_BOT_TOKEN_YASMIN` e `TELEGRAM_CHAT_ID_YASMIN` do ambiente. A versão antiga também dependia do perfil AWS local `llm-bedrock`. A versão atual requer o OpenClaw instalado e autenticado no host; ela solicita explicitamente `openai/gpt-6-luna`.

Não coloque tokens, arquivos `.env`, credenciais AWS ou dados de estado do monitor neste repositório.

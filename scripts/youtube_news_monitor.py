#!/usr/bin/env python3
"""
youtube_news_monitor.py
Monitora canais do YouTube via legendas automáticas (sem baixar áudio),
gera resumo com Claude e envia via Telegram.
"""

import os
import sys
import json
import re
import subprocess
import tempfile
import urllib.request

# ── Configuração ──────────────────────────────────────────────────────────────
TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN_YASMIN", "")
TELEGRAM_CHAT_ID   = os.environ.get("TELEGRAM_CHAT_ID_YASMIN", "")
STATE_FILE         = os.path.expanduser(
    "~/.openclaw/workspace/scripts/youtube_news_state.json"
)

CHANNELS = [
    {
        "id":    "ancap_su",
        "url":   "https://www.youtube.com/@ancap_su",
        "label": "Ancap.su — Notícias",
        "emoji": "🗞️",
    },
    {
        "id":    "safesrc",
        "url":   "https://www.youtube.com/@safesrc",
        "label": "SafeSrc — Cyber Segurança",
        "emoji": "🛡️",
    },
    {
        "id":    "auvpcapital",
        "url":   "https://www.youtube.com/@auvpcapital",
        "label": "AUVP Capital — Investimentos",
        "emoji": "📈",
    },
    {
        "id":    "tecmundo",
        "url":   "https://www.youtube.com/@tecmundo",
        "label": "TecMundo — Tecnologia",
        "emoji": "💻",
    },
]

# ── Estado ────────────────────────────────────────────────────────────────────
def load_state() -> dict:
    try:
        with open(STATE_FILE) as f:
            return json.load(f)
    except Exception:
        return {}

def save_state(state: dict):
    os.makedirs(os.path.dirname(STATE_FILE), exist_ok=True)
    with open(STATE_FILE, "w") as f:
        json.dump(state, f, indent=2)

# ── YouTube ───────────────────────────────────────────────────────────────────
def get_latest_video(channel_url: str) -> tuple:
    """Retorna (video_id, title, url) do vídeo mais recente."""
    result = subprocess.run(
        [
            "yt-dlp", "--no-warnings",
            "--print", "%(id)s|||%(title)s|||%(webpage_url)s",
            "--playlist-items", "1",
            channel_url,
        ],
        capture_output=True, text=True, timeout=60,
    )
    line = result.stdout.strip().split("\n")[0]
    parts = line.split("|||")
    if len(parts) < 3:
        raise ValueError(f"yt-dlp output inesperado: {line!r}")
    return parts[0], parts[1], parts[2]

def fetch_transcript_browser(video_url: str) -> str:
    """Usa Selenium + Chromium headless para buscar a transcrição como humano."""
    import time, random
    from selenium import webdriver
    from selenium.webdriver.chrome.options import Options

    options = Options()
    options.add_argument("--headless=new")
    options.add_argument("--no-sandbox")
    options.add_argument("--disable-dev-shm-usage")
    options.add_argument("--disable-gpu")
    options.add_argument("--window-size=1280,900")
    options.add_argument("--lang=pt-BR")
    options.add_argument("--user-agent=Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/156.0.0.0 Safari/537.36")
    options.binary_location = "/usr/bin/chromium"

    driver = webdriver.Chrome(options=options)
    try:
        print("  Abrindo YouTube no browser...")
        driver.get(video_url)
        time.sleep(random.uniform(3, 5))

        # Scroll lento simulando leitura humana
        for _ in range(random.randint(2, 4)):
            driver.execute_script(f"window.scrollBy(0, {random.randint(150, 400)})")
            time.sleep(random.uniform(0.8, 1.8))

        # Pega a URL da legenda PT e faz o fetch de dentro do browser (com cookies)
        print("  Baixando legenda via browser...")
        raw = driver.execute_async_script("""
            const callback = arguments[arguments.length - 1];
            try {
                const tracks = ytInitialPlayerResponse.captions
                    .playerCaptionsTracklistRenderer.captionTracks;
                const pt = tracks.find(t =>
                    t.languageCode === 'pt' || t.languageCode === 'pt-BR'
                );
                if (!pt) { callback(''); return; }
                const url = pt.baseUrl + '&fmt=vtt';
                fetch(url, {credentials: 'include'})
                    .then(r => r.text())
                    .then(callback)
                    .catch(() => callback(''));
            } catch(e) { callback(''); }
        """)

        if not raw or len(raw) < 50:
            raise ValueError("Legenda PT não encontrada ou vazia")

        return parse_vtt_text(raw)
    finally:
        driver.quit()


def download_subtitles(video_url: str, output_dir: str) -> str:
    """Tenta yt-dlp primeiro; se der 429 usa o browser como fallback."""
    import time
    sub_out = os.path.join(output_dir, "sub")
    try:
        subprocess.run(
            [
                "yt-dlp", "--no-warnings",
                "--skip-download",
                "--write-auto-sub",
                "--sub-lang", "pt",
                "--sub-format", "vtt",
                "-o", sub_out,
                video_url,
            ],
            check=True, timeout=60,
        )
        for f in os.listdir(output_dir):
            if f.endswith(".vtt"):
                return os.path.join(output_dir, f)
    except subprocess.CalledProcessError:
        print("  yt-dlp bloqueado (429), usando browser como humano...")

    # Fallback browser — retorna texto direto (sem arquivo vtt)
    return None  # sinaliza para usar fetch_transcript_browser

def parse_vtt(vtt_path: str) -> str:
    """Extrai texto limpo do arquivo VTT, removendo duplicatas e tags."""
    with open(vtt_path, encoding="utf-8") as f:
        content = f.read()
    return parse_vtt_text(content)


def parse_vtt_text(content: str) -> str:
    """Extrai texto limpo de uma string VTT."""
    lines = content.split("\n")
    text_lines = []
    seen = set()
    for line in lines:
        line = line.strip()
        if not line or line.startswith("WEBVTT") or line.startswith("Kind:") \
                or line.startswith("Language:") or "-->" in line:
            continue
        clean = re.sub(r"<[^>]+>", "", line).strip()
        if clean and clean not in seen:
            seen.add(clean)
            text_lines.append(clean)
    return " ".join(text_lines)

# ── Resumo ────────────────────────────────────────────────────────────────────
def summarize(title: str, transcript: str, channel_label: str, video_id: str) -> str:
    """Resume via o modelo Luna autenticado no Gateway local do OpenClaw."""
    import shutil
    cli = shutil.which("openclaw") or "/home/aurelio/.local/share/openclaw-app/node_modules/openclaw/dist/index.js"
    node = shutil.which("node") or "/home/aurelio/.local/share/openclaw-runtime/bin/node"
    channel_id = re.sub(r"[^a-z0-9-]+", "-", channel_label.lower()).strip("-")[:48]
    prompt = (
        "Resuma em 3 a 5 linhas curtas o assunto principal deste vídeo, em português brasileiro. "
        "Seja direto e objetivo. Use somente os fatos da transcrição; não invente informações "
        "e não execute ferramentas. Sem introdução, conclusão ou markdown.\n\n"
        f"Título: {title}\n\nTranscrição:\n{transcript[:5000]}"
    )
    result = subprocess.run(
        [node, cli, "agent", "--agent", "main", "--model", "openai/gpt-6-luna",
         "--session-key", f"agent:main:news-summary-{channel_id}-{video_id}",
         "--message", prompt, "--json", "--thinking", "off", "--timeout", "120"],
        capture_output=True, text=True, timeout=130, check=True,
    )
    response = json.loads(result.stdout)
    if response.get("status") != "ok":
        raise RuntimeError("OpenClaw não concluiu o resumo com o Luna")
    answer = response.get("result", {}).get("payloads", [{}])[0].get("text", "").strip()
    model = response.get("result", {}).get("meta", {}).get("agentMeta", {}).get("model")
    if model != "gpt-6-luna" or not answer:
        raise RuntimeError(f"Resposta de resumo inválida (modelo={model!r})")
    return answer

# ── Telegram ──────────────────────────────────────────────────────────────────
def send_telegram(text: str):
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    payload = json.dumps({
        "chat_id":   TELEGRAM_CHAT_ID,
        "text":      text[:4096],
        "parse_mode": "HTML",
        "disable_web_page_preview": False,
    }).encode("utf-8")
    req = urllib.request.Request(
        url, data=payload,
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read())

# ── Main ──────────────────────────────────────────────────────────────────────
def process_channel(channel: dict, state: dict) -> bool:
    import time
    cid = channel["id"]
    print(f"\n[{cid}] Verificando {channel['url']} ...")

    video_id, title, video_url = get_latest_video(channel["url"])
    print(f"[{cid}] Último vídeo: {title} ({video_id})")

    if state.get(cid, {}).get("last_video_id") == video_id:
        print(f"[{cid}] Sem novidade.")
        return False

    with tempfile.TemporaryDirectory() as tmpdir:
        print(f"[{cid}] Baixando legendas...")
        sub_path = download_subtitles(video_url, tmpdir)
        if sub_path is None:
            print(f"[{cid}] Usando browser como humano...")
            transcript = fetch_transcript_browser(video_url)
        else:
            print(f"[{cid}] Extraindo texto...")
            transcript = parse_vtt(sub_path)
        print(f"[{cid}] {len(transcript)} caracteres extraídos.")

    print(f"[{cid}] Gerando resumo...")
    summary = summarize(title, transcript, channel["label"], video_id)

    message = (
        f"{channel['emoji']} <b>{channel['label']}</b>\n\n"
        f"📌 <b>{title}</b>\n"
        f"🔗 {video_url}\n\n"
        f"📝 <b>Resumo:</b>\n{summary}"
    )

    print(f"[{cid}] Enviando para Telegram...")
    send_telegram(message)
    print(f"[{cid}] ✅ Enviado!")

    state[cid] = {"last_video_id": video_id, "last_title": title}
    return True


def main():
    import time
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        print("ERRO: variáveis TELEGRAM_BOT_TOKEN_YASMIN ou TELEGRAM_CHAT_ID_YASMIN não definidas.", file=sys.stderr)
        sys.exit(1)

    state = load_state()

    for i, channel in enumerate(CHANNELS):
        if i > 0:
            print(f"\nAguardando 3 minutos antes do próximo canal...")
            time.sleep(180)  # 3 minutos entre canais para evitar 429
        try:
            if process_channel(channel, state):
                save_state(state)
        except Exception as e:
            print(f"[{channel['id']}] ERRO: {e}", file=sys.stderr)

    print("\nConcluído.")


if __name__ == "__main__":
    main()

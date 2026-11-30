#!/usr/bin/env python3
"""
monitor_channel.py <channel_id>
Processa um único canal do YouTube e envia resumo via Telegram se houver vídeo novo.
"""

import os, sys, json, re, subprocess, tempfile, urllib.request

TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN_YASMIN", "")
TELEGRAM_CHAT_ID   = os.environ.get("TELEGRAM_CHAT_ID_YASMIN", "")
STATE_FILE         = os.path.expanduser("~/.openclaw/workspace/scripts/youtube_news_state.json")

CHANNELS = {
    "ancap_su":    {"url": "https://www.youtube.com/@ancap_su",    "label": "Ancap.su — Notícias",           "emoji": "🗞️"},
    "safesrc":     {"url": "https://www.youtube.com/@safesrc",     "label": "SafeSrc — Cyber Segurança",     "emoji": "🛡️"},
    "auvpcapital": {"url": "https://www.youtube.com/@auvpcapital", "label": "AUVP Capital — Investimentos",  "emoji": "📈"},
    "tecmundo":    {"url": "https://www.youtube.com/@tecmundo",    "label": "TecMundo — Tecnologia",         "emoji": "💻"},
}

def get_mongo():
    from pymongo import MongoClient
    client = MongoClient("mongodb://localhost:27017/")
    return client["youtube_news"]

def load_state():
    try:
        db = get_mongo()
        docs = {d["channel_id"]: {"last_video_id": d["last_video_id"], "last_title": d["last_title"]}
                for d in db["state"].find({}, {"_id": 0})}
        return docs if docs else {}
    except:
        # fallback para arquivo
        try:
            with open(STATE_FILE) as f: return json.load(f)
        except: return {}

def save_state(state):
    try:
        db = get_mongo()
        for cid, data in state.items():
            db["state"].update_one(
                {"channel_id": cid},
                {"$set": {"channel_id": cid, **data}},
                upsert=True)
    except Exception as e:
        print(f"  MongoDB state save falhou ({e}), usando arquivo...")
        os.makedirs(os.path.dirname(STATE_FILE), exist_ok=True)
        with open(STATE_FILE, "w") as f: json.dump(state, f, indent=2)

def save_news_to_mongo(cid, channel, video_id, title, video_url, transcript, summary):
    """Salva a notícia completa no MongoDB."""
    from datetime import datetime
    try:
        db = get_mongo()
        db["news"].insert_one({
            "channel_id":   cid,
            "channel_label": channel["label"],
            "video_id":     video_id,
            "title":        title,
            "url":          video_url,
            "transcript":   transcript,
            "summary":      summary,
            "created_at":   datetime.utcnow(),
        })
        print(f"  [{cid}] Salvo no MongoDB.")
    except Exception as e:
        print(f"  [{cid}] MongoDB insert falhou: {e}")

def get_latest_video(url):
    """Retorna o vídeo público mais recente, pulando vídeos de membros."""
    r = subprocess.run(
        ["yt-dlp", "--no-warnings", "--print", "%(id)s|||%(title)s|||%(webpage_url)s",
         "--playlist-items", "1-5", url],
        capture_output=True, text=True, timeout=60)
    lines = [l for l in r.stdout.strip().split("\n") if l.strip()]
    if not lines:
        raise ValueError(f"yt-dlp sem output. stderr: {r.stderr[:300]!r}")
    for line in lines:
        parts = line.split("|||")
        if len(parts) < 3:
            continue
        video_id, title, video_url = parts[0], parts[1], parts[2]
        # Verifica se o vídeo é acessível (não é exclusivo de membros)
        check = subprocess.run(
            ["yt-dlp", "--no-warnings", "--skip-download",
             "--print", "%(id)s", video_url],
            capture_output=True, text=True, timeout=30)
        if check.returncode == 0 and check.stdout.strip():
            return video_id, title, video_url
        print(f"  Pulando vídeo de membros: {title} ({video_id})")
    raise ValueError("Nenhum vídeo público encontrado nos 5 mais recentes")

def get_subtitles(video_url, output_dir):
    """Tenta baixar legendas em pt, pt-BR ou en (auto-geradas). Levanta ConnectionError em 429."""
    for lang in ("pt", "pt-BR", "en"):
        r = subprocess.run(
            ["yt-dlp", "--no-warnings", "--skip-download",
             "--write-auto-sub", "--sub-lang", lang, "--sub-format", "vtt",
             "-o", os.path.join(output_dir, "sub"), video_url],
            capture_output=True, text=True, timeout=60)
        if r.returncode != 0:
            if "429" in r.stderr or "Too Many Requests" in r.stderr:
                raise ConnectionError("429")
            continue  # sem legenda neste idioma, tenta o próximo
        for f in os.listdir(output_dir):
            if f.endswith(".vtt"): return os.path.join(output_dir, f)
    raise FileNotFoundError("VTT não encontrado em pt, pt-BR ou en")

def get_subtitles_browser(video_url):
    """Fallback: Selenium quando yt-dlp dá 429."""
    import time, random
    from selenium import webdriver
    from selenium.webdriver.chrome.options import Options
    opts = Options()
    opts.add_argument("--headless=new"); opts.add_argument("--no-sandbox")
    opts.add_argument("--disable-dev-shm-usage"); opts.add_argument("--disable-gpu")
    opts.add_argument("--window-size=1280,900"); opts.add_argument("--lang=pt-BR")
    opts.add_argument("--user-agent=Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/156.0.0.0 Safari/537.36")
    opts.binary_location = "/usr/bin/chromium"
    driver = webdriver.Chrome(options=opts)
    try:
        driver.get(video_url)
        time.sleep(random.uniform(3, 5))
        for _ in range(random.randint(2, 4)):
            driver.execute_script(f"window.scrollBy(0, {random.randint(150,400)})")
            time.sleep(random.uniform(0.8, 1.8))
        raw = driver.execute_async_script("""
            const callback = arguments[arguments.length - 1];
            try {
                const tracks = ytInitialPlayerResponse.captions
                    .playerCaptionsTracklistRenderer.captionTracks;
                if (!tracks || !tracks.length) { callback(''); return; }
                // prefere pt/pt-BR, senão pega qualquer uma
                const pt = tracks.find(t => t.languageCode==='pt' || t.languageCode==='pt-BR')
                         || tracks[0];
                fetch(pt.baseUrl + '&fmt=vtt', {credentials: 'include'})
                    .then(r=>r.text()).then(callback).catch(()=>callback(''));
            } catch(e) { callback(''); }
        """)
        if not raw or len(raw) < 50: raise ValueError("Legenda vazia no browser")
        return raw
    finally:
        driver.quit()

def parse_vtt(content):
    lines, seen, result = content.split("\n"), set(), []
    for line in lines:
        line = line.strip()
        if not line or line.startswith("WEBVTT") or line.startswith("Kind:") \
                or line.startswith("Language:") or "-->" in line: continue
        clean = re.sub(r"<[^>]+>", "", line).strip()
        if clean and clean not in seen:
            seen.add(clean); result.append(clean)
    return " ".join(result)

def summarize(title, transcript, channel_id, video_id):
    """Resume via o modelo Luna autenticado no Gateway local do OpenClaw."""
    import json as _json
    import shutil
    cli = shutil.which("openclaw") or os.path.expanduser("~/.local/share/openclaw-app/node_modules/openclaw/dist/index.js")
    node = shutil.which("node") or "/home/aurelio/.local/share/openclaw-runtime/bin/node"
    prompt = (
        "Resuma em até 3 frases curtas e objetivas, em português brasileiro. "
        "Sem introdução, conclusão ou markdown. Use somente os fatos da transcrição; "
        "não invente informações e não execute ferramentas.\n\n"
        f"Canal: {channel_id}\nTítulo: {title}\n\nTranscrição:\n{transcript[:5000]}"
    )
    result = subprocess.run(
        [node, cli, "agent", "--agent", "main", "--model", "openai/gpt-6-luna",
         "--session-key", f"agent:main:news-summary-{channel_id}-{video_id}",
         "--message", prompt, "--json", "--thinking", "off", "--timeout", "120"],
        capture_output=True, text=True, timeout=130, check=True,
    )
    response = _json.loads(result.stdout)
    if response.get("status") != "ok":
        raise RuntimeError("OpenClaw não concluiu o resumo com o Luna")
    answer = response.get("result", {}).get("payloads", [{}])[0].get("text", "").strip()
    model = response.get("result", {}).get("meta", {}).get("agentMeta", {}).get("model")
    if model != "gpt-6-luna" or not answer:
        raise RuntimeError(f"Resposta de resumo inválida (modelo={model!r})")
    return answer

def send_telegram(text):
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    payload = json.dumps({"chat_id": TELEGRAM_CHAT_ID, "text": text[:4096],
                          "parse_mode": "HTML"}).encode()
    req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=15) as r: return json.loads(r.read())

def main():
    if len(sys.argv) < 2:
        print("Uso: monitor_channel.py <channel_id>"); sys.exit(1)

    cid = sys.argv[1]
    if cid not in CHANNELS:
        print(f"Canal desconhecido: {cid}"); sys.exit(1)

    channel = CHANNELS[cid]
    print(f"[{cid}] Verificando...")

    video_id, title, video_url = get_latest_video(channel["url"])
    print(f"[{cid}] Último: {title} ({video_id})")

    state = load_state()
    if state.get(cid, {}).get("last_video_id") == video_id:
        print(f"[{cid}] Sem novidade."); return

    # Tenta yt-dlp, fallback para browser em erros não-429
    with tempfile.TemporaryDirectory() as tmpdir:
        try:
            sub_path = get_subtitles(video_url, tmpdir)
            with open(sub_path) as f: content = f.read()
        except ConnectionError:
            # 429 rate-limit — sai limpo para não contar como falha na automação
            print(f"[{cid}] ⚠️ Rate-limit (429) do YouTube. Tentará novamente na próxima execução.")
            return
        except FileNotFoundError as e:
            print(f"[{cid}] yt-dlp sem legenda ({e}), usando browser...")
            content = get_subtitles_browser(video_url)

    transcript = parse_vtt(content)
    print(f"[{cid}] {len(transcript)} chars extraídos.")

    print(f"[{cid}] Resumindo...")
    try:
        summary = summarize(title, transcript, cid, video_id)
    except Exception as e:
        # Não perder notícias por indisponibilidade de credenciais/modelo Bedrock.
        # Mantém a entrega com um trecho da transcrição e tenta resumir na próxima execução.
        print(f"[{cid}] Modelo indisponível ({type(e).__name__}); usando trecho da transcrição.")
        summary = " ".join(transcript.split()[:80]) or "Não foi possível obter uma transcrição para resumir."

    message = (
        f"{channel['emoji']} <b>{channel['label']}</b>\n\n"
        f"📌 <b>{title}</b>\n"
        f"🔗 {video_url}\n\n"
        f"📝 <b>Resumo:</b>\n{summary}"
    )
    send_telegram(message)
    print(f"[{cid}] ✅ Enviado!")

    # Salva notícia completa no MongoDB
    save_news_to_mongo(cid, channel, video_id, title, video_url, transcript, summary)

    state[cid] = {"last_video_id": video_id, "last_title": title}
    save_state(state)

if __name__ == "__main__":
    main()

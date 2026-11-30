#!/usr/bin/env python3
"""Compatibilidade: executa o pipeline canônico para cada canal monitorado."""

import subprocess
import sys
import time
from pathlib import Path

CHANNEL_IDS = ("ancap_su", "safesrc", "auvpcapital", "tecmundo")


def main() -> int:
    processor = Path(__file__).with_name("monitor_channel.py")
    failed = False
    for index, channel_id in enumerate(CHANNEL_IDS):
        if index:
            print("Aguardando 3 minutos antes do próximo canal...", flush=True)
            time.sleep(180)
        result = subprocess.run([sys.executable, str(processor), channel_id], check=False)
        failed = failed or result.returncode != 0
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())

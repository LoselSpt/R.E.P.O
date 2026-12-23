"""
Notificação por Telegram (Fase 8). Token e chat id vêm só de variáveis de ambiente; nada é gravado em arquivo.

- `ZAEDRO_TELEGRAM_TOKEN`: token do bot (BotFather).
- `ZAEDRO_TELEGRAM_CHAT_ID`: id numérico do chat fixo que recebe as mensagens.

O texto enviado é sempre montado pelo Python a partir de templates (`nucleo.NOTIFICATION_TEMPLATES`), nunca repassado
cru de um LLM nem de conteúdo de terceiros. Limite do Telegram: ~1 mensagem por segundo por chat.
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable

TELEGRAM_API = "https://api.telegram.org"
MAX_TEXT = 3500  # o Telegram aceita 4096; folga para o resumo diário
MIN_INTERVAL_S = 1.1


class TelegramNotifier:
    def __init__(self, token_env: str = "ZAEDRO_TELEGRAM_TOKEN", chat_env: str = "ZAEDRO_TELEGRAM_CHAT_ID",
                 *, opener: Callable[..., Any] | None = None, sleep: Callable[[float], None] = time.sleep):
        self.token_env = token_env
        self.chat_env = chat_env
        self._opener = opener or urllib.request.urlopen
        self._sleep = sleep
        self._last_send = 0.0

    def _creds(self) -> tuple[str, str]:
        return os.environ.get(self.token_env, "").strip(), os.environ.get(self.chat_env, "").strip()

    def configured(self) -> bool:
        token, chat = self._creds()
        return bool(token) and bool(chat)

    def missing(self) -> list[str]:
        token, chat = self._creds()
        return [name for name, val in ((self.token_env, token), (self.chat_env, chat)) if not val]

    def send(self, text: str) -> tuple[bool, str]:
        """Envia uma mensagem. Devolve (ok, status) sem nunca expor o token em mensagens de erro."""
        token, chat = self._creds()
        if not token or not chat:
            return False, "telegram_nao_configurado"
        wait = MIN_INTERVAL_S - (time.monotonic() - self._last_send)
        if wait > 0:
            self._sleep(wait)
        body = urllib.parse.urlencode({
            "chat_id": chat, "text": text[:MAX_TEXT], "disable_web_page_preview": "true",
        }).encode("utf-8")
        req = urllib.request.Request(f"{TELEGRAM_API}/bot{token}/sendMessage", data=body, method="POST")
        try:
            with self._opener(req, timeout=20) as resp:
                payload = json.loads(resp.read().decode("utf-8") or "{}")
            self._last_send = time.monotonic()
            return bool(payload.get("ok")), "ok" if payload.get("ok") else f"api:{payload.get('error_code', '?')}"
        except urllib.error.HTTPError as exc:
            self._last_send = time.monotonic()
            return False, f"http:{exc.code}"
        except (urllib.error.URLError, OSError, ValueError) as exc:
            return False, f"rede:{type(exc).__name__}"


def digest_text(rows: list[Any], dia: str) -> str:
    """Resumo diário: uma linha por notificação pendente, agrupada por rotina (os textos já são templates)."""
    if not rows:
        return f"Zaedro — resumo de {dia}: nenhuma novidade."
    lines = [f"Zaedro — resumo de {dia} ({len(rows)} item(ns)):"]
    by_routine: dict[str, list[str]] = {}
    for r in rows:
        by_routine.setdefault(r["rotina"], []).append(r["texto"])
    for rotina, texts in sorted(by_routine.items()):
        lines.append(f"• {rotina}:")
        lines += [f"  - {t}" for t in texts]
    text = "\n".join(lines)
    return text if len(text) <= MAX_TEXT else text[: MAX_TEXT - 40] + "\n… (veja Runs/ no cofre)"

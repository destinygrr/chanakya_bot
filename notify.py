import threading

import requests

import config as C


class Telegram:
    def __init__(self, token, chat_id):
        if not token or not chat_id:
            raise SystemExit("TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID missing")
        self.base = f"https://api.telegram.org/bot{token}/"
        self.chat_id = chat_id

    def _post(self, method, **kw):
        try:
            r = requests.post(self.base + method, timeout=30, **kw)
            if r.ok:
                return True
            print(f"Telegram error {r.status_code}: {r.text[:200]}")
        except requests.RequestException as e:
            print(f"Telegram error: {type(e).__name__}")  # never print the URL (holds the token)
        return False

    def send(self, text):
        print(text)
        return self._post("sendMessage", data={"chat_id": self.chat_id, "text": f"🏹 {C.BOT_NAME} (PAPER)\n{text}"})

    def send_later(self, text):
        """Alert without delaying price checks."""
        threading.Thread(target=self.send, args=(text,)).start()

    def send_file(self, path, caption):
        with open(path, "rb") as f:
            return self._post("sendDocument", data={"chat_id": self.chat_id, "caption": caption},
                              files={"document": f})

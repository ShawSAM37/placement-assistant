"""Minimal Telegram Bot API client (long polling, inline buttons)."""
import httpx

from . import config


class Telegram:
    def __init__(self, token=None, chat_id=None):
        self.token = token or config.TELEGRAM_BOT_TOKEN
        self.chat_id = str(chat_id or config.TELEGRAM_CHAT_ID)
        if not self.token:
            raise RuntimeError("TELEGRAM_BOT_TOKEN is not set")
        self.base = f"https://api.telegram.org/bot{self.token}"

    def call(self, method, http_timeout=30, **params):
        r = httpx.post(f"{self.base}/{method}", json=params, timeout=http_timeout)
        data = r.json()
        if not data.get("ok"):
            raise RuntimeError(f"Telegram {method} failed: {data.get('description')}")
        return data["result"]

    def send(self, text, buttons=None):
        """buttons: list of rows, each a list of (label, callback_data)."""
        params = {"chat_id": self.chat_id, "text": text[:4000], "disable_web_page_preview": True}
        if buttons:
            params["reply_markup"] = {"inline_keyboard": [
                [{"text": l, "callback_data": d} for l, d in row] for row in buttons]}
        return self.call("sendMessage", **params)

    def send_photo(self, path, caption=""):
        with open(path, "rb") as f:
            r = httpx.post(f"{self.base}/sendPhoto", data={"chat_id": self.chat_id, "caption": caption[:1000]},
                           files={"photo": f}, timeout=60)
        if not r.json().get("ok"):
            raise RuntimeError(f"sendPhoto failed: {r.text[:200]}")

    def answer(self, cb_id, text=""):
        try:
            self.call("answerCallbackQuery", callback_query_id=cb_id, text=text[:200])
        except Exception:
            pass

    def clear_buttons(self, message):
        try:
            self.call("editMessageReplyMarkup", chat_id=message["chat"]["id"],
                      message_id=message["message_id"], reply_markup={"inline_keyboard": []})
        except Exception:
            pass

    def edit_buttons(self, message, buttons):
        """Redraw the buttons of an existing message (e.g. a multi-select toggle)."""
        try:
            self.call("editMessageReplyMarkup", chat_id=message["chat"]["id"], message_id=message["message_id"],
                      reply_markup={"inline_keyboard": [[{"text": l, "callback_data": d} for l, d in row]
                                                        for row in buttons or []]})
        except Exception:
            pass

    def delete_message(self, message):
        """Delete a message (used to remove sensitive replies right after they are used)."""
        try:
            self.call("deleteMessage", chat_id=message["chat"]["id"], message_id=message["message_id"])
            return True
        except Exception:
            return False

    def updates(self, offset=None, timeout=20):
        params = {"timeout": timeout, "allowed_updates": ["message", "callback_query"]}
        if offset:
            params["offset"] = offset
        return self.call("getUpdates", http_timeout=timeout + 15, **params)

    def authorized(self, update) -> bool:
        """Only the configured chat may control the bot."""
        src = (update.get("message") or (update.get("callback_query") or {}).get("message") or {})
        sender = (update.get("message") or update.get("callback_query") or {}).get("from", {})
        return str(src.get("chat", {}).get("id")) == self.chat_id and str(sender.get("id")) == self.chat_id

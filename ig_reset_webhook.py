import asyncio
import logging
import os
import threading
import time

import requests
from flask import Flask, jsonify, request
from telegram import Update

import ig_reset_bot as botmod

logging.basicConfig(
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    level=logging.INFO,
)
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)

app = Flask(__name__)

_application = None
_loop = None
_init_lock = threading.Lock()
_ping_started = False
_ping_lock = threading.Lock()


def _ping_target():
    explicit = os.environ.get("SELF_PING_URL", "").strip()
    if explicit:
        return explicit
    base = os.environ.get("RENDER_EXTERNAL_URL", "").strip()
    if base:
        return base.rstrip("/") + "/health"
    return ""


def _ping_loop(target, interval):
    while True:
        time.sleep(interval)
        try:
            resp = requests.get(target, timeout=30)
            logging.info("self-ping status=%s url=%s", resp.status_code, target)
        except Exception as exc:
            logging.warning("self-ping failed url=%s err=%s", target, exc)


def start_ping_thread():
    global _ping_started
    with _ping_lock:
        if _ping_started:
            return
        target = _ping_target()
        if not target:
            logging.info("self-ping disabled: no RENDER_EXTERNAL_URL or SELF_PING_URL")
            return
        try:
            interval = max(5, int(os.environ.get("SELF_PING_INTERVAL", "600")))
        except ValueError:
            interval = 600
        thread = threading.Thread(
            target=_ping_loop,
            args=(target, interval),
            daemon=True,
            name="self-ping",
        )
        thread.start()
        _ping_started = True
        logging.info("self-ping started url=%s interval=%ss", target, interval)


def _ensure_application():
    global _application, _loop
    if _application is not None:
        return _application, _loop
    with _init_lock:
        if _application is None:
            botmod.load_store()
            try:
                botmod.start_monitor_scheduler()
            except Exception:
                logging.exception("monitor scheduler failed to start")
            application = botmod.build_application(webhook=True)
            loop = asyncio.new_event_loop()
            thread = threading.Thread(target=loop.run_forever, daemon=True)
            thread.start()
            asyncio.run_coroutine_threadsafe(
                application.initialize(), loop
            ).result(timeout=60)
            asyncio.run_coroutine_threadsafe(
                application.start(), loop
            ).result(timeout=60)
            _application = application
            _loop = loop
    return _application, _loop


@app.route("/health", methods=["GET"])
def health():
    return jsonify({"ok": True, "service": "pcczy-reset-bot"})


@app.route("/webhook/<secret>", methods=["POST"])
def webhook(secret):
    expected = os.environ.get("WEBHOOK_SECRET", "")
    if not expected or secret != expected:
        return "not found", 404
    data = request.get_json(force=True, silent=True)
    if not isinstance(data, dict):
        return "bad request", 400
    try:
        application, loop = _ensure_application()
        update = Update.de_json(data, application.bot)
        future = asyncio.run_coroutine_threadsafe(
            application.process_update(update), loop
        )
        future.result(timeout=120)
        return "ok", 200
    except Exception:
        logging.exception("webhook processing failed")
        return "error", 500


_bg_init_started = False
_bg_init_lock = threading.Lock()


def start_background_init():
    """Load state and start Telegram/monitoring in the background after boot."""
    global _bg_init_started
    with _bg_init_lock:
        if _bg_init_started:
            return
        _bg_init_started = True

    def _init():
        try:
            _ensure_application()
            logging.info("background application init complete")
        except Exception:
            logging.exception("background application init failed")

    threading.Thread(target=_init, name="tg-bot-init", daemon=True).start()


start_ping_thread()
start_background_init()


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8080"))
    app.run(host="0.0.0.0", port=port)

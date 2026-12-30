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
_init_done = threading.Event()
_init_error = None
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


def _initialize_application():
    """Synchronously initialize the Telegram application. Called once at startup."""
    global _application, _loop, _init_error
    try:
        logging.info("Starting Telegram application initialization...")
        botmod.load_store()
        logging.info("State loaded from GitHub/local")
        try:
            botmod.start_monitor_scheduler()
            logging.info("Monitor scheduler started")
        except Exception:
            logging.exception("monitor scheduler failed to start")

        application = botmod.build_application(webhook=True)
        logging.info("Telegram application built")

        loop = asyncio.new_event_loop()
        thread = threading.Thread(target=loop.run_forever, daemon=True, name="tg-event-loop")
        thread.start()
        logging.info("Event loop thread started")

        # Initialize and start the application with shorter timeout
        future_init = asyncio.run_coroutine_threadsafe(application.initialize(), loop)
        future_init.result(timeout=30)
        logging.info("Telegram application initialized")

        future_start = asyncio.run_coroutine_threadsafe(application.start(), loop)
        future_start.result(timeout=30)
        logging.info("Telegram application started")

        _application = application
        _loop = loop
        logging.info("Telegram application initialization COMPLETE")
    except Exception as exc:
        _init_error = exc
        logging.exception("Telegram application initialization FAILED")
        raise
    finally:
        _init_done.set()


def ensure_application():
    """Get the initialized application, waiting for initialization if needed."""
    global _application, _loop
    if _application is not None:
        return _application, _loop

    # Wait for background initialization to complete (with timeout)
    if not _init_done.wait(timeout=60):
        logging.error("Initialization timed out after 60s")
        if _init_error:
            raise _init_error
        raise RuntimeError("Application initialization timed out")

    if _init_error:
        raise _init_error

    if _application is None:
        raise RuntimeError("Application not initialized")

    return _application, _loop


# Start initialization in background thread at module load (gunicorn worker startup)
_init_thread = threading.Thread(target=_initialize_application, name="tg-init", daemon=True)
_init_thread.start()

# Also start ping thread
start_ping_thread()


@app.route("/health", methods=["GET"])
def health():
    return jsonify({"ok": True, "service": "pcczy-reset-bot"})


@app.route("/ready", methods=["GET"])
def ready():
    """Readiness probe - returns 200 only when Telegram app is fully initialized."""
    if _init_error:
        return jsonify({"ok": False, "error": str(_init_error)}), 503
    if not _init_done.is_set():
        return jsonify({"ok": False, "initializing": True}), 503
    return jsonify({"ok": True, "initialized": True})


@app.route("/webhook/<secret>", methods=["POST"])
def webhook(secret):
    expected = os.environ.get("WEBHOOK_SECRET", "")
    if not expected or secret != expected:
        return "not found", 404
    data = request.get_json(force=True, silent=True)
    if not isinstance(data, dict):
        return "bad request", 400
    try:
        application, loop = ensure_application()
        update = Update.de_json(data, application.bot)
        future = asyncio.run_coroutine_threadsafe(
            application.process_update(update), loop
        )
        future.result(timeout=120)
        return "ok", 200
    except Exception:
        logging.exception("webhook processing failed")
        return "error", 500


if __name__ == "__main__":
    # For local development: wait for init to complete
    _init_thread.join(timeout=60)
    if _init_error:
        raise _init_error
    port = int(os.environ.get("PORT", "8080"))
    app.run(host="0.0.0.0", port=port)

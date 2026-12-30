"""
Flask webhook entrypoint for Render deployment.
Lazy initialization inside first webhook request.
"""

import asyncio
import logging
import os
import sys
import threading
import time

import requests
from flask import Flask, jsonify, request
from telegram import Update

import ig_reset_bot as botmod

logging.basicConfig(
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    level=logging.INFO,
    stream=sys.stdout,
)
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)

app = Flask(__name__)

# Global state - initialized lazily
_application = None
_loop = None
_loop_thread = None
_init_lock = threading.Lock()
_init_done = False
_init_error = None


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
    try:
        target = _ping_target()
        if not target:
            return
        interval = max(5, int(os.environ.get("SELF_PING_INTERVAL", "600")))
        t = threading.Thread(target=_ping_loop, args=(target, interval), daemon=True, name="self-ping")
        t.start()
        logging.info("self-ping started url=%s interval=%ss", target, interval)
    except Exception:
        logging.exception("Failed to start ping thread")


async def _keepalive():
    while True:
        await asyncio.sleep(60)


def _initialize_bot():
    """Initialize bot and event loop. Called once with lock held."""
    global _application, _loop, _loop_thread, _init_done, _init_error
    
    try:
        logging.info("Lazy init: loading state...")
        botmod.load_store()
        try:
            botmod.start_monitor_scheduler()
        except Exception:
            logging.exception("Monitor scheduler failed")
        
        application = botmod.build_application(webhook=True)
        
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        _loop = loop
        
        logging.info("Lazy init: initializing bot...")
        loop.run_until_complete(application.initialize())
        loop.run_until_complete(application.start())
        
        loop.create_task(_keepalive())
        
        _application = application
        
        # Run event loop in background thread
        def run_loop():
            loop.run_forever()
        
        _loop_thread = threading.Thread(target=run_loop, daemon=True, name="tg-event-loop")
        _loop_thread.start()
        
        _init_done = True
        _init_error = None
        logging.info("Lazy init: COMPLETE")
        
    except Exception as exc:
        _init_error = exc
        logging.exception("Lazy init FAILED")
        raise


def ensure_application():
    """Ensure bot is initialized, initializing lazily on first call."""
    global _init_done
    
    if _init_done:
        return _application, _loop
    
    with _init_lock:
        if _init_done:
            return _application, _loop
        
        if _init_error:
            raise _init_error
        
        # Initialize now
        _initialize_bot()
        return _application, _loop


# Start ping thread immediately
start_ping_thread()


@app.route("/health", methods=["GET"])
def health():
    return jsonify({"ok": True, "service": "pcczy-reset-bot"})


@app.route("/ready", methods=["GET"])
def ready():
    return jsonify({
        "ok": _init_done,
        "initialized": _init_done,
    })


@app.route("/debug", methods=["GET"])
def debug():
    return jsonify({
        "ok": True,
        "initialized": _init_done,
        "error": str(_init_error) if _init_error else None,
        "loop_thread_alive": _loop_thread.is_alive() if _loop_thread else False,
    })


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
        future.result(timeout=60)
        return "ok", 200
    except Exception as exc:
        logging.exception("Webhook failed: %s", type(exc).__name__)
        return "error", 500


if __name__ == "__main__":
    # For local testing
    port = int(os.environ.get("PORT", "8080"))
    app.run(host="0.0.0.0", port=port)

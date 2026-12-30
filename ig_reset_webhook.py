"""
Flask webhook entrypoint for Render deployment.
Run bot in main thread, Flask in background thread.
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

# Initialize bot FIRST, before Flask
logging.info("=== Initializing bot in main thread ===")
botmod.load_store()
logging.info("State loaded")
try:
    botmod.start_monitor_scheduler()
    logging.info("Monitor scheduler started")
except Exception:
    logging.exception("Monitor scheduler failed")

application = botmod.build_application(webhook=True)
logging.info("Telegram application built")

_loop = asyncio.new_event_loop()
asyncio.set_event_loop(_loop)
logging.info("Event loop created in main thread")

# Initialize and start the bot
_loop.run_until_complete(application.initialize())
logging.info("Telegram application initialized")
_loop.run_until_complete(application.start())
logging.info("Telegram application started")

# Keepalive
async def _keepalive():
    while True:
        await asyncio.sleep(60)

_loop.create_task(_keepalive())
logging.info("Bot fully initialized and ready")

# Now create Flask app
app = Flask(__name__)


def _run_flask():
    """Run Flask in a separate thread."""
    port = int(os.environ.get("PORT", "8080"))
    # Use waitress or simple server for production
    from werkzeug.serving import run_simple
    run_simple("0.0.0.0", port, app, threaded=True, use_reloader=False)


# Start Flask in background thread
_flask_thread = threading.Thread(target=_run_flask, daemon=True, name="flask-server")
_flask_thread.start()
logging.info("Flask server thread started")

# Give Flask a moment to start
time.sleep(1)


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


start_ping_thread()


# Run the event loop in the MAIN thread (this blocks forever)
# Gunicorn will manage this process
def main():
    logging.info("Entering main event loop...")
    try:
        _loop.run_forever()
    except KeyboardInterrupt:
        logging.info("Shutdown signal received")
    except Exception:
        logging.exception("Event loop crashed")
    finally:
        _loop.stop()
        _loop.close()


# For gunicorn: we need to expose the Flask app and run the loop
# But gunicorn expects to manage the process. So we run the loop here.
if __name__ == "__main__":
    main()
else:
    # When imported by gunicorn, start the loop in a thread
    _loop_thread = threading.Thread(target=_loop.run_forever, daemon=True, name="tg-event-loop")
    _loop_thread.start()
    logging.info("Event loop thread started for gunicorn")


@app.route("/health", methods=["GET"])
def health():
    return jsonify({"ok": True, "service": "pcczy-reset-bot"})


@app.route("/ready", methods=["GET"])
def ready():
    return jsonify({"ok": True, "initialized": True})


@app.route("/debug", methods=["GET"])
def debug():
    return jsonify({
        "ok": True,
        "main_loop_running": _loop_thread.is_alive() if '_loop_thread' in globals() else "main",
        "flask_thread_alive": _flask_thread.is_alive(),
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
        update = Update.de_json(data, application.bot)
        future = asyncio.run_coroutine_threadsafe(
            application.process_update(update), _loop
        )
        future.result(timeout=60)
        return "ok", 200
    except Exception as exc:
        logging.exception("Webhook processing failed: %s", type(exc).__name__)
        return "error", 500

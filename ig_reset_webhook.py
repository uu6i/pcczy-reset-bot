"""
Flask webhook entrypoint for Render deployment.
Robust event loop management with watchdog and error capture.
"""

import asyncio
import logging
import os
import sys
import threading
import time
import traceback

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

# Module-level state
_application = None
_loop = None
_loop_thread = None
_init_error = None
_loop_error = None
_loop_started_at = 0
_loop_restarts = 0
_init_complete = threading.Event()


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
    """Keep the event loop busy so run_forever doesn't exit when idle."""
    while True:
        await asyncio.sleep(60)
        logging.debug("Loop keepalive heartbeat")


def _run_bg_thread():
    """The main background worker thread that manages the asyncio loop and application lifecycle."""
    global _application, _loop, _loop_error, _loop_started_at, _loop_restarts

    logging.info("Background worker thread started")

    while True:  # Restart loop if it dies
        try:
            _loop_started_at = time.time()
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            _loop = loop

            logging.info("Initializing bot resources inside thread...")
            botmod.load_store()
            try:
                botmod.start_monitor_scheduler()
            except Exception:
                logging.exception("Monitor scheduler failed to start")

            application = botmod.build_application(webhook=True)
            _application = application

            logging.info("Initializing Telegram application...")
            loop.run_until_complete(application.initialize())
            logging.info("Starting Telegram application...")
            loop.run_until_complete(application.start())

            # Start keepalive task
            loop.create_task(_keepalive())

            _init_complete.set()
            logging.info("Bot application initialization COMPLETE - Entering run_forever")

            loop.run_forever()
            logging.warning("Event loop run_forever returned unexpectedly")

        except BaseException as exc:
            _loop_error = exc
            logging.exception("CRITICAL: Background thread caught exception")
            traceback.print_exc()
        finally:
            _init_complete.clear()
            logging.info("Event loop cleanup starting...")
            if _loop:
                try:
                    _loop.stop()
                    # Give tasks a moment to finish
                    _loop.run_until_complete(asyncio.sleep(0.1))
                    _loop.close()
                except Exception:
                    pass
            _loop = None

        _loop_restarts += 1
        logging.warning("Restarting background loop in 5 seconds (restart count: %d)", _loop_restarts)
        time.sleep(5)


# Start the background thread immediately at module load
_loop_thread = threading.Thread(target=_run_bg_thread, daemon=True, name="tg-bot-worker")
_loop_thread.start()

# Start self-ping
start_ping_thread()


def ensure_application():
    """Get the application, waiting for initialization if it's currently restarting."""
    if not _init_complete.wait(timeout=30):
        if _loop_error:
            raise _loop_error
        raise RuntimeError("Timed out waiting for bot initialization")
    return _application, _loop


@app.route("/health", methods=["GET"])
def health():
    return jsonify({"ok": True, "service": "pcczy-reset-bot"})


@app.route("/ready", methods=["GET"])
def ready():
    return jsonify({
        "ok": _init_complete.is_set(),
        "initialized": _application is not None,
        "restarts": _loop_restarts
    })


@app.route("/debug", methods=["GET"])
def debug():
    return jsonify({
        "ok": True,
        "thread_alive": _loop_thread.is_alive(),
        "init_ready": _init_complete.is_set(),
        "restarts": _loop_restarts,
        "loop_uptime": time.time() - _loop_started_at if _loop_started_at else 0,
        "last_error": str(_loop_error) if _loop_error else None,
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
        # Schedule the update processing and wait for it
        future = asyncio.run_coroutine_threadsafe(
            application.process_update(update), loop
        )
        # Render has a 30-120s timeout, we wait up to 60s
        future.result(timeout=60)
        return "ok", 200
    except Exception as exc:
        logging.exception("Webhook processing failed: %s", type(exc).__name__)
        return "error", 500


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8080"))
    app.run(host="0.0.0.0", port=port)

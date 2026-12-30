import asyncio
import logging
import os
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
)
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)

app = Flask(__name__)

_application = None
_loop = None
_loop_thread = None
_init_error = None
_loop_alive = False
_loop_error = None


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
    """Synchronously initialize the Telegram application and start event loop."""
    global _application, _loop, _loop_thread, _init_error, _loop_alive, _loop_error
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

        # Create event loop in a dedicated thread
        loop = asyncio.new_event_loop()
        _loop = loop

        def run_loop():
            global _loop_alive, _loop_error
            asyncio.set_event_loop(loop)
            _loop_alive = True
            logging.info("Event loop run_forever STARTED")
            try:
                loop.run_forever()
            except Exception as exc:
                _loop_error = exc
                logging.exception("Event loop run_forever CRASHED")
            finally:
                _loop_alive = False
                logging.info("Event loop run_forever STOPPED")

        _loop_thread = threading.Thread(target=run_loop, daemon=True, name="tg-event-loop")
        _loop_thread.start()
        logging.info("Event loop thread STARTED")

        # Wait a moment for the loop to start
        time.sleep(0.5)

        # Initialize and start the application on the event loop
        future_init = asyncio.run_coroutine_threadsafe(application.initialize(), loop)
        future_init.result(timeout=30)
        logging.info("Telegram application initialized")

        future_start = asyncio.run_coroutine_threadsafe(application.start(), loop)
        future_start.result(timeout=30)
        logging.info("Telegram application started")

        _application = application
        logging.info("Telegram application initialization COMPLETE")
    except Exception as exc:
        _init_error = exc
        logging.exception("Telegram application initialization FAILED")
        raise


def ensure_application():
    """Get the initialized application."""
    global _application, _loop
    if _init_error:
        raise _init_error
    if _application is None:
        raise RuntimeError("Application not initialized (initialization may have failed silently)")
    return _application, _loop


# ============================================================
# MODULE-LEVEL INITIALIZATION - runs when gunicorn loads the app
# ============================================================
logging.info("=== Starting application initialization at module load ===")
_initialize_application()
logging.info("=== Application initialization complete ===")

_ping_started = False
_ping_lock = threading.Lock()
start_ping_thread()


@app.route("/health", methods=["GET"])
def health():
    return jsonify({"ok": True, "service": "pcczy-reset-bot"})


@app.route("/ready", methods=["GET"])
def ready():
    """Readiness probe - returns 200 only when Telegram app is fully initialized."""
    if _init_error:
        return jsonify({"ok": False, "error": str(_init_error)}), 503
    if _application is None:
        return jsonify({"ok": False, "initializing": True}), 503
    return jsonify({"ok": True, "initialized": True})


@app.route("/debug", methods=["GET"])
def debug():
    """Debug endpoint to check event loop thread status."""
    return jsonify({
        "ok": True,
        "application_initialized": _application is not None,
        "init_error": str(_init_error) if _init_error else None,
        "loop_thread_alive": _loop_thread.is_alive() if _loop_thread else False,
        "loop_alive": _loop_alive,
        "loop_thread_name": _loop_thread.name if _loop_thread else None,
        "loop_error": str(_loop_error) if _loop_error else None,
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
        logging.info("Webhook received update_id=%s", data.get("update_id"))
        update = Update.de_json(data, application.bot)
        future = asyncio.run_coroutine_threadsafe(
            application.process_update(update), loop
        )
        logging.info("Webhook waiting for process_update future...")
        future.result(timeout=120)
        logging.info("Webhook process_update completed")
        return "ok", 200
    except Exception as exc:
        logging.exception("webhook processing failed: %s", type(exc).__name__)
        return "error", 500


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8080"))
    app.run(host="0.0.0.0", port=port)

import os
import threading

from flask import Flask, abort, g, jsonify, request, send_from_directory
from flask_cors import CORS

from config import CORS_ORIGINS, LCL_MAX_UPLOAD_MB, MAX_UPLOAD_MB, STATIC_DIR
from db import migrate

_migrate_lock = threading.Lock()
_migrated = False


def ensure_migrated():
    global _migrated
    if _migrated:
        return
    with _migrate_lock:
        if not _migrated:
            migrate()
            _migrated = True


def create_app():
    app = Flask(__name__, static_folder=None)
    upload_cap_mb = max(MAX_UPLOAD_MB, LCL_MAX_UPLOAD_MB)
    app.config["MAX_CONTENT_LENGTH"] = upload_cap_mb * 1024 * 1024
    app.config["MAX_FORM_MEMORY_SIZE"] = upload_cap_mb * 1024 * 1024
    app.config["MAX_FORM_PARTS"] = 10000
    if CORS_ORIGINS:
        CORS(app, resources={r"/api/*": {"origins": CORS_ORIGINS}})

    from blueprints.ask import bp as ask_bp
    from blueprints.cases import bp as cases_bp
    from blueprints.dashboard import bp as dashboard_bp
    from blueprints.files import bp as files_bp
    from blueprints.gca import bp as gca_bp
    from blueprints.health import bp as health_bp
    from blueprints.icb import bp as icb_bp
    from blueprints.unloco import bp as unloco_bp
    from blueprints.delcl import bp as delcl_bp
    from blueprints.debosch import bp as debosch_bp
    from blueprints.leave import bp as leave_bp
    from blueprints.lcl import bp as lcl_bp
    from blueprints.logs import bp as logs_bp
    from blueprints.remarks import bp as remarks_bp
    from blueprints.tw_prefill import bp as tw_prefill_bp
    from blueprints.sops import bp as sops_bp
    from logging_util import APP_LOGGER, assign_request_id, audit

    app.register_blueprint(health_bp)
    app.register_blueprint(logs_bp)
    app.register_blueprint(files_bp)
    app.register_blueprint(sops_bp)
    app.register_blueprint(cases_bp)
    app.register_blueprint(ask_bp)
    app.register_blueprint(leave_bp)
    app.register_blueprint(lcl_bp)
    app.register_blueprint(dashboard_bp)
    app.register_blueprint(icb_bp)
    app.register_blueprint(unloco_bp)
    app.register_blueprint(delcl_bp)
    app.register_blueprint(debosch_bp)
    app.register_blueprint(gca_bp)
    app.register_blueprint(remarks_bp)
    app.register_blueprint(tw_prefill_bp)

    @app.before_request
    def bind_request_id():
        assign_request_id()
        from access_gate import COOKIE_NAME, enforce_gate, gate_enabled

        if gate_enabled() and request.cookies.get(COOKIE_NAME):
            try:
                ensure_migrated()
            except Exception:
                pass
        blocked = enforce_gate()
        if blocked is not None:
            return blocked
        if request.path != "/api/health":
            try:
                ensure_migrated()
            except Exception:
                if request.path.startswith("/api/"):
                    return jsonify({
                        "success": False,
                        "message": "The server could not open its database.",
                    }), 503
                # A signed-out page request still has to render.

    @app.get("/api/unlock")
    def unlock_status():
        from access_gate import unlock_status as read_unlock_status

        return read_unlock_status()

    @app.post("/api/unlock")
    def unlock():
        from access_gate import unlock_response

        return unlock_response()

    @app.after_request
    def echo_request_id(response):
        request_id = getattr(g, "request_id", "")
        if request_id:
            response.headers["X-Request-ID"] = request_id
        return response

    @app.errorhandler(413)
    def too_large(_):
        return jsonify({
            "success": False,
            "message": f"Upload exceeds the {max(MAX_UPLOAD_MB, LCL_MAX_UPLOAD_MB)} MB limit.",
        }), 413

    @app.errorhandler(Exception)
    def unhandled_error(error):
        from flask import request
        from werkzeug.exceptions import HTTPException

        if isinstance(error, HTTPException):
            return error
        if request.path.startswith("/api/"):
            APP_LOGGER.exception("unhandled api exception")
            audit(
                "server.exception",
                outcome="exception",
                summary=f"{type(error).__name__}: {error}",
                extra={"path": request.path, "method": request.method},
                exc_info=True,
            )
            return jsonify({
                "success": False,
                "message": "The server could not complete this request.",
            }), 500
        APP_LOGGER.exception("unhandled page exception")
        try:
            audit(
                "server.exception",
                outcome="exception",
                summary=f"{type(error).__name__}: {error}",
                extra={"path": request.path, "method": request.method},
                exc_info=True,
            )
        except Exception:
            pass
        try:
            from access_gate import gate_enabled, password_page, request_unlocked

            if gate_enabled() and not request_unlocked():
                return password_page()
        except Exception:
            try:
                from access_gate import gate_enabled, password_page

                if gate_enabled():
                    return password_page()
            except Exception:
                pass
        return jsonify({
            "success": False,
            "message": "The server could not complete this request.",
        }), 500

    @app.get("/")
    def index():
        if not (STATIC_DIR / "index.html").is_file():
            return jsonify({
                "success": True,
                "message": "MALSTAR_Toolkit API is running. Frontend build not found.",
            })
        return send_from_directory(STATIC_DIR, "index.html")

    def send_lcl_page():
        if (STATIC_DIR / "lcl.html").is_file():
            return send_from_directory(STATIC_DIR, "lcl.html")
        abort(404)

    @app.get("/lcl")
    @app.get("/lcl/")
    @app.get("/lcl.html")
    def lcl_page():
        return send_lcl_page()

    @app.get("/<path:asset_path>")
    def spa_or_static(asset_path):
        if asset_path.startswith("api/"):
            abort(404)
        target = STATIC_DIR / asset_path
        if target.is_file():
            return send_from_directory(STATIC_DIR, asset_path)
        if (STATIC_DIR / "index.html").is_file():
            return send_from_directory(STATIC_DIR, "index.html")
        abort(404)

    return app


app = create_app()


def _warm_lcl_cache():
    try:
        from services.lcl import build_dashboard
        build_dashboard({})
    except Exception:
        pass


def _warm_unloco():
    try:
        ensure_migrated()
        from services.unloco import ensure_unloco_loaded
        ensure_unloco_loaded()
    except Exception:
        pass


def _warm_delcl():
    try:
        ensure_migrated()
        from services.delcl import ensure_delcl_loaded
        ensure_delcl_loaded()
    except Exception:
        pass


def _warm_debosch():
    try:
        ensure_migrated()
        from services.debosch import ensure_debosch_loaded
        ensure_debosch_loaded()
    except Exception:
        pass


def run():
    threading.Thread(target=_warm_lcl_cache, daemon=True).start()
    threading.Thread(target=_warm_unloco, daemon=True).start()
    threading.Thread(target=_warm_delcl, daemon=True).start()
    threading.Thread(target=_warm_debosch, daemon=True).start()
    host = os.environ.get("FLASK_HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", os.environ.get("FLASK_PORT", "5000")))
    debug = os.environ.get("FLASK_DEBUG", "false").lower() in ("1", "true", "yes")
    if debug:
        app.run(host=host, port=port, debug=True)
    else:
        from waitress import serve

        print(f"MALSTAR_Toolkit on http://{host}:{port} (waitress, 1 process, 8 threads)")
        serve(app, host=host, port=port, threads=8, channel_timeout=900)


if __name__ == "__main__":
    run()

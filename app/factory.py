from flask import Flask

from app.db import DB_PATH


def create_app(db_path: str = DB_PATH):
    app = Flask(__name__)
    app.config["DB_PATH"] = db_path

    from app.routes import bp
    app.register_blueprint(bp)

    # App-level handlers -- these catch failures that happen BEFORE routing
    # even reaches a blueprint view (bad URL, wrong method), which
    # blueprint-scoped @bp.errorhandler(...) cannot intercept. Registered
    # here so every error path -- including ones the blueprint never sees --
    # returns JSON consistent with the rest of this API.
    import sqlite3

    @app.errorhandler(404)
    def app_not_found(e):
        return {"error": "not found"}, 404

    @app.errorhandler(405)
    def app_method_not_allowed(e):
        return {"error": "method not allowed"}, 405

    @app.errorhandler(sqlite3.OperationalError)
    def app_db_busy(e):
        # Reached only if BEGIN IMMEDIATE (or another statement) couldn't
        # acquire the lock even after busy_timeout expired -- i.e. the
        # single SQLite writer was contended long enough to time out.
        # This is a real, expected-under-load failure mode given the
        # single-writer design (see docs/concurrency-model.md) -- surfaced
        # as a clean, retryable 503 rather than a raw 500 crash.
        return {"error": "database is busy, please retry"}, 503

    @app.errorhandler(500)
    def app_internal_error(e):
        return {"error": "internal server error"}, 500

    return app

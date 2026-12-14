import secrets

from flask import Flask, render_template, session

from config import Config
from database import close_db, init_db


def create_app(config=None):
    app = Flask(__name__, template_folder="../templates", static_folder="../static")
    app.config.from_object(Config)
    if config:
        app.config.update(config)
    if not app.config.get("SECRET_KEY"):
        app.config["SECRET_KEY"] = secrets.token_hex(32)
    app.teardown_appcontext(close_db)
    with app.app_context():
        init_db()
    from .routes import bp

    app.register_blueprint(bp)

    @app.context_processor
    def csrf_context():
        if "csrf" not in session:
            session["csrf"] = secrets.token_urlsafe(24)
        return {"csrf_token": session["csrf"]}

    @app.errorhandler(400)
    def bad_request(error):
        return render_template(
            "error.html", message=getattr(error, "description", "Invalid request")
        ), 400

    @app.errorhandler(403)
    def forbidden(error):
        return render_template(
            "error.html",
            message=getattr(error, "description", "You do not have access to this page."),
        ), 403

    @app.errorhandler(404)
    def not_found(error):
        return render_template(
            "error.html",
            message=getattr(error, "description", "The requested resource was not found."),
        ), 404

    @app.errorhandler(410)
    def gone(error):
        return render_template(
            "error.html",
            message=getattr(error, "description", "This feature is no longer available."),
        ), 410

    return app

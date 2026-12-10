import os
from datetime import timedelta
from dotenv import load_dotenv
load_dotenv()

from flask import Flask, session, url_for, redirect
from app.config import Config
from app.extensions import db, migrate
from app.utils.zero_strip import register_zero_strip
from app.models.email_change import EmailChangeRequest

def _should_start_announcement_scheduler(app) -> bool:
    """Decide whether this process should run the Announcement background
    scheduler (see app/services/announcement_service.py).

    - Never in tests (TESTING=True): tests exercise publish_due_
      announcements() directly, or via the route-level fallback, so they
      don't need a real background thread ticking during the run.
    - Under Flask's debug reloader, the reloader's parent "watcher"
      process re-imports and runs this whole module too, but only the
      actual serving child process has WERKZEUG_RUN_MAIN=true — starting
      the scheduler in both would be a second, conflicting instance.
    """

    if os.environ.get("DISABLE_SCHEDULERS") == "true":
        return False
    if app.config.get("TESTING"):
        return False
    if app.debug and os.environ.get("WERKZEUG_RUN_MAIN") != "true":
        return False
    return True


def create_app():
    app = Flask(__name__)
    app.config.from_object(Config)

    db.init_app(app)
    migrate.init_app(app, db)

    from app.utils.timezone import format_ph_input, format_ph_time
    app.jinja_env.filters["ph_time"] = format_ph_time
    app.jinja_env.filters["ph_input"] = format_ph_input

    # Drops leading zeros from displayed dates and times on every HTML page.
    register_zero_strip(app)

    from app import models

    from app.blueprints.auth import auth_bp
    from app.blueprints.dashboard import dashboard_bp
    from app.blueprints.manifests import manifests_bp
    from app.blueprints.passenger import passenger_bp
    from app.blueprints.monitoring import monitoring_bp
    from app.blueprints.settings import settings_bp
    from app.blueprints.announcements import announcements_bp
    app.register_blueprint(monitoring_bp)
    app.register_blueprint(auth_bp)
    app.register_blueprint(dashboard_bp)
    app.register_blueprint(manifests_bp)
    app.register_blueprint(passenger_bp)
    app.register_blueprint(settings_bp)
    app.register_blueprint(announcements_bp)

    from app.blueprints.analytics.routes import analytics_bp
    app.register_blueprint(analytics_bp)

    from app.models.user import User
    from app.models.boat import Boat
    from app.models.trip import Trip
    from app.models.manifest_entry import ManifestEntry
    from app.models.pending_registration import PendingRegistration
    from app.models.environmental_reading import EnvironmentalReading
    from app.models.system_setting import SystemSetting
    from app.models.activity_log import ActivityLog

    from app.utils.cli import register_cli
    register_cli(app)

    @app.before_request
    def _apply_session_timeout():
        # Session Settings (Admin Settings > Security & Activity): the
        # configured timeout controls how long a logged-in session stays
        # valid, reusing Flask's existing session/cookie mechanism rather
        # than introducing a second auth system.
        if "user_id" in session:
            from app.services import settings_service

            try:
                timeout_minutes = settings_service.get_session_timeout_minutes()
            except Exception:
                timeout_minutes = 30
            session.permanent = True
            app.permanent_session_lifetime = timedelta(minutes=timeout_minutes)

    @app.context_processor
    def _inject_header_profile_picture():
        # Makes `profile_picture_version` available to every template (top header
        # in base.html, Settings > My Profile). None = no custom picture.
        user_id = session.get("user_id")
        if not user_id:
            return {}
        try:
            from app.services import profile_picture_service

            return {
                "profile_picture_version":
                    profile_picture_service.get_picture_version(user_id)
            }
        except Exception:
            # e.g. the user_profile_pictures table hasn't been migrated yet:
            # never let the header break a page, but do log why the picture
            # could not be loaded instead of failing silently.
            app.logger.exception("Could not load the profile picture")
            db.session.rollback()
            return {}

    @app.route("/")
    def index():
        return redirect(url_for("passenger.home"))

    # Configure all model relationships now, in the main thread, so the
    # background threads below don't race the first web request to do it.
    from sqlalchemy.orm import configure_mappers
    configure_mappers()

       # Announcement Management: automatically publish Scheduled
    # announcements whose time has arrived, without requiring anyone to
    # open or refresh a page (see app/services/announcement_service.py).
    if _should_start_announcement_scheduler(app):
        from app.services import announcement_service

        announcement_service.start_background_scheduler(app)

        # Weather history: fetch Open-Meteo on a timer so per-station
        # records accumulate even when nobody opens a page
        # (see app/services/weather_collector.py).
        if app.config.get("WEATHER_COLLECTOR_ENABLED", True):
            from app.services import weather_collector

            weather_collector.start_weather_collector(app)

    @app.route("/healthz")
    def healthz():
        # Lightweight URL for uptime pingers. Touches no database.
        return "ok", 200

    return app
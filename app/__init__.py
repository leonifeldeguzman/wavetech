import os
from datetime import timedelta
from dotenv import load_dotenv
load_dotenv()

from flask import Flask, session, url_for, redirect, request, abort
from werkzeug.routing import RequestRedirect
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

    from app.blueprints.coast_guard import coast_guard_bp
    app.register_blueprint(coast_guard_bp)

    from app.services import audit_service
    app.jinja_env.globals["dss_recommendation"] = audit_service.recommendation

    from app.utils.cli import register_cli
    register_cli(app)
    from app.utils.cli import register_create_admin
    register_create_admin(app)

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

    @app.before_request
    def _sync_account_state():
        # Deactivation and role changes take effect on the next request.
        if "user_id" in session and request.endpoint != "static":
            user = audit_service.current_user()
            if user and not user.is_active:
                session.clear()
                return redirect(url_for("auth.login"))
            if user:
                session["role"] = user.role

    from app.services import permission_service
    app.jinja_env.globals["can"] = permission_service.can

    from app.blueprints.contracts import contracts_bp, csrf_token
    from app.services import contract_service
    app.register_blueprint(contracts_bp)
    app.jinja_env.globals.update(
        contract_status=contract_service.status, contract_csrf=csrf_token,
        contract_terms=contract_service.TERMS,
        contract_version=contract_service.VERSION,
        current_signer_role=lambda: getattr(audit_service.current_user(), "role", None)
        if session.get("role") in ("Operator", "CoastGuard") else None)

    from app.blueprints.admin import admin_bp
    app.register_blueprint(admin_bp)

    @app.before_request
    def _coast_guard_read_only():
        # Allowlist: any route added later is blocked for Coast Guard by default.
        if "user_id" not in session:
            return None
        user = audit_service.current_user()
        role = user.role if user else session.get("role")
        if role != audit_service.COAST_GUARD:
            return None
        endpoint = request.endpoint or ""
        if endpoint in ("static", "healthz", "auth.login", "auth.logout"):
            return None
        # Anything an Admin has granted this account is allowed through.
        from app.blueprints.admin.policy import SETTINGS_KEYS, WRITE_PREFIXES
        key = SETTINGS_KEYS.get(endpoint) or next(
            (k for p, k in WRITE_PREFIXES.items() if endpoint.startswith(p)), None)
        if key and permission_service.can(key):
            return None
        # Coast Guard's contract signature and own saved signature.
        if endpoint in ("contracts.sign", "contracts.saved_signature"):
            return None
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            # The only writes allowed: the officer's own profile.
            if endpoint in {"settings." + name for name in (
                    "change_password", "update_display_name",
                    "upload_profile_picture", "remove_profile_picture",
                    "update_personal_info", "email_change_request",
                    "email_change_confirm", "email_change_cancel")}:
                return None
            abort(403)
        # Let Flask add a missing slash (/passenger -> /passenger/). The
        # new URL is checked by this function again.
        if isinstance(request.routing_exception, RequestRedirect):
            return None
        # Passenger pages are public, so a signed-in Coast Guard can view them
        # too. Writes are still refused by the method check above.
        if endpoint.startswith("passenger."):
            return None
        if endpoint in ("monitoring.index", "announcements.index",
                        "analytics.index", "analytics.export_manifest",
                        "settings.index",
                        "settings.profile_picture"):
            return None
        # Read-only record pages; each one checks the account's access.
        if endpoint.startswith("admin.") and endpoint != "admin.users":
            return None
        if endpoint.startswith("coast_guard."):
            return None
        if request.is_json or "/api/" in request.path:
            abort(403)
        return redirect(url_for("coast_guard.dashboard"))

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
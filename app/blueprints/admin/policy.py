"""Who may change what, and logging for changes that had no log entry."""
from flask import flash, g, has_request_context, redirect, request, session, url_for
from sqlalchemy import event

from app.extensions import db
from app.models.activity_log import ActivityLog
from app.services import activity_log_service, permission_service

from . import admin_bp

SETTINGS_KEYS = {
    "settings.update_safety_thresholds": "thresholds",
    "settings.update_observation_rules": "thresholds",
    "settings.update_refresh_interval": "system_settings",
    "settings.update_session_timeout": "system_settings",
}
WRITE_PREFIXES = {"manifests.": "manifests", "monitoring.": "readings",
                  "announcements.": "announcements"}
LABELS = {
    "manifests.assign_boat": "Trip boat assigned",
    "manifests.clear_trip_info": "Trip information cleared",
    "monitoring.add_reading": "Lake reading added",
    "monitoring.add_weather_reading": "Weather reading added",
    "announcements.create": "Announcement created",
    "announcements.edit": "Announcement edited",
    "announcements.delete": "Announcement deleted",
    "announcements.activate": "Announcement activated",
    "announcements.deactivate": "Announcement deactivated",
    "settings.update_personal_info": "Personal information updated",
}


@admin_bp.before_app_request
def enforce_permissions():
    # Coast Guard writes are refused by its own read-only guard.
    if (request.method != "POST" or "user_id" not in session
            or session.get("role") == "CoastGuard"):
        return None
    endpoint = request.endpoint or ""
    key = SETTINGS_KEYS.get(endpoint) or next(
        (k for p, k in WRITE_PREFIXES.items() if endpoint.startswith(p)), None)
    if key and not permission_service.can(key):
        flash("Your account does not have access to make this change.")
        return redirect(url_for("dashboard.index"))
    return None


@event.listens_for(db.session, "after_flush")
def _mark_change(db_session, _context):
    changed = [*db_session.new, *db_session.dirty, *db_session.deleted]
    if has_request_context() and any(not isinstance(o, ActivityLog) for o in changed):
        g.data_changed = True


@admin_bp.after_app_request
def log_unlogged_changes(response):
    label = LABELS.get(request.endpoint)
    if label and g.get("data_changed") and response.status_code < 400:
        activity_log_service.log_action(
            user_id=session.get("user_id"), admin_name=session.get("full_name"),
            action=label, details=f"Request: {request.path}")
    return response

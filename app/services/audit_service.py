from flask import current_app, session

from app.extensions import db
from app.models.audit import OverrideLog
from app.models.environmental_reading import EnvironmentalReading
from app.models.user import User
from app.services import scheduling_service

COAST_GUARD = "CoastGuard"


def current_user():
    return db.session.get(User, session.get("user_id") or 0)


def is_admin(user):
    return bool(user) and (user.role or "").lower() == "admin"


def recommendation():
    try:
        value = scheduling_service.get_assessment().recommendation
    except Exception:
        current_app.logger.exception("Recommendation unavailable")
        value = "UNAVAILABLE"
    return str(value).title()  # Proceed / Delay / Suspend / Unavailable


def stage_override(trip, rec, reason, conditions):
    """Add to the caller's transaction, so departure and log save together."""
    user = current_user()
    reading = EnvironmentalReading.query.order_by(
        EnvironmentalReading.retrieved_at.desc()
    ).first()
    data = {"advisory": conditions}
    for key in ("water_level_m", "wind_speed_kmh", "wind_direction",
                "weather_condition", "observed_condition", "location_label",
                "source", "retrieved_at"):
        value = getattr(reading, key, None)
        data[key] = None if value is None else str(value)
    db.session.add(OverrideLog(
        trip_id=trip.id,
        user_id=session["user_id"],
        user_name=session.get("full_name") or "Unknown",
        user_account=user.admin_id if user else "unknown",
        user_role=user.role if user else session.get("role", "unknown"),
        recommendation=rec,
        decision="Proceed (departed)",
        reason=reason,
        conditions=data,
    ))
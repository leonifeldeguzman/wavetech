from flask import Blueprint

coast_guard_bp = Blueprint("coast_guard", __name__)

from app.blueprints.coast_guard import routes  # noqa: E402,F401

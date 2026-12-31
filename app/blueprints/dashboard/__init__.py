from flask import Blueprint

dashboard_bp = Blueprint("dashboard", __name__, template_folder="../../templates/dashboard")

from app.blueprints.dashboard import routes, overview  # noqa: E402, F401
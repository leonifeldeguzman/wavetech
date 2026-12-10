"""One-off weather fetch, run by GitHub Actions."""
import os
import sys
from app.services import settings_service

# Must be set before the app is created.
os.environ["DISABLE_SCHEDULERS"] = "true"

from app import create_app
from app.services import monitoring_service

app = create_app()

# Always fetch in this job, even if the saved data still counts as fresh.
settings_service.get_data_cache_ttl_seconds = lambda: 0

with app.app_context():
    result = monitoring_service.get_station_weather()
    print(result["status"], result["message"])

# A non-zero exit makes the GitHub run show red when the fetch fails.
sys.exit(0 if result["status"] == "live" else 1)
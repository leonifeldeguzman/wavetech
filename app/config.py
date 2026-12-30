import os
from dotenv import load_dotenv

load_dotenv()

class Config:
    SECRET_KEY = os.environ.get("SECRET_KEY", "dev-secret-key-change-later")
    SQLALCHEMY_DATABASE_URI = os.environ.get("DATABASE_URL")
    SQLALCHEMY_TRACK_MODIFICATIONS = False

    # Read from the environment (rather than only via Flask's normal
    # app.config.update(TESTING=True) in conftest.py) so create_app() can
    # decide whether to start the Announcement background scheduler (see
    # below) at app-creation time, before any fixture gets a chance to
    # flip the flag afterwards.
    TESTING = os.environ.get("TESTING", "false").lower() == "true"

    # --- LLDA environmental data integration ---
    # As of this writing, LLDA has NOT published an official machine-readable
    # (API/JSON/XML/CSV) endpoint for Laguna de Bay water-level data — see
    # docs/llda_integration.md for the research behind this. LLDA_API_URL is
    # therefore expected to be BLANK in every environment until WaveTech is
    # given a real, documented endpoint (e.g. through a data-sharing
    # agreement or a future LLDA open-data release). Leaving it blank is not
    # a bug: the service is designed to fail safely into "no live source
    # configured" and fall back to cached/manual data, per the SRS.
    LLDA_API_URL = os.environ.get("LLDA_API_URL", "")
    LLDA_API_KEY = os.environ.get("LLDA_API_KEY", "")
    LLDA_API_TIMEOUT_SECONDS = float(os.environ.get("LLDA_API_TIMEOUT_SECONDS", "10"))

    # --- Windy Point Forecast integration (wind/weather/temperature) ---
    # Point Forecast API: https://api.windy.com/point-forecast/v2
    WINDY_API_URL = os.environ.get("WINDY_API_URL", "https://api.windy.com/api/point-forecast/v2")
    WINDY_API_KEY = os.environ.get("WINDY_API_KEY", "")
    # Default point is Central Bay (Cardona, Rizal) — the same reference
    # station used as the default location_label on EnvironmentalReading.
    WINDY_LAT = float(os.environ.get("WINDY_LAT", "14.387"))
    WINDY_LON = float(os.environ.get("WINDY_LON", "121.243"))
    WINDY_API_TIMEOUT_SECONDS = float(os.environ.get("WINDY_API_TIMEOUT_SECONDS", "10"))

    # --- Lake Monitoring dashboard auto-refresh ---
    # How often the monitoring dashboard re-checks LLDA/Windy for new data.
    # Unit: SECONDS (the template converts to milliseconds for
    # setInterval()). Kept well above typical API rate limits — do not set
    # this below ~30s without checking Windy's plan rate limits.
    REFRESH_INTERVAL_SECONDS = int(os.environ.get("REFRESH_INTERVAL_SECONDS", "600"))

    # --- Scheduling Decision-Support (temporary/system-defined thresholds) ---
    # These values are NOT Coast Guard/LLDA/PAGASA-approved limits. They are
    # centralized development thresholds and must be validated before any
    # production safety decision is made.
    SCHEDULING_WIND_SAFE_MAX_KMH = float(os.environ.get("SCHEDULING_WIND_SAFE_MAX_KMH", "20"))
    SCHEDULING_WIND_CAUTION_MAX_KMH = float(os.environ.get("SCHEDULING_WIND_CAUTION_MAX_KMH", "30"))
    SCHEDULING_WATER_SAFE_MIN_M = float(os.environ.get("SCHEDULING_WATER_SAFE_MIN_M", "10.50"))
    SCHEDULING_WATER_SAFE_MAX_M = float(os.environ.get("SCHEDULING_WATER_SAFE_MAX_M", "12.50"))
    SCHEDULING_WATER_CAUTION_MIN_M = float(os.environ.get("SCHEDULING_WATER_CAUTION_MIN_M", "10.00"))
    SCHEDULING_WATER_CAUTION_MAX_M = float(os.environ.get("SCHEDULING_WATER_CAUTION_MAX_M", "13.00"))
    SCHEDULING_WEATHER_SAFE = os.environ.get("SCHEDULING_WEATHER_SAFE", "Sunny")
    SCHEDULING_WEATHER_CAUTION = os.environ.get("SCHEDULING_WEATHER_CAUTION", "Cloudy")
    SCHEDULING_WEATHER_UNSAFE = os.environ.get("SCHEDULING_WEATHER_UNSAFE", "Rainy")

    # --- Temporary LLDA mock provider for Scheduling Decision-Support ---
    LLDA_MOCK_WATER_LEVEL_M = float(os.environ.get("LLDA_MOCK_WATER_LEVEL_M", "12.10"))
    LLDA_MOCK_STATION = os.environ.get("LLDA_MOCK_STATION", "Central Bay, Cardona, Rizal")

    # --- WaveTech Monitoring Map ---
    # Default monitoring location: Talim Island, Laguna de Bay
    # --- WaveTech Monitoring Map ---
    MONITORING_LAT = float(os.environ.get("MONITORING_LAT", "14.317527"))
    MONITORING_LON = float(os.environ.get("MONITORING_LON", "121.184594"))
    MONITORING_LOCATION_LABEL = os.environ.get(
        "MONITORING_LOCATION_LABEL",
        "Talim Island, Laguna de Bay"
    )

    # --- Announcement Management: automatic scheduled publishing ---
    # How often the background scheduler (app/services/announcement_service.py
    # start_background_scheduler) checks for Scheduled announcements whose
    # scheduled_at has passed. Keep this reasonably short (seconds, not
    # minutes) so a Scheduled announcement goes live close to its scheduled
    # time even if nobody has any WaveTech page open.
    ANNOUNCEMENT_SCHEDULER_INTERVAL_SECONDS = int(
        os.environ.get("ANNOUNCEMENT_SCHEDULER_INTERVAL_SECONDS", "30")
    )

    # --- Privacy Notice (RA 10173) ---
    # Bump PRIVACY_NOTICE_VERSION whenever the wording of
    # templates/passenger/_privacy_notice.html changes materially.
    # The contact and retention values are DRAFTS: confirm them with the
    # project owner before production use.
    PRIVACY_NOTICE_VERSION = "1.0"
    PRIVACY_CONTACT_EMAIL = os.environ.get("PRIVACY_CONTACT_EMAIL", "")
    PRIVACY_RETENTION_PERIOD = os.environ.get("PRIVACY_RETENTION_PERIOD", "one year after the trip date")

    SEMAPHORE_API_URL = "https://api.semaphore.co/api/v4/messages"
    SEMAPHORE_API_KEY = os.environ.get("SEMAPHORE_API_KEY", "")
    SEMAPHORE_SENDER_NAME = os.environ.get("SEMAPHORE_SENDER_NAME", "")
    SEMAPHORE_API_TIMEOUT_SECONDS = 10

    SMS_ENABLED = os.environ.get("SMS_ENABLED", "false").strip().lower() in ("1", "true", "yes", "on")
    UNISMS_API_URL = "https://unismsapi.com/api/sms"
    UNISMS_API_KEY = os.environ.get("UNISMS_API_KEY", "")
    UNISMS_API_TIMEOUT_SECONDS = 10
    UNISMS_SENDER_ID = os.environ.get("UNISMS_SENDER_ID", "Unisoft")

    SMS_DISPATCH_ASYNC = False

        # --- Open-Meteo weather proxy (per-station weather) ---
    # Weather-MODEL values for a ~15 km grid cell. NOT a lake measurement.
    # Free, keyless, non-commercial use; the credit link
    # "Weather data by Open-Meteo.com" must be shown wherever it is displayed.
    OPEN_METEO_API_URL = os.environ.get("OPEN_METEO_API_URL", "https://api.open-meteo.com/v1/forecast")
    OPEN_METEO_TIMEOUT_SECONDS = float(os.environ.get("OPEN_METEO_TIMEOUT_SECONDS", "20"))
    OPEN_METEO_MAX_ATTEMPTS = int(os.environ.get("OPEN_METEO_MAX_ATTEMPTS", "2"))

        # How often the background weather collector fetches Open-Meteo.
    WEATHER_COLLECTOR_INTERVAL_SECONDS = int(
        os.environ.get("WEATHER_COLLECTOR_INTERVAL_SECONDS", "3600")
    )

    # Set WEATHER_COLLECTOR_ENABLED=false in .env to turn the collector off
    # (for example while running flask db upgrade or flask shell).
    WEATHER_COLLECTOR_ENABLED = (
        os.environ.get("WEATHER_COLLECTOR_ENABLED", "true").lower() != "false"
    )

    # Neon closes idle connections; test each one before use.
    SQLALCHEMY_ENGINE_OPTIONS = {"pool_pre_ping": True, "pool_recycle": 300}
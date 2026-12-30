"""Privacy consent records and the passenger Lake Condition section."""
from app.extensions import db
from app.models.environmental_reading import EnvironmentalReading
from app.models.registration import Registration

PERSON = {"full_name": "Maria Santos", "age": 30, "address": "Cardona, Rizal",
          "contact_number": "09123456789", "emergency_contact_name": "Jose Santos",
          "emergency_contact_number": "09987654321", "passenger_type": "Regular"}


def test_every_route_rejects_missing_consent(app, client, make_open_trip):
    trip_id = make_open_trip()
    flat = dict(PERSON, trip_id=trip_id)
    for bad in ({}, {"consent_privacy": False}, {"consent_privacy": "true"}):
        assert client.post("/api/passenger/registrations", json=dict(flat, **bad)).status_code == 400
    assert client.post("/passenger/register/submit-inline", data=flat).status_code == 400
    assert client.post("/passenger/register/submit-party", json={
        "trip_id": trip_id, "mode": "solo", "people": [PERSON],
        "consent_truth": True}).status_code == 400
    assert client.post("/api/passenger/registrations", json=dict(
        flat, consent_privacy=True, privacy_notice_version="0.9")).status_code == 400
    with app.app_context():
        assert Registration.query.count() == 0


def test_consent_is_saved_on_the_registration(app, client, make_open_trip):
    response = client.post("/passenger/register/submit-party", json={
        "trip_id": make_open_trip(), "mode": "solo", "people": [PERSON],
        "consent_privacy": True, "consent_truth": True})
    assert response.status_code == 201
    with app.app_context():
        row = Registration.query.one()
        assert row.privacy_consent is True and row.privacy_consent_at is not None
        assert row.privacy_notice_version == "1.0"
        assert row.passengers[0].full_name == "Maria Santos"


def test_checkbox_is_unchecked_and_notice_is_on_the_page(client, make_open_trip):
    make_open_trip()
    html = client.get("/passenger/register").get_data(as_text=True)
    tag = html[html.index('id="consentPrivacy"') - 40:].split(">")[0]
    assert "checked" not in tag
    assert 'id="privacyDialog"' in html and "Republic Act No. 10173" in html


def test_lake_condition_without_data_is_unavailable_not_zero(client):
    html = client.get("/passenger/").get_data(as_text=True)
    section = html[html.index('id="lake-condition"'):].split("</section>")[0]
    assert "Operational recommendation: </span>Unavailable" in section
    assert "0 m" not in section and "0 km/h" not in section


def test_lake_condition_marks_old_water_level_outdated(app, client):
    from datetime import datetime, timedelta
    with app.app_context():
        db.session.add(EnvironmentalReading(
            source="manual", water_level_m=11.2,
            retrieved_at=datetime.utcnow() - timedelta(days=3)))
        db.session.commit()
    html = client.get("/passenger/").get_data(as_text=True)
    section = html[html.index('id="lake-condition"'):].split("</section>")[0]
    assert "11.2 m" in section and "Outdated" in section
    assert "Operational recommendation: </span>Unavailable" in section


def test_weather_source_badge(client, monkeypatch):
    from types import SimpleNamespace
    from datetime import datetime
    reading = SimpleNamespace(wind_speed_kmh=8.0, wind_direction="NE", temperature_c=28.0,
                              weather_condition="Sunny", retrieved_at=datetime.utcnow())
    for status, label in (("live", "Live"), ("cached", "Cached"), ("manual", "Manual")):
        monkeypatch.setattr(
            "app.services.monitoring_service.get_dss_weather_conditions",
            lambda *a, **k: {"status": status, "reading": reading, "message": None})
        html = client.get("/passenger/").get_data(as_text=True)
        assert f'source-badge {status}">{label}<' in html


def test_register_page_warns_only_for_caution_or_unsafe(client, monkeypatch):
    from types import SimpleNamespace
    for status, shown in (("Safe", False), ("Caution", True), ("Unsafe", True), ("Unavailable", False)):
        monkeypatch.setattr(
            "app.services.scheduling_service.get_assessment",
            lambda: SimpleNamespace(overall_status=status))
        html = client.get("/passenger/register").get_data(as_text=True)
        assert ('id="advisoryDialog"' in html) is shown
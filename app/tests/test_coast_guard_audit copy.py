import base64
import io

import pytest
from PIL import Image

from app.extensions import db
from app.models.audit import DepartureSignature, OverrideLog
from app.models.trip import Trip
from app.services import contract_service
from app.models.user import User

PNG = "data:image/png;base64,iVBORw0KGgo="


def login(app, role):
    with app.app_context():
        u = User.query.filter_by(admin_id=role + "1").first() or User(
            admin_id=role + "1", full_name=role, role=role, password_hash="x")
        db.session.add(u)
        db.session.commit()
        uid = u.id
    c = app.test_client()
    with c.session_transaction() as s:
        s.update(user_id=uid, full_name=role, role=role)
    return c


def drawn_png():
    buf = io.BytesIO()
    Image.new("RGBA", (90, 30), (0, 0, 0, 255)).save(buf, "PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


def sign(app, client, trip_id, agreed=True):
    with client.session_transaction() as s:
        s["contract_csrf"] = "t"
    with app.app_context():
        cid = contract_service.contract_id(db.session.get(Trip, trip_id))
    return client.post(f"/contracts/{trip_id}/sign", headers={"X-CSRF": "t"},
                       json={"contract_id": cid, "agreed": agreed,
                             "signature": drawn_png()})


def sign_both(app, operator, trip_id):
    assert sign(app, operator, trip_id).status_code == 200
    assert sign(app, login(app, "CoastGuard"), trip_id).status_code == 200


def test_departure_needs_both_signatures(app, make_open_trip, morning_clock):
    trip = make_open_trip()
    op, cg = login(app, "Operator"), login(app, "CoastGuard")
    data = {"audit_confirmed": "yes", "override_reason": "x", "unsafe_confirmed": "1"}

    def departed():
        op.post(f"/manifests/{trip}/confirm-departure", data=data)
        with app.app_context():
            return db.session.get(Trip, trip).status == "Departed"

    assert not departed()
    assert sign(app, cg, trip).status_code == 409  # operator goes first
    assert sign(app, op, trip, agreed=False).status_code == 400
    assert sign(app, op, trip).status_code == 200
    assert sign(app, op, trip).status_code == 409  # no overwrite
    assert not departed()
    assert sign(app, cg, trip).status_code == 200
    assert departed()


def test_coast_guard_is_read_only(app, make_open_trip):
    trip = make_open_trip()
    c = login(app, "CoastGuard")
    assert c.get("/coast-guard").status_code == 200
    assert c.get(f"/coast-guard/trips/{trip}").status_code == 200
    assert c.get("/dashboard").status_code == 302
    assert c.get("/passenger/").status_code == 200
    assert c.get("/passenger").headers["Location"].endswith("/passenger/")
    assert c.get(f"/trips/{trip}/confirmation").status_code == 302
    for rule in app.url_map.iter_rules():
        if rule.endpoint in ("static", "auth.login") or rule.endpoint.startswith(
                ("settings.change_", "settings.update_display", "settings.update_personal",
                 "settings.upload_", "settings.remove_", "settings.email_")):
            continue  # the officer's own profile
        for method in rule.methods & {"POST", "PUT", "PATCH", "DELETE"}:
            url = rule.rule
            for arg in rule.arguments:
                url = url.replace(f"<int:{arg}>", "1").replace(f"<{arg}>", "1")
            assert c.open(url, method=method).status_code == 403, url


def test_override_and_signature(app, make_open_trip, morning_clock):
    trip = make_open_trip()
    c = login(app, "Operator")
    url = f"/manifests/{trip}/confirm-departure"
    sign_both(app, c, trip)
    c.post(url, data={"audit_confirmed": "yes"})
    with app.app_context():
        assert OverrideLog.query.count() == 0
    c.post(url, data={"audit_confirmed": "yes", "override_reason": "Checked on site"})
    assert c.post(f"/trips/{trip}/confirmation", data={"signature": PNG}).status_code == 302
    assert c.post(f"/trips/{trip}/confirmation", data={"signature": PNG}).status_code == 409
    assert c.get(f"/manifests/{trip}").status_code in (200, 302)
    with app.app_context():
        assert DepartureSignature.query.one().signer_role == "Operator"
        log = OverrideLog.query.one()
        assert log.recommendation == "Unavailable"
        log.reason = "edited"
        with pytest.raises(ValueError):
            db.session.commit()
        db.session.rollback()


def test_coast_guard_pages_and_readonly_monitoring(app):
    c = login(app, "CoastGuard")
    for url in ("/coast-guard", "/coast-guard/trips", "/coast-guard/records", "/monitoring"):
        r = c.get(url)
        assert r.status_code == 200, url
    html = c.get("/monitoring").get_data(as_text=True)
    assert "/monitoring/add-" not in html
    for url in ("/settings", "/analytics", "/announcements"):
        assert c.get(url).status_code == 200, url

@pytest.mark.parametrize("role,log,records", [
    ("Admin", 200, 200), ("Operator", 403, 403), ("CoastGuard", 302, 200)])
def test_role_access(app, role, log, records):
    c = login(app, role)
    assert c.get("/settings/activity-log").status_code == log
    assert c.get("/coast-guard/records").status_code == records
    page = c.get("/settings").data
    assert (b"View full log" in page) == (role == "Admin")

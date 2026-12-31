from app.extensions import db
from app.models.user import User


def _login(app, role):
    user = User(admin_id=role, password_hash="x", full_name=role, role=role)
    db.session.add(user)
    db.session.commit()
    client = app.test_client()
    with client.session_transaction() as s:
        s.update(user_id=user.id, full_name=role, role=role, admin_csrf="t")
    return client, user


def test_operator_is_refused(app):
    with app.app_context():
        client, _ = _login(app, "Operator")
        assert client.get("/admin/users").status_code == 403
        assert client.get("/admin/audit-logs").status_code == 403


def test_last_admin_is_kept(app):
    with app.app_context():
        client, admin = _login(app, "Admin")
        assert client.get("/admin/audit-logs").status_code == 200
        client.post(f"/admin/users/{admin.id}", data={
            "csrf": "t", "full_name": "A", "role": "Admin", "is_active": "0"})
        assert db.session.get(User, admin.id).is_active


def test_record_pages_load_and_export(app):
    with app.app_context():
        client, _ = _login(app, "Admin")
        for url in ("/admin/passengers", "/admin/passengers?view=manifest",
                    "/admin/trips", "/admin/trips?export=1", "/admin/passengers?export=1"):
            assert client.get(url).status_code == 200, url
        assert b"Trip Records" in client.get("/admin/trips").data


def test_admin_can_grant_and_remove_access(app):
    with app.app_context():
        admin, _ = _login(app, "Admin")
        operator, user = _login(app, "Operator")
        assert operator.get("/admin/audit-logs").status_code == 403
        form = {"csrf": "t", "full_name": "Op", "role": "Operator", "is_active": "1",
                "has_permissions": "1"}
        admin.post(f"/admin/users/{user.id}", data={**form, "perm": ["audit_logs"]})
        assert operator.get("/admin/audit-logs").status_code == 200
        admin.post(f"/admin/users/{user.id}", data=form)
        assert operator.get("/admin/audit-logs").status_code == 403
        assert admin.get(f"/admin/users/{user.id}").status_code == 200

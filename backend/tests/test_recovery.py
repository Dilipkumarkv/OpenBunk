"""Account recovery: owner-side PIN reset (API) and the break-glass CLI."""

import pytest
from conftest import auth

from app.db import SessionLocal
from app.models import Employee, Station
from app.reset_pin import main as reset_pin_cli
from app.security import hash_pin, verify_pin


def _login(client, code, pin):
    return client.post(
        "/api/v1/session",
        json={"station_code": "OB-001", "employee_code": code, "pin": pin},
    )


def _employee(client, owner_token, code):
    employees = client.get("/api/v1/employees", headers=auth(owner_token)).json()
    return next(e for e in employees if e["code"] == code)


def test_owner_resets_pin_revokes_sessions_and_audits(client, owner_token):
    cashier = _login(client, "EMP-02", "123456")
    assert cashier.status_code == 201
    cashier_token = cashier.json()["access_token"]
    target = _employee(client, owner_token, "EMP-02")

    reset = client.post(
        f"/api/v1/employees/{target['id']}/pin",
        headers={**auth(owner_token), "X-Reauth-Pin": "123456"},
        json={"pin": "654321"},
    )
    assert reset.status_code == 204

    # old PIN and every existing session are dead
    assert _login(client, "EMP-02", "123456").status_code == 401
    assert client.get("/api/v1/me", headers=auth(cashier_token)).status_code == 401
    # the new PIN works
    assert _login(client, "EMP-02", "654321").status_code == 201

    audit = client.get("/api/v1/audit", headers=auth(owner_token)).json()
    assert any(
        e["action"] == "employee.pin_reset" and e["entity_id"] == target["id"] for e in audit
    )


def test_pin_reset_requires_owner_and_reauth(client, manager_token, owner_token):
    target = _employee(client, owner_token, "EMP-02")

    forbidden = client.post(
        f"/api/v1/employees/{target['id']}/pin",
        headers={**auth(manager_token), "X-Reauth-Pin": "123456"},
        json={"pin": "654321"},
    )
    assert forbidden.status_code == 403

    no_reauth = client.post(
        f"/api/v1/employees/{target['id']}/pin",
        headers=auth(owner_token),
        json={"pin": "654321"},
    )
    assert no_reauth.status_code == 401

    wrong_reauth = client.post(
        f"/api/v1/employees/{target['id']}/pin",
        headers={**auth(owner_token), "X-Reauth-Pin": "000000"},
        json={"pin": "654321"},
    )
    assert wrong_reauth.status_code == 401


def test_pin_reset_validates_input(client, owner_token):
    target = _employee(client, owner_token, "EMP-02")
    headers = {**auth(owner_token), "X-Reauth-Pin": "123456"}

    for bad in ("12345", "abcdef", ""):
        response = client.post(
            f"/api/v1/employees/{target['id']}/pin", headers=headers, json={"pin": bad}
        )
        assert response.status_code == 422, bad

    unchanged = client.post(
        f"/api/v1/employees/{target['id']}/pin", headers=headers, json={"pin": "123456"}
    )
    assert unchanged.status_code == 400


def test_pin_reset_clears_login_lockout(client, owner_token):
    for _ in range(5):
        assert _login(client, "EMP-02", "999999").status_code == 401
    # even the correct PIN is locked out now
    assert _login(client, "EMP-02", "123456").status_code == 429

    target = _employee(client, owner_token, "EMP-02")
    reset = client.post(
        f"/api/v1/employees/{target['id']}/pin",
        headers={**auth(owner_token), "X-Reauth-Pin": "123456"},
        json={"pin": "654321"},
    )
    assert reset.status_code == 204
    assert _login(client, "EMP-02", "654321").status_code == 201


def test_pin_reset_is_station_scoped(client, owner_token):
    with SessionLocal() as db:
        station = Station(code="OB-002", name="Second Station")
        db.add(station)
        db.flush()
        foreign = Employee(
            station_id=station.id,
            code="S2-01",
            name="Second Owner",
            role="owner",
            pin_hash=hash_pin("999999"),
        )
        db.add(foreign)
        db.commit()
        foreign_id = foreign.id

    response = client.post(
        f"/api/v1/employees/{foreign_id}/pin",
        headers={**auth(owner_token), "X-Reauth-Pin": "123456"},
        json={"pin": "654321"},
    )
    assert response.status_code == 404


def test_break_glass_cli_resets_pin(monkeypatch):
    monkeypatch.setenv("OPENBUNK_NEW_PIN", "777777")
    assert reset_pin_cli(["--station", "OB-001", "--employee", "EMP-02", "--reason", "test"]) == 0

    with SessionLocal() as db:
        employee = db.query(Employee).filter(Employee.code == "EMP-02").one()
        assert verify_pin("777777", employee.pin_hash)
        assert not verify_pin("123456", employee.pin_hash)


def test_break_glass_cli_rejects_short_pin(monkeypatch):
    monkeypatch.setenv("OPENBUNK_NEW_PIN", "123")
    with pytest.raises(SystemExit):
        reset_pin_cli(["--station", "OB-001", "--employee", "EMP-02"])

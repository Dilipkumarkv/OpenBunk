"""Break-glass PIN reset on the host (no signed-in session required).

Use when nobody can sign in any more (lost owner PIN). Requires host/DB access,
which is already privileged, so this is the last resort, not a convenience:

    python -m app.reset_pin --station OB-001 --employee EMP-00 --reason "owner forgot PIN"

The new PIN is read from OPENBUNK_NEW_PIN or prompted interactively. Never pass a
PIN as a command-line argument: it would leak into shell history and process lists.
Every reset is audited with actor=null and payload {"channel": "cli"}.
"""

import argparse
import getpass
import os
import sys

from .db import SessionLocal
from .models import AuditEvent, Employee, LoginAttempt, ReauthAttempt, SessionToken, Station, utcnow
from .security import hash_pin, verify_pin


def _read_pin() -> str:
    pin = os.environ.get("OPENBUNK_NEW_PIN") or getpass.getpass("New PIN (6+ digits): ")
    if len(pin) < 6 or not pin.isdigit():
        raise SystemExit("PIN must be at least 6 digits (digits only).")
    return pin


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Break-glass employee PIN reset")
    parser.add_argument("--station", required=True, help="station code, e.g. OB-001")
    parser.add_argument("--employee", required=True, help="employee code, e.g. EMP-00")
    parser.add_argument("--reason", default="break-glass PIN reset", help="audit reason")
    args = parser.parse_args(argv)

    pin = _read_pin()

    with SessionLocal() as db:
        station = db.query(Station).filter(Station.code == args.station).first()
        if station is None:
            print(f"Station {args.station!r} not found", file=sys.stderr)
            return 1
        employee = (
            db.query(Employee)
            .filter(Employee.station_id == station.id, Employee.code == args.employee)
            .first()
        )
        if employee is None:
            print(f"Employee {args.employee!r} not found at {args.station}", file=sys.stderr)
            return 1
        if verify_pin(pin, employee.pin_hash):
            print("New PIN must differ from the current PIN", file=sys.stderr)
            return 1

        employee.pin_hash = hash_pin(pin)
        revoked = (
            db.query(SessionToken)
            .filter(SessionToken.employee_id == employee.id, SessionToken.revoked_at.is_(None))
            .update({"revoked_at": utcnow()})
        )
        db.query(LoginAttempt).filter(
            LoginAttempt.station_id == station.id, LoginAttempt.employee_code == employee.code
        ).delete()
        db.query(ReauthAttempt).filter(ReauthAttempt.employee_id == employee.id).delete()
        db.add(
            AuditEvent(
                station_id=station.id,
                action="employee.pin_reset",
                entity_type="employee",
                entity_id=str(employee.id),
                reason=args.reason,
                payload={"channel": "cli", "sessions_revoked": revoked},
                actor=None,
            )
        )
        db.commit()

    print(
        f"PIN reset for {args.employee} at {args.station}: "
        f"{revoked} session(s) revoked, lockouts cleared. Audited as employee.pin_reset."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())

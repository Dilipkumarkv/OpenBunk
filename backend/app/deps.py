"""Shared dependencies: DB session, pagination, auth, roles, re-auth, rate limiting."""

from collections.abc import Generator
from datetime import timedelta, timezone

from fastapi import Depends, Request
from sqlalchemy.orm import Session

from .db import get_db
from .errors import ApiError
from .models import Employee, ReauthAttempt, SessionToken, utcnow
from .security import hash_token, verify_pin

ROLES = ("owner", "manager", "cashier", "accountant", "auditor")
# Permission matrix — see docs/permissions.md. Server-side enforced on every endpoint.
REPORTS_AUDIT = ("owner", "manager", "accountant", "auditor")
OPERATIONAL_WRITE = ("owner", "manager")
CASHIER_WRITE = ("owner", "manager", "cashier")
CREDIT_WRITE = ("owner", "manager", "accountant")
ADMIN_ONLY = ("owner",)

ACCESS_TTL = timedelta(minutes=15)
REFRESH_TTL = timedelta(hours=12)

REAUTH_MAX_FAILURES = 5
REAUTH_LOCKOUT = timedelta(minutes=15)


def get_db_dep() -> Generator[Session, None, None]:
    yield from get_db()


def paginate(limit: int, offset: int) -> tuple[int, int]:
    limit = max(1, min(limit, 100))
    offset = max(0, offset)
    return limit, offset


def _aware(dt):
    """SQLite drops tz info; normalize naive datetimes to UTC for comparisons."""
    if dt is None:
        return None
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def get_current_employee(request: Request, db: Session = Depends(get_db_dep)) -> Employee:
    """Access tokens only; refresh tokens cannot call APIs."""
    auth = request.headers.get("authorization", "")
    prefix = "Bearer "
    if not auth.startswith(prefix):
        raise ApiError(401, "Missing bearer token")
    token_hash = hash_token(auth[len(prefix):])
    session = (
        db.query(SessionToken)
        .filter(SessionToken.token_hash == token_hash, SessionToken.kind == "access")
        .first()
    )
    if session is None or _aware(session.revoked_at) is not None or _aware(session.expires_at) < utcnow():
        raise ApiError(401, "Access token expired or revoked")
    employee = db.get(Employee, session.employee_id)
    if employee is None or not employee.active:
        raise ApiError(401, "Employee not found or inactive")
    return employee


def require_roles(*roles: str):
    def dependency(employee: Employee = Depends(get_current_employee)) -> Employee:
        if employee.role not in roles:
            raise ApiError(403, "Insufficient role for this action")
        return employee

    return dependency


def require_reauth(
    request: Request,
    employee: Employee = Depends(get_current_employee),
    db: Session = Depends(get_db_dep),
) -> Employee:
    """Re-authentication for sensitive actions via X-Reauth-Pin (the caller's PIN).

    Wrong PINs are throttled independently of login: 5 failures lock re-auth for
    15 minutes and revoke that employee's sessions. Every failure is audited.
    """
    attempt = (
        db.query(ReauthAttempt)
        .filter(ReauthAttempt.employee_id == employee.id)
        .first()
    )
    locked_until = _aware(attempt.locked_until) if attempt is not None else None
    if locked_until is not None and locked_until > utcnow():
        minutes = int((locked_until - utcnow()).total_seconds() // 60) + 1
        raise ApiError(429, f"Re-authentication locked — try again in ~{minutes} min.")

    pin = request.headers.get("x-reauth-pin")
    if not pin or not verify_pin(pin, employee.pin_hash):
        if attempt is None:
            attempt = ReauthAttempt(
                station_id=employee.station_id, employee_id=employee.id, failures=0
            )
            db.add(attempt)
            db.flush()
        attempt.failures += 1
        if attempt.failures >= REAUTH_MAX_FAILURES:
            attempt.locked_until = utcnow() + REAUTH_LOCKOUT
            db.query(SessionToken).filter(
                SessionToken.employee_id == employee.id,
                SessionToken.revoked_at.is_(None),
            ).update({"revoked_at": utcnow()})
            audit(
                db,
                station_id=employee.station_id,
                action="reauth.locked",
                entity_type="employee",
                entity_id=employee.id,
                payload={"path": request.url.path, "failures": attempt.failures},
                actor=employee.id,
            )
        audit(
            db,
            station_id=employee.station_id,
            action="reauth.failed",
            entity_type="employee",
            entity_id=employee.id,
            payload={"path": request.url.path, "failures": attempt.failures},
            actor=employee.id,
        )
        db.commit()
        raise ApiError(401, "Re-authentication failed — wrong PIN")

    if attempt is not None:
        db.delete(attempt)
        db.commit()
    return employee


# --- Shared sliding-window rate limit (database-backed). ---
# Every API replica enforces against the same rows, so limits hold when more than
# one instance runs. Keys are short-lived (per client IP per endpoint) and rows
# outside the window are pruned on use.
RATE_LIMIT_WINDOW_SECONDS = 60
RATE_LIMIT_PRUNE_SECONDS = 600


def enforce_rate_limit(db: Session, key: str, limit_per_minute: int) -> None:
    """Reject the request with 429 once `key` exceeded `limit_per_minute` per minute.

    Not perfectly atomic under concurrent requests from several replicas at the
    same instant (a small overshoot is possible), which is acceptable for a
    coarse login throttle; lockout by account is the exact control.
    """
    from sqlalchemy import func

    from .models import RateLimitHit

    now = utcnow()
    cutoff = now - timedelta(seconds=RATE_LIMIT_WINDOW_SECONDS)
    db.query(RateLimitHit).filter(RateLimitHit.key == key, RateLimitHit.hit_at < cutoff).delete(
        synchronize_session=False
    )
    # Opportunistic global prune keeps the table bounded even for one-off keys.
    db.query(RateLimitHit).filter(
        RateLimitHit.hit_at < now - timedelta(seconds=RATE_LIMIT_PRUNE_SECONDS)
    ).delete(synchronize_session=False)
    hits = db.query(func.count(RateLimitHit.id)).filter(RateLimitHit.key == key).scalar() or 0
    if hits >= limit_per_minute:
        db.commit()
        raise ApiError(429, "Too many requests")
    db.add(RateLimitHit(key=key, hit_at=now))
    db.commit()


def audit(db, *, station_id, action: str, entity_type: str, entity_id=None, reason=None, payload=None, actor=None):
    from .models import AuditEvent

    db.add(
        AuditEvent(
            station_id=station_id,
            action=action,
            entity_type=entity_type,
            entity_id=str(entity_id) if entity_id is not None else None,
            reason=reason,
            payload=payload,
            actor=str(actor) if actor is not None else None,
        )
    )


__all__ = [
    "ADMIN_ONLY",
    "CASHIER_WRITE",
    "CREDIT_WRITE",
    "OPERATIONAL_WRITE",
    "REPORTS_AUDIT",
    "ROLES",
    "audit",
    "enforce_rate_limit",
    "get_current_employee",
    "get_db_dep",
    "paginate",
    "require_reauth",
    "require_roles",
]

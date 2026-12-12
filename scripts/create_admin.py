"""Appoint an organization administrator from the command line.

Nobody becomes an administrator automatically: not the first account, and
not the person who creates an organization. Use this script once to appoint
the first administrator. After that, administrators manage roles in the app
(Users page) or through the /api/v1/users role endpoints.

The person must already have an account and belong to an organization
(they create one in Settings > Organization, or join by invitation). It uses the same rules as the API
(audit log entry, in-app notification, at least one administrator kept), and
writes straight to the database configured in the root .env (DATABASE_URL).

Examples (from the repository root, with the backend virtualenv):
    backend\\venv\\Scripts\\python scripts\\create_admin.py --email ada@example.com
    backend\\venv\\Scripts\\python scripts\\create_admin.py --user-id 7 --role MANAGER
    backend\\venv\\Scripts\\python scripts\\create_admin.py --list
"""
from __future__ import annotations

import argparse
from pathlib import Path
import sys

BACKEND = Path(__file__).resolve().parents[1] / "backend"
sys.path.insert(0, str(BACKEND))

from fastapi import HTTPException  # noqa: E402
from sqlalchemy import func, select  # noqa: E402

import app.models  # noqa: E402,F401  (registers every table)
from app.core.database import SessionLocal  # noqa: E402
from app.models.organization import Organization  # noqa: E402
from app.models.user import User  # noqa: E402
from app.services import role_service  # noqa: E402


def _list(db) -> int:
    rows = db.execute(
        select(User.id, User.email, User.role, User.is_active, Organization.name)
        .outerjoin(Organization, Organization.id == User.organization_id)
        .where(User.is_deleted.is_(False))
        .order_by(Organization.name, User.role, User.email)
    ).all()
    if not rows:
        print("No accounts yet. Register in the app first.")
        return 0
    print(f"{'ID':>5}  {'ROLE':<8} {'ACTIVE':<6}  {'ORGANIZATION':<28} EMAIL")
    for user_id, email, role, active, organization in rows:
        print(f"{user_id:>5}  {role:<8} {'yes' if active else 'no':<6}  {(organization or '-')[:28]:<28} {email}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Appoint an administrator (or set any role) without signing in.")
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--email", help="Email of an existing account")
    target.add_argument("--user-id", type=int, help="Id of an existing account")
    target.add_argument("--list", action="store_true", help="List accounts with their roles and organizations")
    parser.add_argument("--role", default="ADMIN", type=str.upper, choices=role_service.ROLES, help="Role to set (default ADMIN)")
    args = parser.parse_args(argv)

    db = SessionLocal()
    try:
        if args.list:
            return _list(db)
        query = select(User).where(User.is_deleted.is_(False))
        query = query.where(User.id == args.user_id) if args.user_id is not None else query.where(
            func.lower(User.email) == args.email.strip().lower()
        )
        user = db.scalar(query)
        if user is None:
            print("No account matches. The person must register in the app first.", file=sys.stderr)
            return 1
        try:
            result = role_service.change_role(db, None, user, args.role, source="cli")
        except HTTPException as error:
            print(f"Not changed: {error.detail}", file=sys.stderr)
            return 1
        db.commit()
        if result["changed"]:
            print(f"{result['email']}: {result['previous_role']} -> {result['role']}")
        else:
            print(f"{result['email']} is already {result['role']}; nothing changed.")
        if not user.is_active:
            print("Warning: this account is deactivated and can't sign in until it is reactivated.")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())

import uuid

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, EmailStr, Field

from ..core import auth
from ..core.db import SessionLocal
from ..core.models import User
from .schemas import ADMIN_ONLY, UserOut, errors

router = APIRouter(prefix="/users", tags=["users"], dependencies=[Depends(auth.require_admin)], responses=ADMIN_ONLY)


class UserCreate(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{"email": "grace@example.com", "password": "a-long-initial-passphrase", "display_name": "Grace", "role": "user"}]})
    email: EmailStr
    password: str
    display_name: str = Field(default="", max_length=100)
    role: str = "user"


class UserUpdate(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{"role": "admin"}, {"is_active": False}, {"new_password": "a-new-long-passphrase"}]})
    role: str | None = None
    is_active: bool | None = None
    display_name: str | None = None
    new_password: str | None = None


def _admins(db) -> int:
    return db.query(User).filter(User.role == "admin", User.is_active.is_(True)).count()


@router.get("", response_model=list[UserOut], summary="List users", description="**Admin.** All accounts, oldest first.")
def list_users():
    with SessionLocal() as db:
        return [auth.public_user(u) for u in db.query(User).order_by(User.created_at).all()]


@router.post("", status_code=201, response_model=UserOut, responses=errors(409),
             summary="Create a user", description="**Admin.** Creates an account with the given role (`user` or `admin`).")
def create_user(body: UserCreate):
    if body.role not in ("admin", "user"):
        raise HTTPException(422, "role must be admin or user")
    auth.validate_password(body.password)
    email = body.email.lower()
    with SessionLocal() as db:
        if db.query(User).filter(User.email == email).first():
            raise HTTPException(409, "email already exists")
        u = User(id=uuid.uuid4().hex, email=email, display_name=body.display_name or email.split("@")[0],
                 password_hash=auth.hash_password(body.password), role=body.role)
        db.add(u)
        db.commit()
        return auth.public_user(u)


@router.patch("/{user_id}", response_model=UserOut, responses=errors(404, 409),
              summary="Update a user",
              description="**Admin.** Change role, active flag, display name or password. Changing the role, "
                          "disabling the user or setting a password revokes that user's sessions. The last active "
                          "admin cannot be demoted or disabled (409).")
def update_user(user_id: str, body: UserUpdate, me: User = Depends(auth.require_admin)):
    with SessionLocal() as db:
        u = db.get(User, user_id)
        if not u:
            raise HTTPException(404, "user not found")
        demoting = (body.role == "user" and u.role == "admin") or (body.is_active is False and u.role == "admin")
        if demoting and _admins(db) <= 1:
            raise HTTPException(409, "cannot remove the last active admin")
        if body.role is not None:
            if body.role not in ("admin", "user"):
                raise HTTPException(422, "role must be admin or user")
            u.role = body.role
        if body.is_active is not None:
            u.is_active = body.is_active
        if body.display_name is not None:
            u.display_name = body.display_name
        if body.new_password:
            auth.validate_password(body.new_password)
            u.password_hash = auth.hash_password(body.new_password)
        db.commit()
        if body.is_active is False or body.new_password or body.role is not None:
            auth.revoke_all(u.id)
        return auth.public_user(u)

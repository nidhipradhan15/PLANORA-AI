from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from app.core.deps import get_current_user
from app.core.security import create_access_token, hash_password, verify_password
from app.database import get_db
from app.models.entities import User
from app.schemas.api import LoginInput, UserCreate, UserUpdate

router = APIRouter(prefix="/auth", tags=["authentication"])


def user_view(user: User):
    return {"id": user.id, "name": user.name, "email": user.email, "bio": user.bio, "skills": user.skills, "avatar_color": user.avatar_color, "theme": user.theme, "notifications_enabled": user.notifications_enabled, "created_at": user.created_at}


@router.post("/register", status_code=201)
def register(payload: UserCreate, db: Session = Depends(get_db)):
    email = payload.email.lower()
    if db.query(User).filter_by(email=email).first():
        raise HTTPException(409, "An account with this email already exists")
    user = User(name=payload.name.strip(), email=email, password_hash=hash_password(payload.password))
    db.add(user); db.commit(); db.refresh(user)
    return {"access_token": create_access_token(str(user.id)), "token_type": "bearer", "user": user_view(user)}


@router.post("/login")
def login(payload: LoginInput, db: Session = Depends(get_db)):
    user = db.query(User).filter_by(email=payload.email.lower()).first()
    if not user or not verify_password(payload.password, user.password_hash):
        raise HTTPException(401, "Email or password is incorrect")
    return {"access_token": create_access_token(str(user.id)), "token_type": "bearer", "user": user_view(user)}


@router.get("/me")
def me(user: User = Depends(get_current_user)):
    return user_view(user)


@router.patch("/me")
def update_me(payload: UserUpdate, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    values = payload.model_dump(exclude_unset=True)
    if any(value is None for value in values.values()):
        raise HTTPException(422, "Profile fields cannot be null")
    if values.get("theme") is not None and values["theme"] not in {"light", "dark"}:
        raise HTTPException(422, "Theme must be light or dark")
    for key, value in values.items():
        setattr(user, key, value)
    db.commit(); db.refresh(user)
    return user_view(user)


@router.post("/change-password")
def change_password(body: dict, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    current = body.get("current_password", "")
    new = body.get("new_password", "")
    if not verify_password(current, user.password_hash):
        raise HTTPException(400, "Current password is incorrect")
    if len(new) < 8 or len(new) > 128:
        raise HTTPException(422, "New password must be between 8 and 128 characters")
    user.password_hash = hash_password(new)
    db.commit()
    return {"message": "Password updated"}


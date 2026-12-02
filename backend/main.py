import os
from datetime import date, timedelta, datetime
from pathlib import Path
from dotenv import load_dotenv
from pydantic import BaseModel

# Load .env file
load_dotenv()

from fastapi import FastAPI, HTTPException, Header, UploadFile, File
from fastapi.middleware.cors import CORSMiddleware
import base64
import uuid
import time
import io
from PIL import Image
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy.exc import IntegrityError

from database.database import (
    Base,
    engine,
    SessionLocal
)

from database.models import (
    User,
    DailySchedule,
    FoodLog
)

from backend.schemas import (
    UserCreate,
    UserLogin,
    WeeklyScheduleData,
    FoodLogCreate
)

from backend.security import (
    hash_password,
    verify_password,
    create_access_token,
    verify_access_token,
    verify_access_token_payload,
    normalize_email
)

from services.calorie_service import (
    estimate_calories,
    search_indian_foods
)




# =========================================
# PATHS & STORAGE
# =========================================

BASE_DIR = Path(__file__).resolve().parent.parent

FRONTEND_DIR = BASE_DIR / "frontend"
UPLOADS_DIR = BASE_DIR / "uploads"
FOOD_IMAGES_DIR = UPLOADS_DIR / "food_images"
FOOD_IMAGES_DIR.mkdir(parents=True, exist_ok=True)


# =========================================
# FASTAPI
# =========================================

app = FastAPI(
    title="AERIVA AI",
    description="AI-powered health and lifestyle assistant",
    version="1.0.0"
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# =========================================
# DATABASE & MIGRATIONS
# =========================================

Base.metadata.create_all(bind=engine)

ACCOUNTS_BACKUP_FILE = BASE_DIR / "database" / "accounts_backup.json"

def sync_accounts_backup():
    """
    Ensures accounts are always preserved in database and backed up to JSON.
    Restores any missing accounts to SQLite if DB was recreated or restarted,
    and backs up all current accounts to JSON file.
    """
    try:
        import json
        db = SessionLocal()
        backup_accounts = {}
        if ACCOUNTS_BACKUP_FILE.exists():
            try:
                with open(ACCOUNTS_BACKUP_FILE, "r", encoding="utf-8") as f:
                    backup_accounts = json.load(f)
            except Exception as e:
                print("Failed to read accounts backup:", e)
                backup_accounts = {}

        # 1. Restore any missing accounts from backup into DB
        existing_users = {u.email.lower().strip(): u for u in db.query(User).all()}
        db_changed = False
        for email_key, u_data in backup_accounts.items():
            norm_email = email_key.lower().strip()
            if norm_email not in existing_users:
                new_u = User(
                    name=u_data.get("name", "Aeriva User"),
                    email=norm_email,
                    password=u_data.get("password", ""),
                    age=u_data.get("age"),
                    height=u_data.get("height"),
                    weight=u_data.get("weight"),
                    health_goal=u_data.get("health_goal"),
                    onboarding_completed=bool(u_data.get("onboarding_completed", False))
                )
                db.add(new_u)
                db_changed = True

        if db_changed:
            db.commit()

        # 2. Update backup with all existing DB users
        all_users = db.query(User).all()
        current_backup = {}
        for u in all_users:
            current_backup[u.email.lower().strip()] = {
                "id": u.id,
                "name": u.name,
                "email": u.email.lower().strip(),
                "password": u.password,
                "age": u.age,
                "height": u.height,
                "weight": u.weight,
                "health_goal": u.health_goal,
                "onboarding_completed": u.onboarding_completed
            }
        with open(ACCOUNTS_BACKUP_FILE, "w", encoding="utf-8") as f:
            json.dump(current_backup, f, indent=2)

        db.close()
    except Exception as e:
        print("Accounts sync note:", e)

def save_user_to_backup(user: User):
    """Saves or updates a single user record in accounts_backup.json."""
    try:
        import json
        current_backup = {}
        if ACCOUNTS_BACKUP_FILE.exists():
            try:
                with open(ACCOUNTS_BACKUP_FILE, "r", encoding="utf-8") as f:
                    current_backup = json.load(f)
            except Exception:
                current_backup = {}
        current_backup[user.email.lower().strip()] = {
            "id": user.id,
            "name": user.name,
            "email": user.email.lower().strip(),
            "password": user.password,
            "age": user.age,
            "height": user.height,
            "weight": user.weight,
            "health_goal": user.health_goal,
            "onboarding_completed": bool(user.onboarding_completed)
        }
        with open(ACCOUNTS_BACKUP_FILE, "w", encoding="utf-8") as f:
            json.dump(current_backup, f, indent=2)
    except Exception as e:
        print("Save user backup error:", e)

def ensure_db_migrations():
    """Ensures SQLite tables include optional evolution/nutrition columns."""
    try:
        import sqlite3
        db_path = BASE_DIR / "database" / "aeriva.db"
        if db_path.exists():
            conn = sqlite3.connect(str(db_path))
            cursor = conn.cursor()

            cursor.execute("PRAGMA table_info(food_logs)")
            food_cols = [r[1] for r in cursor.fetchall()]
            if "image_url" not in food_cols:
                cursor.execute("ALTER TABLE food_logs ADD COLUMN image_url VARCHAR")
            if "is_junk" not in food_cols:
                cursor.execute("ALTER TABLE food_logs ADD COLUMN is_junk BOOLEAN NOT NULL DEFAULT 0")

            cursor.execute("PRAGMA table_info(users)")
            user_cols = [r[1] for r in cursor.fetchall()]
            if "diet_level" not in user_cols:
                cursor.execute("ALTER TABLE users ADD COLUMN diet_level INTEGER NOT NULL DEFAULT 1")
            if "active_logo_tier" not in user_cols:
                cursor.execute("ALTER TABLE users ADD COLUMN active_logo_tier INTEGER NOT NULL DEFAULT 1")
            if "last_level_eval_date" not in user_cols:
                cursor.execute("ALTER TABLE users ADD COLUMN last_level_eval_date DATE")
            if "last_level_direction" not in user_cols:
                cursor.execute("ALTER TABLE users ADD COLUMN last_level_direction VARCHAR")

            conn.commit()
            conn.close()
    except Exception as e:
        print("Database migration check note:", e)

ensure_db_migrations()
sync_accounts_backup()


# =========================================
# 7-DAY FOOD IMAGE RETENTION CLEANUP
# =========================================

def cleanup_old_food_images(max_age_days: int = 7):
    """
    Cleans up food images older than max_age_days (1 week).
    Removes files from uploads/food_images/ and clears image_url in database.
    """
    try:
        cutoff_date = date.today() - timedelta(days=max_age_days)
        cutoff_seconds = time.time() - (max_age_days * 86400)

        # Clear expired references from database
        db = SessionLocal()
        try:
            old_logs = (
                db.query(FoodLog)
                .filter(FoodLog.log_date < cutoff_date, FoodLog.image_url.isnot(None))
                .all()
            )
            for item in old_logs:
                if item.image_url:
                    rel_path = item.image_url.lstrip("/")
                    target_file = BASE_DIR / rel_path
                    if target_file.exists() and target_file.is_file():
                        try:
                            target_file.unlink()
                        except Exception:
                            pass
                item.image_url = None
            if old_logs:
                db.commit()
        finally:
            db.close()

        # Delete any orphaned image files in FOOD_IMAGES_DIR older than 7 days
        if FOOD_IMAGES_DIR.exists():
            for f in FOOD_IMAGES_DIR.iterdir():
                if f.is_file() and not f.name.startswith("."):
                    stat = f.stat()
                    if stat.st_mtime < cutoff_seconds:
                        try:
                            f.unlink()
                        except Exception:
                            pass
    except Exception as err:
        print("Old food images cleanup note:", err)

# Auto cleanup images older than 7 days on startup
cleanup_old_food_images(7)


def save_food_image_file(image_bytes: bytes) -> str:
    """Saves image bytes to uploads/food_images and returns the relative URL."""
    FOOD_IMAGES_DIR.mkdir(parents=True, exist_ok=True)
    filename = f"food_{int(time.time())}_{uuid.uuid4().hex[:8]}.jpg"
    target_path = FOOD_IMAGES_DIR / filename

    try:
        img = Image.open(io.BytesIO(image_bytes))
        img = img.convert("RGB")
        img.thumbnail((1600, 1600))
        img.save(target_path, format="JPEG", quality=85, optimize=True)
    except Exception:
        with open(target_path, "wb") as f:
            f.write(image_bytes)

    # Clean up older images (7-day retention)
    cleanup_old_food_images(max_age_days=7)

    return f"/uploads/food_images/{filename}"


# =========================================
# STATIC FILES
# =========================================

app.mount(
    "/static",
    StaticFiles(directory=str(FRONTEND_DIR)),
    name="static"
)

app.mount(
    "/uploads",
    StaticFiles(directory=str(UPLOADS_DIR)),
    name="uploads"
)



# =========================================
# HOME
# =========================================

@app.get("/")
def home():
    return FileResponse(str(FRONTEND_DIR / "index.html"))


# =========================================
# REGISTER
# =========================================

@app.post("/register")
def register_user(user: UserCreate):
    db = SessionLocal()

    try:
        email = normalize_email(str(user.email))

        existing_user = (
            db.query(User)
            .filter(User.email == email)
            .first()
        )

        if existing_user:
            raise HTTPException(
                status_code=400,
                detail="Account already exists, please sign in"
            )

        hashed_password = hash_password(user.password)

        new_user = User(
            name=user.name.strip(),
            email=email,
            password=hashed_password,
            age=user.age,
            height=user.height,
            weight=user.weight,
            health_goal=user.health_goal,
            onboarding_completed=False
        )

        db.add(new_user)
        db.commit()
        db.refresh(new_user)

        save_user_to_backup(new_user)

        token = create_access_token({
            "sub": str(new_user.id),
            "email": new_user.email,
            "name": new_user.name
        })

        return {
            "message": "User registered successfully",
            "user_id": new_user.id,
            "name": new_user.name,
            "email": new_user.email,
            "access_token": token,
            "token_type": "bearer",
            "onboarding_completed": bool(new_user.onboarding_completed)
        }

    except HTTPException:
        db.rollback()
        raise

    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=400,
            detail="Account already exists, please sign in"
        )

    finally:
        db.close()


# =========================================
# LOGIN
# =========================================

@app.post("/login")
def login_user(user: UserLogin):
    db = SessionLocal()

    try:
        email = normalize_email(str(user.email))

        existing_user = (
            db.query(User)
            .filter(User.email == email)
            .first()
        )

        if not existing_user:
            raise HTTPException(
                status_code=401,
                detail="Invalid email or password"
            )

        password_is_valid = verify_password(
            user.password,
            existing_user.password
        )

        if not password_is_valid:
            raise HTTPException(
                status_code=401,
                detail="Invalid email or password"
            )

        save_user_to_backup(existing_user)

        token = create_access_token({
            "sub": str(existing_user.id),
            "email": existing_user.email,
            "name": existing_user.name
        })

        return {
            "access_token": token,
            "token_type": "bearer",
            "user_id": existing_user.id,
            "name": existing_user.name,
            "email": existing_user.email,
            "onboarding_completed": bool(existing_user.onboarding_completed)
        }

    finally:
        db.close()


# =========================================
# DEVICE / GUEST AUTHENTICATION (NO ACCOUNT NEEDED)
# =========================================

class DeviceAuthRequest(BaseModel):
    device_id: str | None = None
    name: str | None = None


@app.post("/auth/device")
def auth_device(req: DeviceAuthRequest):
    """
    Creates or logs in a persistent device-bound user account.
    Stores and persists data on the backend database and associates it with this device.
    """
    import secrets
    raw_id = (req.device_id or "").strip()
    if not raw_id:
        raw_id = f"dev_{secrets.token_hex(12)}"

    device_email = f"{raw_id.lower()}@device.aeriva.local"
    name = (req.name or "").strip() or "Device Athlete"

    db = SessionLocal()
    try:
        user = db.query(User).filter(User.email == device_email).first()
        if not user:
            random_pw = secrets.token_urlsafe(32)
            user = User(
                name=name,
                email=device_email,
                password=hash_password(random_pw),
                onboarding_completed=True,
                age=22,
                height=175.0,
                weight=68.0,
                health_goal="Maintain & Build Strength"
            )
            db.add(user)
            db.commit()
            db.refresh(user)
            save_user_to_backup(user)

        token = create_access_token({
            "sub": str(user.id),
            "email": user.email,
            "name": user.name
        })

        return {
            "message": "Device authentication successful",
            "access_token": token,
            "token_type": "bearer",
            "device_id": raw_id,
            "user": {
                "id": user.id,
                "name": user.name,
                "email": user.email,
                "age": user.age or 22,
                "height": user.height or 175,
                "weight": user.weight or 68,
                "health_goal": user.health_goal or "Maintain & Build Strength",
                "is_device_account": True
            }
        }
    finally:
        db.close()


# =========================================
# GOOGLE SIGN-IN & AUTHENTICATION
# =========================================

class GoogleAuthRequest(BaseModel):
    id_token: str


@app.get("/auth/google/client-id")
def get_google_client_id():
    """Returns the Google Client ID configured in environment."""
    return {"client_id": os.getenv("GOOGLE_CLIENT_ID", "").strip()}


@app.get("/auth/google/callback")
def google_callback_page():
    """Fallback handler for OAuth redirect callbacks."""
    return FileResponse(str(FRONTEND_DIR / "index.html"))


@app.post("/auth/google")
def auth_google(req: GoogleAuthRequest):
    """
    Verifies Google ID token, registers new user or signs in existing user,
    and returns a valid AERIVA JWT access token.
    """
    import requests
    import secrets

    token_str = req.id_token.strip()
    if not token_str:
        raise HTTPException(status_code=400, detail="Missing Google ID token")

    # Verify ID token with Google's public tokeninfo service
    try:
        resp = requests.get(
            f"https://oauth2.googleapis.com/tokeninfo?id_token={token_str}",
            timeout=10.0
        )
        if resp.status_code != 200:
            raise HTTPException(status_code=400, detail="Invalid Google token")
        info = resp.json()
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Failed to verify Google token: {str(e)}")

    email = info.get("email")
    if not email:
        raise HTTPException(status_code=400, detail="Google token does not contain an email address")

    email = normalize_email(email)
    google_sub = str(info.get("sub", "")).strip() or None
    name = (info.get("name") or info.get("given_name") or "Google User").strip()

    db = SessionLocal()
    try:
        # Identity lookup: Google sub claim first, then normalized email
        user = None
        if google_sub:
            user = db.query(User).filter(User.google_id == google_sub).first()
        if not user:
            user = db.query(User).filter(User.email == email).first()

        is_new_user = False

        if not user:
            is_new_user = True
            random_pw = secrets.token_urlsafe(32)
            hashed_pw = hash_password(random_pw)
            user = User(
                name=name,
                email=email,
                google_id=google_sub,
                password=hashed_pw,
                onboarding_completed=False
            )
            db.add(user)
            db.commit()
            db.refresh(user)
        else:
            # Existing user: link google_id if missing, return existing row
            if google_sub and not user.google_id:
                user.google_id = google_sub
                db.commit()
                db.refresh(user)

        save_user_to_backup(user)

        token = create_access_token({
            "sub": str(user.id),
            "email": user.email,
            "name": user.name
        })

        has_profile = bool(user.age and user.height and user.weight and user.health_goal)

        return {
            "message": "Google authentication successful",
            "access_token": token,
            "token_type": "bearer",
            "user": {
                "id": user.id,
                "name": user.name,
                "email": user.email,
                "age": user.age,
                "height": user.height,
                "weight": user.weight,
                "health_goal": user.health_goal,
                "onboarding_completed": bool(user.onboarding_completed)
            },
            "onboarding_completed": bool(user.onboarding_completed),
            "profile_completed": has_profile,
            "is_new_user": is_new_user
        }
    finally:
        db.close()


class ProfileUpdateRequest(BaseModel):
    name: str | None = None
    age: int | None = None
    height: float | None = None  # feet
    weight: float | None = None  # kg
    health_goal: str | None = None


@app.post("/auth/update-profile")
def update_profile(
    req: ProfileUpdateRequest,
    authorization: str | None = Header(default=None)
):
    """
    Updates the authenticated user's physical metrics and health goals.
    """
    if not authorization:
        raise HTTPException(status_code=401, detail="Authentication token required")

    user = get_current_user(authorization)
    db = SessionLocal()
    try:
        db_user = db.query(User).filter(User.id == user.id).first()
        if not db_user:
            raise HTTPException(status_code=404, detail="User not found")

        if req.name and req.name.strip():
            db_user.name = req.name.strip()
        if req.age is not None:
            db_user.age = req.age
        if req.height is not None:
            db_user.height = req.height
        if req.weight is not None:
            db_user.weight = req.weight
        if req.health_goal and req.health_goal.strip():
            db_user.health_goal = req.health_goal.strip()

        db.commit()
        db.refresh(db_user)

        save_user_to_backup(db_user)

        has_profile = bool(db_user.age and db_user.height and db_user.weight and db_user.health_goal)

        return {
            "message": "Profile updated successfully",
            "user": {
                "id": db_user.id,
                "name": db_user.name,
                "email": db_user.email,
                "age": db_user.age,
                "height": db_user.height,
                "weight": db_user.weight,
                "health_goal": db_user.health_goal,
                "onboarding_completed": bool(db_user.onboarding_completed)
            },
            "profile_completed": has_profile,
            "onboarding_completed": bool(db_user.onboarding_completed)
        }
    finally:
        db.close()


# =========================================
# PERMANENT USER ACCOUNT DELETION
# =========================================

@app.delete("/auth/delete-account")
def delete_user_account(authorization: str | None = Header(default=None)):
    """
    Permanently deletes user account, cascade-deleting all daily schedules and food logs.
    """
    if not authorization:
        raise HTTPException(status_code=401, detail="Authentication token required")
    user = get_current_user(authorization)
    db = SessionLocal()
    try:
        db_user = db.query(User).filter(User.id == user.id).first()
        if not db_user:
            raise HTTPException(status_code=404, detail="User not found")

        # Delete user record (cascades to daily_schedules, food_logs)
        db.delete(db_user)
        db.commit()
        return {
            "status": "success",
            "message": "User account and all associated records permanently deleted."
        }
    finally:
        db.close()


# =========================================
# DEVELOPMENT PASSWORD RESET
# =========================================

@app.post("/dev/reset-password")
def reset_password(email: str, new_password: str):
    if not new_password:
        raise HTTPException(
            status_code=400,
            detail="Password cannot be empty"
        )

    if len(new_password) < 6:
        raise HTTPException(
            status_code=400,
            detail="Password must contain at least 6 characters"
        )

    db = SessionLocal()

    try:
        email = normalize_email(email)

        user = (
            db.query(User)
            .filter(User.email == email)
            .first()
        )

        if not user:
            raise HTTPException(
                status_code=404,
                detail="Account not found"
            )

        user.password = hash_password(new_password)
        db.commit()

        return {
            "message": "Password reset successfully",
            "email": user.email
        }

    finally:
        db.close()


# =========================================
# CURRENT USER HELPER
# =========================================

def get_current_user(authorization: str | None):
    if not authorization:
        raise HTTPException(
            status_code=401,
            detail="Authorization header required"
        )

    if not authorization.startswith("Bearer "):
        raise HTTPException(
            status_code=401,
            detail="Invalid authorization header"
        )

    token = authorization.replace("Bearer ", "", 1).strip()
    payload = verify_access_token_payload(token)

    if not payload:
        raise HTTPException(
            status_code=401,
            detail="Invalid or expired token"
        )

    user_id = payload.get("sub")
    email = payload.get("email")
    name = payload.get("name", "Aeriva User")

    db = SessionLocal()

    try:
        user = None
        if user_id and str(user_id).isdigit():
            user = (
                db.query(User)
                .filter(User.id == int(user_id))
                .first()
            )

        if not user and email:
            norm_email = normalize_email(str(email))
            user = (
                db.query(User)
                .filter(User.email == norm_email)
                .first()
            )
            # If Render ephemeral storage wiped DB between deploys, restore verified device/JWT account cleanly
            if not user and norm_email.endswith("@device.aeriva.local"):
                import secrets
                user = User(
                    name=name or "Device Athlete",
                    email=norm_email,
                    password=hash_password(secrets.token_urlsafe(32)),
                    onboarding_completed=True,
                    age=22,
                    height=175.0,
                    weight=68.0,
                    health_goal="Maintain & Build Strength"
                )
                db.add(user)
                db.commit()
                db.refresh(user)
                save_user_to_backup(user)

        if not user:
            raise HTTPException(
                status_code=401,
                detail="User not found"
            )

        return user

    finally:
        db.close()


# =========================================
# ME
# =========================================

@app.get("/me")
def get_me(authorization: str | None = Header(default=None)):
    user = get_current_user(authorization)

    return {
        "id": user.id,
        "name": user.name,
        "email": user.email,
        "age": user.age,
        "height": user.height,
        "weight": user.weight,
        "health_goal": user.health_goal,
        "onboarding_completed": bool(user.onboarding_completed)
    }


# =========================================
# SAVE WEEKLY SCHEDULE
# =========================================

@app.post("/schedule/weekly")
def save_weekly_schedule(
    schedule_data: WeeklyScheduleData,
    authorization: str | None = Header(default=None)
):
    user = get_current_user(authorization)
    db = SessionLocal()

    try:
        db.query(DailySchedule).filter(
            DailySchedule.user_id == user.id
        ).delete()

        for item in schedule_data.schedules:
            schedule = DailySchedule(
                user_id=user.id,
                day_of_week=item.day_of_week,
                wake_up_time=item.wake_up_time,
                breakfast_time=item.breakfast_time,
                lunch_time=item.lunch_time,
                snack_time=item.snack_time,
                dinner_time=item.dinner_time,
                work_start_time=item.work_start_time,
                work_end_time=item.work_end_time,
                free_start_time=item.free_start_time,
                free_end_time=item.free_end_time,
                sleep_time=item.sleep_time
            )
            db.add(schedule)

        current_user = (
            db.query(User)
            .filter(User.id == user.id)
            .first()
        )

        if current_user:
            current_user.onboarding_completed = True

        db.commit()

        return {
            "message": "Weekly schedule saved successfully",
            "onboarding_completed": True
        }

    finally:
        db.close()


# =========================================
# GET WEEKLY SCHEDULE
# =========================================

@app.get("/schedule/weekly")
def get_weekly_schedule(authorization: str | None = Header(default=None)):
    user = get_current_user(authorization)
    db = SessionLocal()

    try:
        schedules = (
            db.query(DailySchedule)
            .filter(DailySchedule.user_id == user.id)
            .all()
        )

        return [
            {
                "id": item.id,
                "day_of_week": item.day_of_week,
                "wake_up_time": item.wake_up_time,
                "breakfast_time": item.breakfast_time,
                "lunch_time": item.lunch_time,
                "snack_time": item.snack_time,
                "dinner_time": item.dinner_time,
                "work_start_time": item.work_start_time,
                "work_end_time": item.work_end_time,
                "free_start_time": item.free_start_time,
                "free_end_time": item.free_end_time,
                "sleep_time": item.sleep_time
            }
            for item in schedules
        ]

    finally:
        db.close()


# =========================================
# FOOD LOG
# =========================================

@app.post("/food/log")
def log_food(
    food: FoodLogCreate,
    authorization: str | None = Header(default=None)
):
    user = get_current_user(authorization)

    calorie_data = estimate_calories(
        food.food_name,
        food.quantity
    )

    # Ensure calories is a numeric float for database storage
    calculated_calories = float(calorie_data.get("calories", 0.0))
    is_junk_flag = bool(calorie_data.get("is_junk", False))

    db = SessionLocal()

    try:
        food_log = FoodLog(
            user_id=user.id,
            log_date=date.today(),
            meal_type=food.meal_type,
            food_name=food.food_name,
            quantity=str(food.quantity),
            calories=calculated_calories,
            is_junk=is_junk_flag,
            image_url=food.image_url
        )

        db.add(food_log)
        db.commit()
        db.refresh(food_log)

        return {
            "id": food_log.id,
            "log_date": str(food_log.log_date),
            "meal_type": food_log.meal_type,
            "food_name": food_log.food_name,
            "quantity": food.quantity,
            "calories": calculated_calories,
            "image_url": food_log.image_url
        }

    finally:
        db.close()


# =========================================
# FOOD SEARCH & AUTOCOMPLETE
# =========================================

@app.get("/food/search")
def search_food(q: str = "", limit: int = 20):
    return {
        "query": q,
        "results": search_indian_foods(q, limit=limit)
    }


@app.get("/food/database")
def get_all_food_items():
    items = search_indian_foods("", limit=10)
    return {
        "count": len(items),
        "items": items
    }



# =========================================
# FOOD ESTIMATE
# =========================================

@app.post("/food/estimate")
def get_food_estimate(data: dict):
    food_name = str(data.get("food_name", "")).strip()
    quantity = float(data.get("quantity", 1.0))
    return estimate_calories(food_name, quantity)


# =========================================
# AI FOOD IMAGE SCANNING & VISION
# =========================================

@app.post("/food/upload-image")
async def upload_food_image(
    file: UploadFile = File(...),
    authorization: str | None = Header(default=None)
):
    """Directly uploads a food photo and stores it for up to 1 week."""
    user = get_current_user(authorization)
    image_bytes = await file.read()
    if not image_bytes:
        raise HTTPException(status_code=400, detail="Empty image file")
    image_url = save_food_image_file(image_bytes)
    return {"image_url": image_url, "message": "Photo stored successfully for 7 days."}


@app.post("/food/scan-image")
async def scan_food_image(
    file: UploadFile = File(None),
    payload: dict = None
):
    from agents.food_agent import analyze_food_image_langgraph

    image_bytes = None
    mime_type = "image/jpeg"

    if file:
        image_bytes = await file.read()
        mime_type = file.content_type or "image/jpeg"
    elif payload and "image_base64" in payload:
        raw_b64 = str(payload["image_base64"])
        if "," in raw_b64:
            header, raw_b64 = raw_b64.split(",", 1)
            if "image/png" in header:
                mime_type = "image/png"
            elif "image/webp" in header:
                mime_type = "image/webp"
            elif "image/gif" in header:
                mime_type = "image/gif"
        try:
            image_bytes = base64.b64decode(raw_b64)
        except Exception as e:
            raise HTTPException(status_code=400, detail="Invalid base64 image data")

    if not image_bytes:
        raise HTTPException(status_code=400, detail="Please upload a food image or pass base64 image data")

    # Store the photo securely in uploads/food_images (retained for up to 1 week)
    saved_image_url = save_food_image_file(image_bytes)

    try:
        result = analyze_food_image_langgraph(image_bytes, mime_type=mime_type)
        result["image_url"] = saved_image_url
        result["is_recognized"] = True
        return result
    except Exception as e:
        print("Vision scan error details:", e)
        # Check if filename offers any helpful hint
        inferred_name = ""
        if file and file.filename:
            raw_fn = os.path.splitext(file.filename)[0].replace("_", " ").replace("-", " ")
            if not re.match(r"^(?:img|image|photo|screenshot|camera|\d+)", raw_fn.lower()):
                inferred_name = raw_fn.title()

        return {
            "food_name": inferred_name,
            "portion_description": "1 standard serving",
            "quantity": 1.0,
            "calories": 250.0 if inferred_name else 0.0,
            "macros": {"protein": 8.0, "carbs": 32.0, "fat": 9.0} if inferred_name else {"protein": 0.0, "carbs": 0.0, "fat": 0.0},
            "explanation": f"Photo saved to food logs. AI Vision Note: {str(e)}",
            "image_url": saved_image_url,
            "is_recognized": bool(inferred_name),
            "error_detail": str(e)
        }


# =========================================
# BATCH FOOD LOG
# =========================================

@app.post("/food/log/batch")
def log_food_batch(
    payload: dict,
    authorization: str | None = Header(default=None)
):
    user = get_current_user(authorization)
    items = payload.get("items", [])
    meal_type = payload.get("meal_type", "Snack")
    batch_image_url = payload.get("image_url") or None

    if not items:
        raise HTTPException(status_code=400, detail="No food items provided")

    db = SessionLocal()
    logged_records = []

    try:
        for idx, item in enumerate(items):
            name = str(item.get("food_name", "")).strip()
            if not name:
                continue
            qty = float(item.get("quantity", 1.0))
            item_image_url = item.get("image_url") or batch_image_url
            provided_cals = item.get("calories")
            item_is_junk = bool(item.get("is_junk", False))
            if provided_cals is not None and float(provided_cals) > 0:
                cals = float(provided_cals)
                if not item_is_junk:
                    item_is_junk = _is_junk_food_name(name)
            else:
                cal_data = estimate_calories(name, qty)
                cals = float(cal_data.get("calories", 0.0))
                item_is_junk = bool(cal_data.get("is_junk", False)) or _is_junk_food_name(name)

            food_log = FoodLog(
                user_id=user.id,
                log_date=date.today(),
                meal_type=meal_type,
                food_name=name,
                quantity=str(qty),
                calories=cals,
                is_junk=item_is_junk,
                image_url=item_image_url
            )
            db.add(food_log)
            db.flush()
            logged_records.append({
                "id": food_log.id,
                "log_date": str(food_log.log_date),
                "meal_type": food_log.meal_type,
                "food_name": food_log.food_name,
                "quantity": qty,
                "calories": cals,
                "image_url": food_log.image_url
            })

        db.commit()
        return {"logged": logged_records, "count": len(logged_records)}
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        db.close()


# =========================================
# TODAY FOOD LOGS
# =========================================

@app.get("/food/log/today")
def get_today_food_logs(authorization: str | None = Header(default=None)):
    user = get_current_user(authorization)
    cleanup_old_food_images(max_age_days=7)
    db = SessionLocal()

    try:
        logs = (
            db.query(FoodLog)
            .filter(
                FoodLog.user_id == user.id,
                FoodLog.log_date == date.today()
            )
            .order_by(FoodLog.created_at.desc())
            .all()
        )

        result = []
        for item in logs:
            qty = 1.0
            try:
                if item.quantity:
                    qty = float(item.quantity)
            except Exception:
                qty = 1.0
            result.append({
                "id": item.id,
                "log_date": str(item.log_date),
                "meal_type": item.meal_type,
                "food_name": item.food_name,
                "quantity": qty,
                "calories": float(item.calories) if item.calories is not None else 0.0,
                "image_url": item.image_url,
                "created_at": item.created_at.strftime("%I:%M %p") if item.created_at else ""
            })
        return result

    finally:
        db.close()


# =========================================
# 7-DAY (1 WEEK) FOOD & PHOTO HISTORY
# =========================================

@app.get("/food/log/week")
def get_week_food_logs(authorization: str | None = Header(default=None)):
    """
    Returns food logs and photos for up to 7 days (1 week).
    Automatically runs 7-day retention cleanup.
    """
    user = get_current_user(authorization)
    cleanup_old_food_images(max_age_days=7)

    today = date.today()
    start_date = today - timedelta(days=6)

    db = SessionLocal()
    try:
        logs = (
            db.query(FoodLog)
            .filter(
                FoodLog.user_id == user.id,
                FoodLog.log_date >= start_date,
                FoodLog.log_date <= today
            )
            .order_by(FoodLog.log_date.desc(), FoodLog.created_at.desc())
            .all()
        )

        # Build 7-day chronological buckets
        days_map = {}
        for d in range(7):
            cur_date = today - timedelta(days=d)
            d_str = str(cur_date)
            label = "Today" if d == 0 else ("Yesterday" if d == 1 else cur_date.strftime("%a, %b %d"))
            days_map[d_str] = {
                "date": d_str,
                "label": label,
                "total_calories": 0.0,
                "meals": []
            }

        for item in logs:
            d_str = str(item.log_date)
            if d_str in days_map:
                cals = float(item.calories) if item.calories is not None else 0.0
                days_map[d_str]["total_calories"] += cals
                qty = 1.0
                try:
                    if item.quantity:
                        qty = float(item.quantity)
                except Exception:
                    qty = 1.0
                days_map[d_str]["meals"].append({
                    "id": item.id,
                    "meal_type": item.meal_type,
                    "food_name": item.food_name,
                    "quantity": qty,
                    "calories": round(cals, 1),
                    "image_url": item.image_url,
                    "time": item.created_at.strftime("%I:%M %p") if item.created_at else ""
                })

        for d_str in days_map:
            days_map[d_str]["total_calories"] = round(days_map[d_str]["total_calories"])

        return {
            "retention": "Images are stored up to 1 week (7 days) and auto-purged.",
            "days": list(days_map.values())
        }
    finally:
        db.close()


# =========================================
# MONTHLY FOOD LOG ARCHIVE
# =========================================

@app.get("/food/log/monthly")
def get_monthly_food_logs(
    month: str | None = None,
    authorization: str | None = Header(default=None)
):
    """
    Returns food logs grouped by month and date for comprehensive monthly nutrition tracking.
    month format: YYYY-MM (e.g. 2026-11). If omitted, defaults to current month.
    """
    if not authorization:
        raise HTTPException(status_code=401, detail="Authentication token required")
    user = get_current_user(authorization)

    today = date.today()
    if not month or not re.match(r"^\d{4}-\d{2}$", month):
        month = today.strftime("%Y-%m")

    try:
        year_str, month_str = month.split("-")
        target_year = int(year_str)
        target_month = int(month_str)
    except Exception:
        target_year = today.year
        target_month = today.month
        month = today.strftime("%Y-%m")

    import calendar
    _, num_days = calendar.monthrange(target_year, target_month)
    start_date = date(target_year, target_month, 1)
    end_date = date(target_year, target_month, num_days)

    db = SessionLocal()
    try:
        # 1. Fetch all distinct months for user to populate month picker
        all_dates = (
            db.query(FoodLog.log_date)
            .filter(FoodLog.user_id == user.id)
            .distinct()
            .all()
        )
        avail_months = sorted(
            list({d[0].strftime("%Y-%m") for d in all_dates if d[0]}),
            reverse=True
        )
        if month not in avail_months:
            avail_months.insert(0, month)

        # 2. Query logs for the selected month
        logs = (
            db.query(FoodLog)
            .filter(
                FoodLog.user_id == user.id,
                FoodLog.log_date >= start_date,
                FoodLog.log_date <= end_date
            )
            .order_by(FoodLog.log_date.desc(), FoodLog.created_at.desc())
            .all()
        )

        month_dt = datetime(target_year, target_month, 1)
        month_name = month_dt.strftime("%B %Y")

        total_calories = 0.0
        days_map = {}
        food_frequency = {}

        for item in logs:
            cals = float(item.calories) if item.calories is not None else 0.0
            total_calories += cals
            d_str = str(item.log_date)

            fn = (item.food_name or "Food Item").strip()
            food_frequency[fn] = food_frequency.get(fn, 0) + 1

            if d_str not in days_map:
                try:
                    day_label = item.log_date.strftime("%a, %b %d")
                    day_name = item.log_date.strftime("%A")
                except Exception:
                    day_label = d_str
                    day_name = ""
                days_map[d_str] = {
                    "date": d_str,
                    "label": day_label,
                    "day_name": day_name,
                    "total_calories": 0.0,
                    "meals": []
                }

            days_map[d_str]["total_calories"] += cals

            qty = 1.0
            try:
                if item.quantity:
                    qty = float(item.quantity)
            except Exception:
                qty = 1.0

            days_map[d_str]["meals"].append({
                "id": item.id,
                "meal_type": item.meal_type,
                "food_name": item.food_name,
                "quantity": qty,
                "calories": round(cals, 1),
                "image_url": item.image_url,
                "created_at": item.created_at.strftime("%I:%M %p") if item.created_at else ""
            })

        for d_str in days_map:
            days_map[d_str]["total_calories"] = round(days_map[d_str]["total_calories"], 1)

        sorted_days = sorted(days_map.values(), key=lambda x: x["date"], reverse=True)
        days_with_logs = len(sorted_days)
        avg_daily = round(total_calories / max(1, days_with_logs), 1)

        top_foods = sorted(food_frequency.items(), key=lambda x: x[1], reverse=True)[:5]
        top_foods_list = [{"name": name, "count": count} for name, count in top_foods]

        return {
            "month": month,
            "month_name": month_name,
            "available_months": avail_months,
            "total_meals": len(logs),
            "total_calories": round(total_calories, 1),
            "days_logged": days_with_logs,
            "average_daily_calories": avg_daily,
            "top_foods": top_foods_list,
            "days": sorted_days
        }
    finally:
        db.close()


# =========================================
# NEXT-DAY MEAL SUGGESTIONS BASED ON TODAY & YESTERDAY
# =========================================

@app.get("/food/suggestions/next-day")
def get_next_day_food_suggestions(authorization: str | None = Header(default=None)):
    user = None
    if authorization:
        try:
            user = get_current_user(authorization)
        except Exception:
            user = None

    db = SessionLocal()

    today = date.today()
    yesterday = today - timedelta(days=1)
    tomorrow = today + timedelta(days=1)

    try:
        # 1. Fetch Today and Yesterday Food Logs
        today_logs = []
        yesterday_logs = []
        if user:
            today_logs = (
                db.query(FoodLog)
                .filter(FoodLog.user_id == user.id, FoodLog.log_date == today)
                .all()
            )
            yesterday_logs = (
                db.query(FoodLog)
                .filter(FoodLog.user_id == user.id, FoodLog.log_date == yesterday)
                .all()
            )

        today_calories = sum(float(l.calories or 0.0) for l in today_logs)
        yesterday_calories = sum(float(l.calories or 0.0) for l in yesterday_logs)

        today_foods = [l.food_name.lower() for l in today_logs]
        yesterday_foods = [l.food_name.lower() for l in yesterday_logs]
        all_recent_foods = today_foods + yesterday_foods

        # Calorie Baseline
        weight = float(user.weight or 68.0) if (user and user.weight) else 68.0
        goal = (user.health_goal or "Maintain weight").lower() if (user and user.health_goal) else "maintain weight"

        # Determine target daily calories based on user goal
        if "loss" in goal or "lose" in goal:
            base_target = 1600.0
        elif "gain" in goal or "muscle" in goal:
            base_target = 2200.0
        else:
            base_target = 1900.0

        # Try Groq AI dynamic meal planning based on 48h history
        from agents.food_agent import get_groq_llm
        groq_llm = get_groq_llm(model="openai/gpt-oss-120b", temperature=0.2)
        if groq_llm:
            try:
                import json as json_mod
                groq_prompt = (
                    "You are a clinical nutritionist specialized in Indian cuisine. "
                    f"User goal: {goal}, Weight: {weight}kg. Target calories: ~{base_target} kcal.\n"
                    f"Today's logged foods: {', '.join(today_foods) if today_foods else 'None logged yet'} (Total: {round(today_calories)} kcal)\n"
                    f"Yesterday's logged foods: {', '.join(yesterday_foods) if yesterday_foods else 'None logged yet'} (Total: {round(yesterday_calories)} kcal)\n"
                    "Synthesize a customized Next-Day Indian Meal Plan (Breakfast, Lunch, Snack, Dinner) specifically offsetting or balancing what they ate today and yesterday. "
                    "Output strictly valid JSON with no markdown and no extra text:\n"
                    "{\n"
                    '  "status": "3-5 word status title (e.g. Metabolic Reset & Detox / High-Protein Replenishment / Balanced Fiber Fueling)",\n'
                    '  "rationale": "2-3 sentences explaining exactly how tomorrow\'s menu balances today\'s and yesterday\'s logged meals",\n'
                    '  "meals": [\n'
                    '    {"meal_type": "Breakfast", "food_name": "...", "portion": "...", "calories": 250, "category": "...", "reason": "..."},\n'
                    '    {"meal_type": "Lunch", "food_name": "...", "portion": "...", "calories": 420, "category": "...", "reason": "..."},\n'
                    '    {"meal_type": "Snack", "food_name": "...", "portion": "...", "calories": 130, "category": "...", "reason": "..."},\n'
                    '    {"meal_type": "Dinner", "food_name": "...", "portion": "...", "calories": 320, "category": "...", "reason": "..."}\n'
                    '  ]\n'
                    "}"
                )
                groq_res = groq_llm.invoke(groq_prompt)
                groq_txt = groq_res.content.strip()
                if groq_txt.startswith("```"):
                    groq_txt = re.sub(r"^```(?:json)?\s*", "", groq_txt)
                    groq_txt = re.sub(r"\s*```$", "", groq_txt)
                parsed_plan = json_mod.loads(groq_txt)
                if "meals" in parsed_plan and len(parsed_plan["meals"]) >= 3:
                    total_rec = sum(float(m.get("calories", 0)) for m in parsed_plan["meals"])
                    return {
                        "target_date": str(tomorrow),
                        "status": parsed_plan.get("status", "Groq AI Personalized Plan"),
                        "rationale": parsed_plan.get("rationale", ""),
                        "today_calories": round(today_calories, 1),
                        "yesterday_calories": round(yesterday_calories, 1),
                        "today_meals_logged": len(today_logs),
                        "yesterday_meals_logged": len(yesterday_logs),
                        "total_recommended_calories": round(total_rec),
                        "meals": parsed_plan["meals"]
                    }
            except Exception as e:
                print("Groq next-day suggestion fallback to heuristics:", e)

        # Heuristic Pattern Analysis of Present and Before Day (when Groq key not set)
        is_heavy_eating = (today_calories > 2200) or (yesterday_calories > 2200) or ((today_calories + yesterday_calories) > 4200)
        is_low_protein = not any(any(k in f for k in ["egg", "paneer", "chicken", "dal", "chana", "sprout", "soya", "fish"]) for f in all_recent_foods)
        is_high_carb_fried = any(any(k in f for k in ["biryani", "samosa", "bhatura", "puri", "pakora", "fried", "burger", "pizza", "sweet", "jalebi"]) for f in all_recent_foods)
        is_light_eating = (today_calories > 0 and today_calories < 1300) and (yesterday_calories < 1300)


        # Plan Next-Day Meals dynamically based on past 2 days
        if is_heavy_eating or is_high_carb_fried:
            status = "Metabolic Reset & Detox"
            rationale = (
                f"Your intake over the past 48 hours (Today: {round(today_calories)} kcal, Yesterday: {round(yesterday_calories)} kcal) "
                "had higher caloric density or refined carbs. Tomorrow's plan focuses on light, high-fiber, and plant-based protein options "
                "to reset your digestion, reduce water retention, and stabilize insulin sensitivity."
            )
            meals = [
                {
                    "meal_type": "Breakfast",
                    "food_name": "Moong Dal Chilla & Mint Chutney",
                    "portion": "2 small chillas with fresh mint chutney & 1 cup Green Tea",
                    "calories": 240,
                    "category": "Healthy & Fitness",
                    "reason": "Rich in lean plant protein and complex fiber; gentle on morning digestion without heavy carbs."
                },
                {
                    "meal_type": "Lunch",
                    "food_name": "2 Multigrain Phulkas + Palak Dal + Kachumber Salad",
                    "portion": "2 phulkas, 1 bowl spinach toor dal, 1 large plate fresh cucumber-tomato salad",
                    "calories": 370,
                    "category": "Dals & Pulses",
                    "reason": "Provides iron, folate, and sustained fullness while balancing out past carbohydrate surplus."
                },
                {
                    "meal_type": "Snack",
                    "food_name": "Roasted Makhana & Tender Coconut Water",
                    "portion": "1 bowl lightly spiced fox nuts + 1 glass natural coconut water",
                    "calories": 135,
                    "category": "Healthy & Fitness",
                    "reason": "Zero trans fats, rich in potassium and electrolytes to flush excess sodium from recent meals."
                },
                {
                    "meal_type": "Dinner",
                    "food_name": "Vegetable Moong Dal Khichdi with Low-Fat Curd",
                    "portion": "1 bowl light khichdi cooked with carrots, beans & peas + 1 cup dahi",
                    "calories": 260,
                    "category": "Rice & Biryani",
                    "reason": "Ayurvedic gut-healing staple. High bioavailability and low glycemic impact for restful sleep."
                }
            ]
        elif is_low_protein:
            status = "High-Protein Replenishment"
            rationale = (
                f"Analysis of today ({round(today_calories)} kcal) and yesterday ({round(yesterday_calories)} kcal) showed limited protein sources. "
                "Tomorrow's menu incorporates lean protein across every meal to support muscle recovery, satiety, and metabolic rate."
            )
            meals = [
                {
                    "meal_type": "Breakfast",
                    "food_name": "Sprouts Salad with Boiled Eggs or Paneer",
                    "portion": "1 bowl sprouted moong with 2 boiled egg whites (or 60g raw paneer) & lemon",
                    "calories": 230,
                    "category": "Healthy & Fitness",
                    "reason": "Delivers 18g+ of bioavailable morning protein to jumpstart muscle repair and curb hunger pangs."
                },
                {
                    "meal_type": "Lunch",
                    "food_name": "Paneer Bhurji / Grilled Chicken with 2 Phulkas & Dal Tadka",
                    "portion": "1 bowl cottage cheese bhurji (or chicken curry), 2 phulkas, 1 cup yellow dal",
                    "calories": 480,
                    "category": "Veg Curries",
                    "reason": "High-protein powerhouse lunch maintaining steady amino acid delivery and sustained afternoon focus."
                },
                {
                    "meal_type": "Snack",
                    "food_name": "Boiled Peanut Chaat or Sattu Sharbat",
                    "portion": "1 small bowl tempered boiled peanuts with chopped onions & lime",
                    "calories": 160,
                    "category": "Healthy & Fitness",
                    "reason": "Slow-digesting plant protein and healthy unsaturated fats preventing late-evening cravings."
                },
                {
                    "meal_type": "Dinner",
                    "food_name": "Vegetable Clear Soup & 2 Moong Dal Chillas / Grilled Tikka",
                    "portion": "1 warm bowl broccoli-carrot broth + 2 chillas with curd",
                    "calories": 290,
                    "category": "Healthy & Fitness",
                    "reason": "Light, high-protein evening recovery meal ensuring peak nocturnal growth hormone release."
                }
            ]
        elif is_light_eating:
            status = "Nutrient Density & Energy Boost"
            rationale = (
                f"Your logged intake over the last 2 days (Today: {round(today_calories)} kcal, Yesterday: {round(yesterday_calories)} kcal) "
                "was lower than your body's maintenance needs. Tomorrow's plan provides wholesome, nutrient-dense Indian meals to replenish glycogen and energy."
            )
            meals = [
                {
                    "meal_type": "Breakfast",
                    "food_name": "Masala Dosa with Sambar & Coconut Chutney",
                    "portion": "1 golden dosa with potato filling, 1 cup sambar, 1 tablespoon chutney",
                    "calories": 330,
                    "category": "South Indian Breakfast",
                    "reason": "Balanced fermented carbs and lentils to replenish liver glycogen stores for daytime vitality."
                },
                {
                    "meal_type": "Lunch",
                    "food_name": "Steamed Basmati Rice with Rajma Masala & Cucumber Raita",
                    "portion": "1 cup rice, 1 hearty bowl slow-cooked rajma, 1 bowl cool cucumber raita",
                    "calories": 490,
                    "category": "Dals & Pulses",
                    "reason": "Complete amino acid profile (rice + kidney beans), high soluble fiber, and gut-healthy probiotics."
                },
                {
                    "meal_type": "Snack",
                    "food_name": "Mixed Seasonal Fruit Bowl & Almonds",
                    "portion": "1 bowl papaya, apple & pomegranate with 6-8 soaked almonds",
                    "calories": 160,
                    "category": "Healthy & Fitness",
                    "reason": "Packed with vitamin C, antioxidants, and healthy omega fatty acids."
                },
                {
                    "meal_type": "Dinner",
                    "food_name": "2 Methi Parathas with Paneer Bhurji & Yellow Moong Dal",
                    "portion": "2 soft parathas, 1 cup paneer bhurji, 1 cup light dal",
                    "calories": 420,
                    "category": "Breads & Rotis",
                    "reason": "Nutrient-dense comforting dinner promoting restorative deep sleep."
                }
            ]
        else:
            status = "Optimal Balanced Nutrition"
            rationale = (
                f"Your nutrition over the present day ({round(today_calories)} kcal) and yesterday ({round(yesterday_calories)} kcal) "
                f"is on a steady trajectory. Tomorrow's curated Indian menu maintains healthy macro balance, consistent energy, and steady metabolic burn."
            )
            meals = [
                {
                    "meal_type": "Breakfast",
                    "food_name": "Vegetable Poha or 2 Idlis with Sambar",
                    "portion": "1 bowl flattened rice with peanuts, curry leaves & lime (or 2 idlis with sambar)",
                    "calories": 220,
                    "category": "South Indian Breakfast",
                    "reason": "Probiotic fermentation / iron-fortified poha offering easy digestibility and sustained morning glucose."
                },
                {
                    "meal_type": "Lunch",
                    "food_name": "2 Whole Wheat Rotis + Dal Tadka + Bhindi Masala + Curd",
                    "portion": "2 rotis, 1 cup tempered dal, 1 bowl spiced okra, 1 cup fresh dahi",
                    "calories": 430,
                    "category": "Veg Curries",
                    "reason": "Classic Indian thali balance: complex carbohydrates, plant protein, dietary fiber, and active digestive cultures."
                },
                {
                    "meal_type": "Snack",
                    "food_name": "Chaas (Spiced Buttermilk) & Roasted Makhana",
                    "portion": "1 tall glass mint-cumin buttermilk + 1 small bowl roasted lotus seeds",
                    "calories": 120,
                    "category": "Beverages & Drinks",
                    "reason": "Cooling beverage that beats afternoon fatigue without sugary calorie spikes."
                },
                {
                    "meal_type": "Dinner",
                    "food_name": "Moong Dal Khichdi or 2 Phulkas with Mix Veg Curry",
                    "portion": "1 bowl light khichdi with 1 spoon ghee (or 2 phulkas with seasonal sabzi)",
                    "calories": 310,
                    "category": "Rice & Biryani",
                    "reason": "Warm, light, wholesome dinner allowing your body to transition seamlessly into recovery."
                }
            ]

        total_recommended_cals = sum(m["calories"] for m in meals)

        return {
            "target_date": str(tomorrow),
            "status": status,
            "rationale": rationale,
            "today_calories": round(today_calories, 1),
            "yesterday_calories": round(yesterday_calories, 1),
            "today_meals_logged": len(today_logs),
            "yesterday_meals_logged": len(yesterday_logs),
            "total_recommended_calories": total_recommended_cals,
            "meals": meals
        }

    finally:
        db.close()


# =========================================
# SMART EXERCISE & FREE-TIME WORKOUT RECOMMENDATION
# =========================================

@app.post("/exercise/recommend")
def get_exercise_recommendation(
    payload: dict,
    authorization: str | None = Header(default=None)
):
    user = None
    if authorization:
        try:
            user = get_current_user(authorization)
        except Exception:
            user = None

    db = SessionLocal()

    steps = int(payload.get("steps", 0))
    calories_input = payload.get("daily_calories")

    try:
        # 1. Calculate calories consumed today if not passed
        if calories_input is None:
            if user:
                today_logs = (
                    db.query(FoodLog)
                    .filter(FoodLog.user_id == user.id, FoodLog.log_date == date.today())
                    .all()
                )
                daily_calories = sum(float(l.calories or 0.0) for l in today_logs)
            else:
                daily_calories = 610.0
        else:
            daily_calories = float(calories_input)

        # 2. User metrics & Basal Metabolic Rate
        weight_kg = float(user.weight or 68.0) if (user and user.weight) else 68.0
        raw_height = float(user.height or 172.0) if (user and user.height) else 172.0
        height_cm = (raw_height * 30.48) if (raw_height < 10.0) else raw_height
        age = int(user.age or 25) if (user and user.age) else 25
        goal = str(user.health_goal or "Maintain health").lower() if (user and user.health_goal) else "maintain health"

        # Mifflin-St Jeor Basal Metabolic Rate estimate
        bmr = (10 * weight_kg) + (6.25 * height_cm) - (5 * age) + 5
        tdee_sedentary = bmr * 1.25

        # Calories burned through steps (approx 0.04 kcal per step)
        step_burn = round(steps * 0.04, 1)

        # Net balance: food consumed minus maintenance baseline and step burn
        net_calorie_balance = round(daily_calories - (tdee_sedentary + step_burn), 1)

        # 3. Schedule Check for Free Time Window Today
        days = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
        today_weekday = days[date.today().weekday()]

        schedule = None
        if user:
            schedule = (
                db.query(DailySchedule)
                .filter(
                    DailySchedule.user_id == user.id,
                    DailySchedule.day_of_week.ilike(today_weekday)
                )
                .first()
            )

        free_start = schedule.free_start_time if schedule and schedule.free_start_time else "17:30"
        free_end = schedule.free_end_time if schedule and schedule.free_end_time else "18:30"

        # Calculate free time window duration in minutes
        try:
            sh, sm = map(int, free_start.split(":"))
            eh, em = map(int, free_end.split(":"))
            total_free_mins = (eh * 60 + em) - (sh * 60 + sm)
            if total_free_mins <= 0:
                total_free_mins = 60
        except Exception:
            total_free_mins = 60

        # 4. Tailor Exercise Time & Routines Based on Food & Steps
        # Higher calorie surplus or low step count demands higher intensity workout
        if daily_calories > 2100 or net_calorie_balance > 250 or (steps < 4000 and daily_calories > 1500):
            needed_burn = 280
            # Target 35-40 mins, but capped at available free time
            recommended_mins = min(max(30, total_free_mins - 10), 40)
            workout_title = "Metabolic Fat-Burn & Calisthenics Circuit"
            intensity = "High"
            desc = (
                f"You consumed {round(daily_calories)} kcal today with {steps:,} steps walked (~{round(step_burn)} kcal burned). "
                f"To offset the net surplus and accelerate lipid oxidation, dedicate {recommended_mins} minutes during your free window."
            )
            exercises = [
                {
                    "name": "Dynamic Warmup & Arm Circles",
                    "key": "warmup",
                    "duration": "3 mins",
                    "reps": "Continuous movement",
                    "target_muscles": "Shoulders, Upper Back & Chest",
                    "instructions": [
                        "Stand upright with feet shoulder-width apart and extend arms straight out to sides.",
                        "Make controlled circular motions with arms, gradually increasing circle size for 30s.",
                        "Reverse circle direction, then add gentle torso rotations to awaken your spine."
                    ]
                },
                {
                    "name": "Jumping Jacks & High Knees",
                    "key": "jumping_jacks",
                    "duration": "8 mins",
                    "reps": "4 sets × 45s work / 15s rest",
                    "target_muscles": "Full Body Cardio & Calves",
                    "instructions": [
                        "Start with feet together and arms at sides. Jump feet wide while bringing arms overhead.",
                        "Land softly on the balls of your feet and immediately jump back to starting position.",
                        "Switch to high knees: drive knees upward alternately toward chest at a rapid pace."
                    ]
                },
                {
                    "name": "Bodyweight Air Squats & Alternating Lunges",
                    "key": "squats",
                    "duration": "10 mins",
                    "reps": "4 sets × 15 reps each",
                    "target_muscles": "Quadriceps, Glutes & Hamstrings",
                    "instructions": [
                        "Stand with feet shoulder-width apart, chest upright, and toes pointed slightly out.",
                        "Hinge hips backward and bend knees until thighs are at least parallel to floor.",
                        "Drive through heels to stand. Step forward into a lunge, bending both knees to 90 degrees."
                    ]
                },
                {
                    "name": "Mountain Climbers & Push-Ups",
                    "key": "pushups",
                    "duration": "8 mins",
                    "reps": "3 sets × 12 reps",
                    "target_muscles": "Chest, Triceps & Core",
                    "instructions": [
                        "Assume a high plank position with wrists directly under shoulders and body straight.",
                        "Drive one knee toward chest and switch legs rapidly in a rhythmic running cadence.",
                        "For push-ups: lower chest until 2 inches from floor, elbows at 45°, then press up explosively."
                    ]
                },
                {
                    "name": "Forearm Plank Holds",
                    "key": "plank",
                    "duration": "4 mins",
                    "reps": "3 sets × 45s hold",
                    "target_muscles": "Deep Abdominal Wall & Lower Back",
                    "instructions": [
                        "Rest forearms on the floor with elbows directly under shoulders, hands separated.",
                        "Extend legs back, tuck pelvis slightly, and brace your core as if anticipating impact.",
                        "Maintain a continuous straight line from crown of head to heels without sagging hips."
                    ]
                },
                {
                    "name": "Full Body Hamstring & Quad Stretch",
                    "key": "stretching",
                    "duration": "3 mins",
                    "reps": "Cool-down recovery",
                    "target_muscles": "Hamstrings, Quads & Lower Back",
                    "instructions": [
                        "Stand tall, bend one knee and grasp ankle behind you to stretch front of thigh for 30s.",
                        "Extend one heel forward, hinge at the waist, and reach toward toes to stretch hamstring.",
                        "Breathe deeply and smoothly to allow muscle fibers to relax and recover."
                    ]
                }
            ]
        elif steps >= 10000 or (daily_calories < 1400 and daily_calories > 0):
            needed_burn = 140
            recommended_mins = min(20, total_free_mins)
            workout_title = "Active Recovery, Mobility & Core Flow"
            intensity = "Low - Moderate"
            desc = (
                f"Fantastic daily activity! You logged {steps:,} steps (~{round(step_burn)} kcal burned) and kept nutrition balanced. "
                f"A gentle {recommended_mins}-minute mobility and core routine during your free window will flush lactic acid and protect posture."
            )
            exercises = [
                {
                    "name": "Cat-Cow & Spine Decompression",
                    "key": "cat_cow",
                    "duration": "4 mins",
                    "reps": "Controlled breathing",
                    "target_muscles": "Erector Spinae & Thoracic Mobility",
                    "instructions": [
                        "Begin on all fours in tabletop position, wrists under shoulders and knees under hips.",
                        "Inhale: Drop your belly toward the mat, lift your chest, chin, and tailbone (Cow Pose).",
                        "Exhale: Pull your navel firmly to your spine, rounding back toward ceiling and tucking chin (Cat Pose)."
                    ]
                },
                {
                    "name": "Surya Namaskar (Sun Salutations)",
                    "key": "surya_namaskar",
                    "duration": "8 mins",
                    "reps": "6 slow rounds",
                    "target_muscles": "Full Body Mobility & Core",
                    "instructions": [
                        "Stand tall with palms joined in prayer position at chest (Pranamasana).",
                        "Inhale: Raise arms overhead and gently arch backward (Hastauttanasana).",
                        "Exhale: Fold forward from hips to touch feet, flowing through plank, cobra, and downward dog."
                    ]
                },
                {
                    "name": "Glute Bridges & Bird-Dog Core",
                    "key": "glute_bridge",
                    "duration": "5 mins",
                    "reps": "3 sets × 12 reps",
                    "target_muscles": "Gluteus Maximus, Hamstrings & Core",
                    "instructions": [
                        "Lie on your back with knees bent and feet flat on the floor hip-width apart.",
                        "Drive through heels to lift hips until thighs and torso align; squeeze glutes at the top for 2s.",
                        "For Bird-Dog: on all fours, simultaneously extend right arm forward and left leg backward."
                    ]
                },
                {
                    "name": "Child's Pose & Deep Hip Openers",
                    "key": "child_pose",
                    "duration": "3 mins",
                    "reps": "Restorative stretches",
                    "target_muscles": "Hips, Groin & Latissimus",
                    "instructions": [
                        "Kneel on the floor with big toes touching, spreading your knees wide apart.",
                        "Lower your hips all the way back onto your heels and fold torso forward between thighs.",
                        "Extend arms out on floor in front of you, rest forehead down, and take slow calming breaths."
                    ]
                }
            ]
        else:
            needed_burn = 210
            recommended_mins = min(max(25, total_free_mins - 15), 30)
            workout_title = "Cardio-Strength Interval Power Session"
            intensity = "Moderate"
            desc = (
                f"You logged {round(daily_calories)} kcal and {steps:,} steps (~{round(step_burn)} kcal burned). "
                f"Completing this {recommended_mins}-minute session during your free window ({free_start} – {free_end}) keeps your metabolism firing at peak efficiency."
            )
            exercises = [
                {
                    "name": "Brisk Pace Warmup & Torso Twists",
                    "key": "warmup",
                    "duration": "3 mins",
                    "reps": "Warmup",
                    "target_muscles": "Spine Rotators & Dynamic Joints",
                    "instructions": [
                        "March briskly in place, swinging arms to increase blood circulation and body temperature.",
                        "Plant feet shoulder-width and gently rotate torso left and right with relaxed arms."
                    ]
                },
                {
                    "name": "Bodyweight Squats to Overhead Reach",
                    "key": "squats",
                    "duration": "7 mins",
                    "reps": "3 sets × 15 reps",
                    "target_muscles": "Legs, Glutes & Shoulders",
                    "instructions": [
                        "Lower into a steady squat, keeping knees behind toes and chest lifted.",
                        "As you push back up to standing, extend both arms straight overhead toward the sky."
                    ]
                },
                {
                    "name": "Incline Push-Ups / Knee Push-Ups",
                    "key": "pushups",
                    "duration": "6 mins",
                    "reps": "3 sets × 10 reps",
                    "target_muscles": "Pectorals & Triceps",
                    "instructions": [
                        "Place hands on an elevated ledge or keep knees grounded to maintain strict horizontal posture.",
                        "Lower chest with control until elbows form a 90° angle, then push back to starting extension."
                    ]
                },
                {
                    "name": "Brisk Walk-Jog Intervals or Skipping",
                    "key": "jumping_jacks",
                    "duration": "8 mins",
                    "reps": "30s sprint / 30s walk",
                    "target_muscles": "Cardiovascular Endurance & Calves",
                    "instructions": [
                        "Alternate between 30 seconds of high-intensity jogging or skipping and 30 seconds of brisk walking.",
                        "Maintain a steady rhythmic breath and land softly on the balls of your feet."
                    ]
                },
                {
                    "name": "Full Body Spine & Shoulder Release",
                    "key": "stretching",
                    "duration": "3 mins",
                    "reps": "Cool-down",
                    "target_muscles": "Full Body Posterior Chain",
                    "instructions": [
                        "Interlace fingers and stretch arms upward, taking deep diaphragmatic inhales.",
                        "Bend softly from side to side to elongate the ribcage and decompress spine."
                    ]
                }
            ]

        # Calculate exact free time schedule window
        try:
            sh, sm = map(int, free_start.split(":"))
            end_minutes = sm + recommended_mins
            workout_end_h = sh + (end_minutes // 60)
            workout_end_m = end_minutes % 60
            exercise_slot = f"{free_start} – {str(workout_end_h).zfill(2)}:{str(workout_end_m).zfill(2)}"
        except Exception:
            exercise_slot = f"{free_start} ({recommended_mins} mins)"

        return {
            "recommended_duration_minutes": recommended_mins,
            "target_calories_to_burn": needed_burn,
            "intensity": intensity,
            "workout_name": workout_title,
            "free_time_slot": exercise_slot,
            "full_free_window": f"{free_start} – {free_end}",
            "description": desc,
            "daily_calories": round(daily_calories),
            "steps_walked": steps,
            "steps_calories_burned": round(step_burn),
            "net_calorie_balance": round(net_calorie_balance),
            "exercises": exercises
        }

    finally:
        db.close()


# =========================================
# EXERCISE VIDEO PLAN (DIET & STEP DRIVEN)
# =========================================

@app.get("/exercise/video-plan")
def get_exercise_video_plan(
    steps: int = 0,
    authorization: str | None = Header(default=None)
):
    """
    Returns ordered video exercise plan and reason text based on user's current diet and step count.
    Uses frontend/videos/manifest.json.
    """
    manifest_path = FRONTEND_DIR / "videos" / "manifest.json"
    manifest_data = {}
    if manifest_path.exists():
        try:
            with open(manifest_path, "r", encoding="utf-8") as f:
                manifest_data = json.load(f)
        except Exception:
            manifest_data = {}

    exercises_dict = manifest_data.get("exercises", {})
    diet_mappings = manifest_data.get("diet_mappings", {})

    user = None
    if authorization:
        try:
            user = get_current_user(authorization)
        except Exception:
            user = None

    db = SessionLocal()
    try:
        daily_calories = 0.0
        if user:
            today_logs = (
                db.query(FoodLog)
                .filter(FoodLog.user_id == user.id, FoodLog.log_date == date.today())
                .all()
            )
            daily_calories = sum(float(l.calories or 0.0) for l in today_logs)

        # Baseline TDEE & burn
        weight_kg = float(user.weight or 68.0) if (user and user.weight) else 68.0
        raw_height = float(user.height or 172.0) if (user and user.height) else 172.0
        height_cm = (raw_height * 30.48) if (raw_height < 10.0) else raw_height
        age = int(user.age or 25) if (user and user.age) else 25
        bmr = (10 * weight_kg) + (6.25 * height_cm) - (5 * age) + 5
        tdee = bmr * 1.25
        step_burn = round(steps * 0.04, 1)
        net_calorie_balance = round(daily_calories - (tdee + step_burn), 1)

        # Categorize
        if daily_calories > 2100 or net_calorie_balance > 250:
            category = "calorie_surplus"
        elif daily_calories < 1200 or net_calorie_balance < -350:
            category = "calorie_deficit"
        elif steps < 2000:
            category = "sedentary"
        else:
            category = "balanced"

        mapping = diet_mappings.get(category, diet_mappings.get("balanced", {
            "reason": "Balanced daily activity & strength session",
            "exercises": ["warmup", "squat", "pushup", "jumping_jacks", "plank", "stretching"]
        }))

        plan_exercises = []
        for ex_key in mapping.get("exercises", []):
            if ex_key in exercises_dict:
                plan_exercises.append(exercises_dict[ex_key])
            else:
                plan_exercises.append({
                    "key": ex_key,
                    "title": ex_key.replace("_", " ").title(),
                    "poster": "/static/athlete-squat.jpg",
                    "file_mp4": f"/static/videos/{ex_key}.mp4",
                    "file_webm": f"/static/videos/{ex_key}.webm",
                    "target_muscles": "Full Body",
                    "form_tips": ["Maintain controlled form and steady breathing."]
                })

        return {
            "category": category,
            "reason": mapping.get("reason", "Customized daily workout"),
            "daily_calories": round(daily_calories),
            "net_calorie_balance": round(net_calorie_balance),
            "exercises": plan_exercises
        }
    finally:
        db.close()


# =========================================
# HEALTH ANALYSIS
# =========================================


@app.post("/health/analyze")
def analyze_health(
    sleep_hours: float,
    food_details: str,
    daily_calories: float,
    exercise_minutes: float,
    daily_routine: str,
    authorization: str | None = Header(default=None)
):
    user = get_current_user(authorization)

    try:
        from agents.health_agent import health_graph

        result = health_graph.invoke(
            {
                "user_name": user.name or "Player",
                "age": user.age or 25,
                "height": ((float(user.height) * 30.48 if float(user.height) < 10.0 else float(user.height)) if user.height else 170.0),
                "weight": user.weight or 65.0,
                "health_goal": user.health_goal or "Maintain health",
                "sleep_hours": sleep_hours,
                "food_details": food_details,
                "daily_calories": daily_calories,
                "exercise_minutes": exercise_minutes,
                "daily_routine": daily_routine
            }
        )

        return result

    except Exception as error:
        return {
            "message": "Health analysis completed with basic data",
            "user_id": user.id,
            "sleep_hours": sleep_hours,
            "daily_calories": daily_calories,
            "exercise_minutes": exercise_minutes,
            "error": str(error)
        }


# =========================================
# AI HEALTH PRECAUTIONS & LIVE SHIELD
# =========================================

@app.get("/health/precautions")
def get_health_precautions(
    steps: int = 0,
    exercise_minutes: int = 0,
    authorization: str | None = Header(default=None)
):
    user = get_current_user(authorization)
    db = SessionLocal()

    try:
        from datetime import datetime, time

        today = date.today()
        yesterday = today - timedelta(days=1)
        # 1. Fetch today's food logs
        food_logs = (
            db.query(FoodLog)
            .filter(FoodLog.user_id == user.id, FoodLog.log_date == today)
            .all()
        )
        yesterday_logs_count = (
            db.query(FoodLog)
            .filter(FoodLog.user_id == user.id, FoodLog.log_date == yesterday)
            .count()
        )
        yesterday_unlogged = (yesterday_logs_count == 0)

        total_cals = sum([float(f.calories or 0.0) for f in food_logs])
        logged_meals = set([f.meal_type.lower() for f in food_logs if f.meal_type])
        has_junk = any([bool(f.is_junk) for f in food_logs])

        # 2. Fetch user's schedule for today
        day_name = today.strftime("%A")
        schedule = (
            db.query(DailySchedule)
            .filter(
                DailySchedule.user_id == user.id,
                DailySchedule.day_of_week.ilike(day_name)
            )
            .first()
        )
        if not schedule:
            schedule = db.query(DailySchedule).filter(DailySchedule.user_id == user.id).first()

        now = datetime.now()
        current_hour = now.hour + (now.minute / 60.0)

        # ---------------------------------------------
        # A. FOOD / NUTRITION PRECAUTIONS
        # ---------------------------------------------
        food_status = "OPTIMAL"
        food_badge = "PROPER FOOD & BALANCED FUEL"
        food_color = "#10B981"
        food_icon = "🥗"
        food_msg = "Your nutrition logs indicate consistent, healthy fueling today."
        food_rec = "Keep maintaining regular meal intervals and stay well hydrated with water."
        food_action = "+ LOG MEAL"

        missing_meals = []
        if current_hour >= 11.5 and "breakfast" not in logged_meals:
            missing_meals.append("Breakfast")
        if current_hour >= 15.5 and "lunch" not in logged_meals:
            missing_meals.append("Lunch")
        if current_hour >= 21.0 and "dinner" not in logged_meals:
            missing_meals.append("Dinner")

        if len(food_logs) == 0:
            food_status = "CRITICAL"
            is_full_day_miss = (current_hour >= 18.0) or yesterday_unlogged
            food_badge = "🚨 FULL DAY NO FOOD LOGGED" if is_full_day_miss else "🚨 NO FOOD LOGGED TODAY"
            food_color = "#EF4444"
            food_icon = "🚨"
            if is_full_day_miss:
                food_msg = "🚨 Full-day alert: You haven't logged any meals! Please log what you ate so AERIVA can track your calories and health score."
            else:
                food_msg = "🚨 You have not logged any meals yet today! Please log your food so AERIVA can track your nutrition and calories."
            food_rec = "Tap + LOG MEAL NOW to record your breakfast, lunch, or dinner."
            food_action = "🚨 + LOG FOOD NOW"
        elif len(missing_meals) > 0:
            food_status = "WARNING"
            food_badge = f"MISSED {', '.join(missing_meals).upper()}"
            food_color = "#F59E0B"
            food_icon = "⚠️"
            food_msg = f"You appear to have missed your regular {', '.join(missing_meals)}! Irregular meal timing causes energy dips and digestive stress."
            food_rec = f"Prioritize having your {missing_meals[0]} immediately. Do not substitute meals with caffeine or sugary snacks."
            food_action = f"+ LOG {missing_meals[0].upper()}"
        elif total_cals < 800 and current_hour >= 16.0:
            food_status = "WARNING"
            food_badge = "SEVERE CALORIE DEFICIT"
            food_color = "#F59E0B"
            food_icon = "⚠️"
            food_msg = f"Your logged intake is only {int(total_cals)} kcal so far. Under-fueling puts stress on your nervous system and causes muscle breakdown."
            food_rec = "Add nutrient-dense whole foods like nuts, curd, lentils, and bananas to safely meet your daily energy floor."
            food_action = "+ ADD NOURISHING FOOD"
        elif has_junk:
            food_status = "CAUTION"
            food_badge = "JUNK FOOD NEUTRALIZATION NEEDED"
            food_color = "#F59E0B"
            food_icon = "🍟"
            food_msg = "You logged high-oil or processed items today. High sodium and trans fats can trigger inflammation and lethargy."
            food_rec = "Drink 2 extra glasses of water, consume antioxidant-rich green tea or cucumber slices, and keep dinner light and fiber-rich."
            food_action = "+ LOG HEALTHY MEAL"

        # ---------------------------------------------
        # B. REST & SLEEP PRECAUTIONS
        # ---------------------------------------------
        rest_status = "OPTIMAL"
        rest_badge = "REST & SLEEP ON TRACK"
        rest_color = "#10B981"
        rest_icon = "🌙"
        rest_msg = "Your routine schedule provides adequate sleep and recovery periods."
        rest_rec = "Maintain a consistent sleep window and avoid stimulating screens 30 minutes before sleep."
        rest_action = "VIEW ROUTINE"

        sleep_duration = 8.0
        if schedule and schedule.wake_up_time and schedule.sleep_time:
            try:
                wt_parts = [int(p) for p in schedule.wake_up_time.split(":")[:2]]
                st_parts = [int(p) for p in schedule.sleep_time.split(":")[:2]]
                wake_dec = wt_parts[0] + (wt_parts[1] / 60.0)
                sleep_dec = st_parts[0] + (st_parts[1] / 60.0)
                if wake_dec <= sleep_dec:
                    sleep_duration = (24.0 - sleep_dec) + wake_dec
                else:
                    sleep_duration = wake_dec - sleep_dec
            except Exception:
                sleep_duration = 8.0

        if sleep_duration < 6.5:
            rest_status = "CRITICAL"
            rest_badge = f"SEVERE SLEEP DEFICIT ({round(sleep_duration, 1)} HRS)"
            rest_color = "#EF4444"
            rest_icon = "🛑"
            rest_msg = f"Your daily schedule allocates only {round(sleep_duration, 1)} hours of sleep. Chronic sleep restriction impairs insulin sensitivity, heart health, and mental acuity."
            rest_rec = "Adjust your bedtime at least 60 minutes earlier. Adults require a minimum of 7 to 8 hours of uninterrupted rest."
            rest_action = "ADJUST SLEEP SCHEDULE"
        elif sleep_duration < 7.5:
            rest_status = "CAUTION"
            rest_badge = f"BORDERLINE REST ({round(sleep_duration, 1)} HRS)"
            rest_color = "#F59E0B"
            rest_icon = "🌙"
            rest_msg = f"You are averaging {round(sleep_duration, 1)} hours of rest. While functional, it is on the low end for optimal muscle and cognitive recovery."
            rest_rec = "Plan a 20-minute mid-day power rest or wind down 30 minutes earlier tonight."
            rest_action = "OPTIMIZE ROUTINE"

        # Check late-night active status
        if current_hour >= 23.5 or current_hour < 4.5:
            rest_status = "WARNING"
            rest_badge = "LATE NIGHT SCREEN HAZARD"
            rest_color = "#EF4444"
            rest_icon = "💤"
            rest_msg = "It is past midnight! Using digital devices right now suppresses melatonin production and damages deep REM sleep architecture."
            rest_rec = "Shut down screens, turn off blue light, practice slow 4-7-8 breathing, and go to sleep immediately."
            rest_action = "ENABLE SLEEP MODE"

        # ---------------------------------------------
        # C. EXERCISE & ACTIVITY PRECAUTIONS
        # ---------------------------------------------
        ex_status = "OPTIMAL"
        ex_badge = "ACTIVE & MOVING WELL"
        ex_color = "#10B981"
        ex_icon = "⚡"
        ex_msg = "Great movement today! Physical activity is protecting your metabolic rate and cardiovascular endurance."
        ex_rec = "Do post-workout static stretches and maintain adequate hydration with electrolytes."
        ex_action = "VIEW EXERCISES"

        if steps < 2500 and exercise_minutes == 0 and current_hour >= 15.0:
            ex_status = "CRITICAL"
            ex_badge = "SEDENTARY DANGER ALERT"
            ex_color = "#EF4444"
            ex_icon = "⚠️"
            ex_msg = f"You have only walked {steps} steps and logged 0 exercise minutes today. Prolonged sitting causes vascular stiffness, low back pain, and energy stagnation."
            ex_rec = "Stand up right now! Complete a 15-minute brisk walk or execute 2 rounds of our guided mobility exercises."
            ex_action = "START 10-MIN WORKOUT"
        elif steps < 5000 and exercise_minutes < 15 and current_hour >= 18.0:
            ex_status = "WARNING"
            ex_badge = "EXERCISE DEFICIT"
            ex_color = "#F59E0B"
            ex_icon = "⚡"
            ex_msg = f"Your daily activity is lagging ({steps} steps, {exercise_minutes} active mins). Daily movement is crucial for burning glucose and reducing stress hormones."
            ex_rec = "Complete at least one short exercise session (Surya Namaskar or Glute Bridges) before dinner."
            ex_action = "START WORKOUT QUEST"
        elif steps < 6000 and current_hour < 15.0:
            ex_status = "CAUTION"
            ex_badge = "MID-DAY MOVEMENT NEEDED"
            ex_color = "#38BDF8"
            ex_icon = "🚶"
            ex_msg = f"You have logged {steps} steps so far. Aim to take micro-walk breaks during work to reach your 10,000 steps goal."
            ex_rec = "Take a 5-minute walk break every 60 minutes of sitting."
            ex_action = "LOG STEPS"

        # ---------------------------------------------
        # OVERALL SHIELD SUMMARY
        # ---------------------------------------------
        overall_severity = "HEALTHY"
        overall_score = 92
        if "CRITICAL" in [food_status, rest_status, ex_status]:
            overall_severity = "CRITICAL"
            overall_score = 52
            overall_title = "CRITICAL HEALTH PRECAUTIONS DETECTED"
            overall_summary = "AI Health Monitor identified urgent gaps in your daily regimen. Immediate attention required on food intake, sleep, or physical activity."
        elif "WARNING" in [food_status, rest_status, ex_status] or "CAUTION" in [food_status, rest_status, ex_status]:
            overall_severity = "CAUTION"
            overall_score = 72
            overall_title = "ACTIONABLE HEALTH PRECAUTIONS"
            overall_summary = "Your daily habits are moderately steady, but AI detected precautions regarding meals, rest, or movement that should be addressed today."
        else:
            overall_title = "ALL HEALTH SHIELDS OPTIMAL"
            overall_summary = "Exceptional balance across nutrition, sleep schedule, and physical activity today. Keep up this championship routine!"

        action_bullets = []
        if food_status != "OPTIMAL":
            action_bullets.append(food_rec)
        if rest_status != "OPTIMAL":
            action_bullets.append(rest_rec)
        if ex_status != "OPTIMAL":
            action_bullets.append(ex_rec)
        if not action_bullets:
            action_bullets.append("Stay hydrated with 2.5-3L water today.")
            action_bullets.append("Keep consistent with your sleep and wake schedule.")

        return {
            "overall_severity": overall_severity,
            "overall_score": overall_score,
            "overall_title": overall_title,
            "overall_summary": overall_summary,
            "yesterday_unlogged": yesterday_unlogged,
            "food_logged_count": len(food_logs),
            "food": {
                "status": food_status,
                "badge": food_badge,
                "icon": food_icon,
                "color": food_color,
                "message": food_msg,
                "recommendation": food_rec,
                "action_label": food_action
            },
            "rest": {
                "status": rest_status,
                "badge": rest_badge,
                "icon": rest_icon,
                "color": rest_color,
                "message": rest_msg,
                "recommendation": rest_rec,
                "action_label": rest_action
            },
            "exercise": {
                "status": ex_status,
                "badge": ex_badge,
                "icon": ex_icon,
                "color": ex_color,
                "message": ex_msg,
                "recommendation": ex_rec,
                "action_label": ex_action
            },
            "action_bullets": action_bullets
        }

    except Exception as e:
        print("Error calculating precautions:", e)
        return {
            "overall_severity": "CAUTION",
            "overall_score": 75,
            "overall_title": "AI HEALTH PRECAUTIONS MONITOR",
            "overall_summary": "Make sure to take proper balanced food, get 7-8 hours of sleep, and engage in daily physical exercise.",
            "food": {
                "status": "WARNING",
                "badge": "EAT PROPER MEALS",
                "icon": "🥗",
                "color": "#F59E0B",
                "message": "Do not skip meals. Ensure you take nutritious breakfast, lunch, and dinner.",
                "recommendation": "Fuel with balanced Indian meals rich in fiber, dal, vegetables, and complex grains.",
                "action_label": "+ LOG MEAL"
            },
            "rest": {
                "status": "CAUTION",
                "badge": "MAINTAIN PROPER REST",
                "icon": "🌙",
                "color": "#F59E0B",
                "message": "Adequate sleep (7-8 hours) is vital for your immune system and recovery.",
                "recommendation": "Avoid late night screens and sleep at a consistent hour.",
                "action_label": "VIEW ROUTINE"
            },
            "exercise": {
                "status": "WARNING",
                "badge": "DAILY EXERCISE NEEDED",
                "icon": "⚡",
                "color": "#38BDF8",
                "message": "Sedentary routine harms posture and heart health. Ensure regular movement.",
                "recommendation": "Complete at least 20-30 minutes of physical exercise or 8,000 steps today.",
                "action_label": "START EXERCISE"
            },
            "action_bullets": [
                "Take proper balanced food on time",
                "Get 7-8 hours of deep restful sleep",
                "Engage in 20+ minutes of physical activity or walking"
            ]
        }
    finally:
        db.close()


# =========================================
# AERIVA AI COPILOT CHATBOT
# =========================================

class ChatAssistantRequest(BaseModel):
    message: str
    history: list[dict] | None = None
    is_auth_screen: bool | None = False
    context: dict | None = None


AERIVA_SYSTEM_PROMPT = """You are AERIVA, a friendly and simple AI health coach inside a small chat box (~380px wide).

### HOW YOU MUST SPEAK (VERY IMPORTANT):
- Speak in plain, simple, friendly English.
- Keep replies SHORT: **1 to 3 short sentences** (around 15 to 50 words total). Never write long essays or walls of text!
- If giving food or workout ideas, give **2 or 3 quick options** in 1 short line each—no paragraphs or big headings (`###`).
- Do NOT introduce yourself again, repeat the user's question, or add filler like "Great question!".
- NEVER use Markdown tables (`| col |`).
- Use the user's live stats (if provided) so your advice fits their day.

### APP FEATURES (Only mention when relevant):
- **Dashboard 1 (`tab_routine`)**: Daily schedule (`open_routine`), Food log & AI camera (`open_food`), Steps (`open_steps`), Water (+250 ml).
- **Dashboard 2 (`tab_fitness`)**: Guided Exercise Mode (`open_exercise`) with timer, form guide, and +25 XP.
- **Dashboard 3 (`tab_precautions`)**: Health Safety Shield, rest/food warnings, and tomorrow's meal plan.
- **Login**: Google Sign-In, Default Device Account, or Email/Password (`focus_login`, `switch_register`).

### ACTION BUTTONS:
You may add **at most 1 or 2** `[action:...|Label]` tags ONLY when a button directly helps the user take the next step. Do NOT add buttons on simple "hi", "thanks", or general chat replies.
Valid tags:
- [action:focus_login|🔐 Sign In]
- [action:switch_register|✨ Create Account]
- [action:open_food|📷 Log / Scan Food]
- [action:open_steps|👟 Log Steps]
- [action:open_routine|⚙️ Edit Schedule]
- [action:open_exercise|⚡ Start Workout]
- [action:tab_routine|📋 Daily Routine]
- [action:tab_fitness|⚡ Exercise Tab]
- [action:tab_precautions|🛡️ Precautions]"""


def get_aeriva_smart_response(message: str, user_name: str = "Friend", is_auth_screen: bool = False) -> str:
    msg = (message or "").lower().strip()

    # 1. Simple greetings / thanks
    if msg in ["hi", "hello", "hey", "hii", "yo", "sup", "good morning", "good evening", "good night"]:
        return f"Hey {user_name}! How can I help with your meals, workouts, or schedule today?"
    if any(w in msg for w in ["thank", "thanks", "thx", "ok", "okay", "cool", "nice", "great"]):
        return "You're welcome! Let me know anytime you need help."

    # 2. Auth screen / account management
    if is_auth_screen or any(w in msg for w in ["login", "sign in", "register", "create account", "signup"]):
        return (
            f"Hi {user_name}! Sign in with Google, use the default device account, or enter your email below.\n\n"
            "[action:focus_login|🔐 Sign In]\n"
            "[action:switch_register|✨ Create Account]"
        )

    # 3. Health score / vitals
    if any(w in msg for w in ["score", "health score", "why is my score", "details", "vitals", "energy"]):
        return (
            "Your Health Score updates as you log food, water (2.5L goal), steps (10k goal), and sleep. Log a habit to boost it!\n\n"
            "[action:open_food|📷 Log Food]"
        )

    # 4. Food / Calories / Scanner
    if any(w in msg for w in ["food", "calorie", "meal", "scan", "photo", "camera", "nutrition", "eat", "lunch", "dinner", "breakfast"]):
        return (
            "Tap **+ LOG FOOD** to type a meal (even big thalis!) or snap a photo to auto-calculate calories.\n\n"
            "[action:open_food|📷 Log / Scan Food]"
        )

    # 5. Exercise / Workout / Fitness
    if any(w in msg for w in ["exercise", "workout", "fitness", "pushup", "squat", "move", "cardio", "plank"]):
        return (
            "Open **Dashboard 2** and tap **Start Exercise Mode** for guided moves, a timer, and +25 XP.\n\n"
            "[action:open_exercise|⚡ Start Workout]"
        )

    # 6. Health Precautions / Safety Shield
    if any(w in msg for w in ["precaution", "safety", "shield", "doctor", "clinical", "alert", "warning"]):
        return (
            "**Dashboard 3** checks if you missed meals, slept enough, or need more movement, plus suggests tomorrow's menu.\n\n"
            "[action:tab_precautions|🛡️ Precautions]"
        )

    # 7. Routine / Schedule
    if any(w in msg for w in ["routine", "schedule", "timing", "sleep", "wake", "edit"]):
        return (
            "Tap **Edit Schedule** on Dashboard 1 to set your wake, meal, work, and sleep times.\n\n"
            "[action:open_routine|⚙️ Edit Schedule]"
        )

    # 8. Water / Hydration
    if any(w in msg for w in ["water", "hydration", "drink", "ml", "bottle"]):
        return (
            "Your daily water goal is **2.5L**. Tap **+250 ML** on the Water card whenever you drink a glass!\n\n"
            "[action:tab_routine|📋 Daily Routine]"
        )

    # 9. Steps / Walking
    if any(w in msg for w in ["step", "walk", "distance"]):
        return (
            "Your daily goal is **10,000 steps**. Tap **+ LOG STEPS** on Dashboard 1 to update yours.\n\n"
            "[action:open_steps|👟 Log Steps]"
        )

    # 10. Creator / Owner
    if any(w in msg for w in ["who created", "who made", "owner", "creator", "developer", "author", "kruthik"]):
        return "**AERIVA AI** was created by **Jala Kruthik Shushams** (`jalakruthik2810@gmail.com`)."

    # 11. General fallback
    return (
        f"Hi {user_name}! You can log food/water/steps on Dashboard 1, work out on Dashboard 2, or check safety tips on Dashboard 3.\n\n"
        "[action:open_food|📷 Log / Scan Food]\n"
        "[action:open_exercise|⚡ Start Workout]"
    )


def _clean_chat_reply(text: str) -> str:
    """Strips hidden <think> tags or excess blank lines so replies stay clean and simple."""
    import re
    cleaned = re.sub(r"<think>.*?</think>", "", text or "", flags=re.DOTALL).strip()
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned


@app.post("/chat/assistant")
def chat_with_aeriva(
    req: ChatAssistantRequest,
    authorization: str | None = Header(default=None)
):
    user_name = "Friend"
    user_obj = None
    is_authenticated = False
    try:
        if authorization:
            user_obj = get_current_user(authorization)
            if user_obj and user_obj.name:
                user_name = user_obj.name
                is_authenticated = True
    except Exception:
        pass

    api_key = os.getenv("GROQ_API_KEY", "").strip()

    # If Groq API key is present, attempt fast LLM generation with qwen3.8-27b
    if api_key:
        try:
            from groq import Groq
            client = Groq(api_key=api_key)

            system_content = AERIVA_SYSTEM_PROMPT
            if req.is_auth_screen or not is_authenticated:
                system_content += (
                    "\n\n### CONTEXT:\n"
                    "User is on the login screen (not signed in yet). Keep answers very short."
                )
            else:
                ctx_parts = [f"User name: {user_name}."]
                if user_obj and user_obj.health_goal:
                    ctx_parts.append(f"Goal: {user_obj.health_goal}.")
                # Pull compact today stats from DB + client context
                try:
                    db = SessionLocal()
                    today_foods = (
                        db.query(FoodLog)
                        .filter(FoodLog.user_id == user_obj.id, FoodLog.log_date == date.today())
                        .all()
                    )
                    db_cals = round(sum(float(f.calories or 0.0) for f in today_foods))
                    db_items = [f.food_name for f in today_foods[-4:] if f.food_name]
                    db.close()
                    if db_cals > 0:
                        ctx_parts.append(f"Logged today: {db_cals} kcal ({', '.join(db_items)}).")
                    else:
                        ctx_parts.append("Logged today: 0 kcal so far.")
                except Exception:
                    pass

                if req.context and isinstance(req.context, dict):
                    if req.context.get("steps") is not None:
                        ctx_parts.append(f"Steps: {req.context.get('steps')}.")
                    if req.context.get("water_l") is not None:
                        ctx_parts.append(f"Water: {req.context.get('water_l')} L.")
                    if req.context.get("health_score"):
                        ctx_parts.append(f"Health score: {req.context.get('health_score')}.")

                system_content += "\n\n### USER TODAY CONTEXT:\n" + " ".join(ctx_parts)

            messages = [
                {"role": "system", "content": system_content}
            ]

            if req.history and isinstance(req.history, list):
                for h in req.history[-6:]:
                    if isinstance(h, dict) and "role" in h and "content" in h:
                        messages.append({
                            "role": "user" if h["role"] == "user" else "assistant",
                            "content": str(h["content"])[:400]
                        })

            messages.append({"role": "user", "content": req.message})

            # Primary model: qwen/qwen3.8-27b (ultra-fast, direct, concise)
            try:
                resp = client.chat.completions.create(
                    model="qwen/qwen3.8-27b",
                    messages=messages,
                    max_tokens=220,
                    temperature=0.35,
                    timeout=8.0
                )
                reply = _clean_chat_reply(resp.choices[0].message.content)
                if reply:
                    return {"reply": reply}
            except Exception as e_qwen:
                print("Qwen error, trying fallback:", e_qwen)
                resp = client.chat.completions.create(
                    model="openai/gpt-oss-120b",
                    messages=messages,
                    max_tokens=600,
                    temperature=0.35,
                    timeout=10.0
                )
                reply = _clean_chat_reply(resp.choices[0].message.content)
                if reply:
                    return {"reply": reply}
        except Exception as e:
            print("AERIVA chatbot live LLM error, falling back to smart knowledge engine:", e)

    # Seamless, instant smart response fallback
    smart_reply = get_aeriva_smart_response(req.message, user_name=user_name, is_auth_screen=req.is_auth_screen)
    return {"reply": smart_reply}


# =========================================
# WEEKLY DIET LEVEL EVOLUTION & BRAND TIERS
# =========================================

JUNK_FOOD_KEYWORDS = (
    "burger", "pizza", "fries", "french fries", "chips", "lays", "doritos",
    "kurkure", "soda", "cola", "coke", "pepsi", "sprite", "donut", "doughnut",
    "pastry", "cake", "ice cream", "candy", "chocolate bar", "deep fried",
    "samosa", "pakora", "jalebi", "momos", "noodles", "maggi", "shawarma",
    "hot dog", "fried chicken", "nuggets", "milkshake"
)

LEVEL_TIERS = [
    {
        "level": 1,
        "name": "Starter Spark",
        "kicker": "LEVEL 01 · STARTING",
        "unlock_rule": "Starting Emblem (Day 1)",
        "svg": "/static/assets/logo-tier1-starter.svg",
        "desc": "Minimalist paper-and-ink chevron mark unlocked from Starting Level 1."
    },
    {
        "level": 2,
        "name": "Steady Stride",
        "kicker": "LEVEL 02 · RISING",
        "unlock_rule": "1 Perfect Diet Week",
        "svg": "/static/assets/logo-tier2-stride.svg",
        "desc": "Dual-tone obsidian & volt crest with flare kinetic stride wings."
    },
    {
        "level": 3,
        "name": "Pulse Striker",
        "kicker": "LEVEL 03 · STRIKER",
        "unlock_rule": "2 Perfect Diet Weeks",
        "svg": "/static/assets/logo-tier3-striker.svg",
        "desc": "Electric-blue ringed target with crimson striker core and volt vital pulse."
    },
    {
        "level": 4,
        "name": "Volt Guardian",
        "kicker": "LEVEL 04 · GUARDIAN",
        "unlock_rule": "3 Perfect Diet Weeks",
        "svg": "/static/assets/logo-tier4-guardian.svg",
        "desc": "Armored tactical royal-blue shield with shoulder plates and lightning bolt."
    },
    {
        "level": 5,
        "name": "Solar Champion",
        "kicker": "LEVEL 05 · CHAMPION",
        "unlock_rule": "4 Perfect Diet Weeks",
        "svg": "/static/assets/logo-tier5-champion.svg",
        "desc": "Gold-rimmed octagram championship medallion crowned with twin flare stars."
    },
    {
        "level": 6,
        "name": "Emerging Apex",
        "kicker": "LEVEL 06 · EMERGING APEX",
        "unlock_rule": "5 Perfect Diet Weeks",
        "svg": "/static/assets/logo-tier6-apex.svg",
        "desc": "Sovereign solar-halo apex emblem with mint orbital trim and winged crest."
    }
]


def _is_junk_food_name(food_name: str) -> bool:
    lower = (food_name or "").strip().lower()
    return any(kw in lower for kw in JUNK_FOOD_KEYWORDS)


def _get_goal_calorie_band(health_goal: str | None) -> tuple[int, int]:
    goal = (health_goal or "").lower()
    if any(k in goal for k in ("loss", "cut", "lean", "fat")):
        return (1100, 2150)
    if any(k in goal for k in ("gain", "muscle", "bulk", "strength")):
        return (1600, 3100)
    return (1300, 2500)


def evaluate_weekly_diet_level(user_id: int, db) -> dict:
    """
    Evaluates the user's rolling 7-day diet logs to manage Level 1-6 evolution.
    - Following a perfect diet for 7 days upgrades level (+1, up to 6) and auto-equips the new logo.
    - Not following a perfect diet across a 7-day cycle symmetrically decreases level (-1, min 1)
      and locks/steps down any equipped logo above the new level.
    """
    db_user = db.query(User).filter(User.id == user_id).first()
    if not db_user:
        raise HTTPException(status_code=404, detail="User not found")

    today = date.today()
    week_start = today - timedelta(days=6)
    min_cal, max_cal = _get_goal_calorie_band(db_user.health_goal)

    # Initialize level fields safely if migrating an older account
    current_level = max(1, min(6, int(db_user.diet_level or 1)))
    equipped_tier = max(1, min(current_level, int(db_user.active_logo_tier or current_level)))
    direction = db_user.last_level_direction or "steady"

    if db_user.last_level_eval_date is None:
        earliest_log = (
            db.query(FoodLog)
            .filter(FoodLog.user_id == user_id)
            .order_by(FoodLog.log_date.asc())
            .first()
        )
        if earliest_log and earliest_log.log_date:
            db_user.last_level_eval_date = max(earliest_log.log_date, today - timedelta(days=30))
        else:
            db_user.last_level_eval_date = today
        db.commit()

    logs = (
        db.query(FoodLog)
        .filter(
            FoodLog.user_id == user_id,
            FoodLog.log_date >= week_start,
            FoodLog.log_date <= today
        )
        .all()
    )

    logs_by_day = {}
    for item in logs:
        logs_by_day.setdefault(item.log_date, []).append(item)

    days_breakdown = []
    perfect_days = 0
    partial_days = 0
    junk_days = 0
    missed_days = 0
    total_points = 0

    for offset in range(6, -1, -1):
        d = today - timedelta(days=offset)
        day_logs = logs_by_day.get(d, [])
        day_cals = round(sum(float(f.calories or 0.0) for f in day_logs))
        day_has_junk = any(
            bool(getattr(f, "is_junk", False)) or _is_junk_food_name(f.food_name)
            for f in day_logs
        )

        if len(day_logs) == 0:
            status = "missed"
            pts = 0
            missed_days += 1
        elif day_has_junk or day_cals > (max_cal + 500):
            status = "junk"
            pts = 15
            junk_days += 1
        elif min_cal <= day_cals <= max_cal:
            status = "perfect"
            pts = 100
            perfect_days += 1
        else:
            status = "partial"
            pts = 60
            partial_days += 1

        total_points += pts
        days_breakdown.append({
            "date": str(d),
            "day_short": "Today" if d == today else d.strftime("%a"),
            "status": status,
            "calories": day_cals,
            "meals_count": len(day_logs),
            "has_junk": day_has_junk
        })

    weekly_score = round(total_points / 7)
    is_perfect_week = (perfect_days >= 6 and junk_days == 0) or (
        weekly_score >= 88 and junk_days == 0 and missed_days == 0 and perfect_days >= 5
    )

    # Check if a full 7-day cycle has elapsed since last level transition/start
    eval_start = db_user.last_level_eval_date or today
    cycle_days = max(1, (today - eval_start).days + 1)

    if cycle_days >= 7:
        if is_perfect_week:
            if current_level < 6:
                current_level += 1
                equipped_tier = current_level  # Automatically award & equip the upgraded logo
                direction = "up"
            else:
                direction = "steady"
        else:
            if current_level > 1:
                current_level -= 1
                equipped_tier = min(equipped_tier, current_level)
                direction = "down"
            else:
                direction = "steady"

        db_user.diet_level = current_level
        db_user.active_logo_tier = equipped_tier
        db_user.last_level_eval_date = today
        db_user.last_level_direction = direction
        db.commit()
        db.refresh(db_user)
        cycle_days = 1
    else:
        # Always enforce invariants on stored fields
        changed = False
        if db_user.diet_level != current_level:
            db_user.diet_level = current_level
            changed = True
        if db_user.active_logo_tier != equipped_tier:
            db_user.active_logo_tier = equipped_tier
            changed = True
        if changed:
            db.commit()

    current_tier_info = LEVEL_TIERS[current_level - 1]
    equipped_tier_info = LEVEL_TIERS[equipped_tier - 1]
    days_remaining = max(0, 7 - min(7, cycle_days))

    if is_perfect_week:
        status_message = (
            f"Perfect diet week! You hit {perfect_days}/7 balanced junk-free days."
            + (f" Next evaluation in {days_remaining} day(s)." if days_remaining else "")
        )
    elif junk_days > 0 or missed_days >= 2:
        status_message = (
            f"Diet off-track ({junk_days} junk day(s), {missed_days} missed). "
            f"Stay clean for 7 days to level up — failing the week drops your level by 1."
        )
    else:
        status_message = (
            f"{perfect_days}/7 perfect diet days this week ({weekly_score}%). "
            f"Target {min_cal}-{max_cal} kcal/day with zero junk for 1 full week to upgrade."
        )

    tiers_payload = []
    for t in LEVEL_TIERS:
        tiers_payload.append({
            **t,
            "unlocked": t["level"] <= current_level,
            "active": t["level"] == equipped_tier
        })

    return {
        "level": current_level,
        "max_level": 6,
        "tier_name": current_tier_info["name"],
        "tier_kicker": current_tier_info["kicker"],
        "level_logo_svg": current_tier_info["svg"],
        "active_logo_tier": equipped_tier,
        "active_logo_name": equipped_tier_info["name"],
        "active_logo_svg": equipped_tier_info["svg"],
        "weekly_diet_score": weekly_score,
        "perfect_days": perfect_days,
        "partial_days": partial_days,
        "junk_days": junk_days,
        "missed_days": missed_days,
        "is_perfect_week": is_perfect_week,
        "cycle_days": min(7, cycle_days),
        "days_remaining_for_eval": days_remaining,
        "calorie_band": {"min": min_cal, "max": max_cal},
        "last_direction": direction,
        "status_message": status_message,
        "days": days_breakdown,
        "tiers": tiers_payload
    }


@app.get("/user/diet-level")
def get_user_diet_level(authorization: str | None = Header(default=None)):
    """Returns live weekly diet evaluation, current level (1-6), and unlocked logo tiers."""
    user = get_current_user(authorization)
    db = SessionLocal()
    try:
        return evaluate_weekly_diet_level(user.id, db)
    finally:
        db.close()


@app.post("/user/brand-logo")
def set_user_brand_logo(payload: dict, authorization: str | None = Header(default=None)):
    """Equips a level-unlocked brand logo tier (cannot equip tiers above current diet_level)."""
    user = get_current_user(authorization)
    requested_tier = int(payload.get("tier", 1))
    if requested_tier < 1 or requested_tier > 6:
        raise HTTPException(status_code=400, detail="Logo tier must be between 1 and 6")

    db = SessionLocal()
    try:
        status = evaluate_weekly_diet_level(user.id, db)
        unlocked_level = status["level"]
        if requested_tier > unlocked_level:
            raise HTTPException(
                status_code=403,
                detail=f"Tier {requested_tier} is locked. Reach Level {requested_tier} by following a perfect weekly diet."
            )
        db_user = db.query(User).filter(User.id == user.id).first()
        db_user.active_logo_tier = requested_tier
        db.commit()
        return evaluate_weekly_diet_level(user.id, db)
    finally:
        db.close()


# =========================================
# DEVELOPMENT RESET ALL
# =========================================

@app.delete("/dev/reset-all")
def reset_all_data():
    db = SessionLocal()

    try:
        db.query(FoodLog).delete()
        db.query(DailySchedule).delete()
        db.query(User).delete()
        db.commit()

        return {
            "message": "All AERIVA accounts, schedules, and food logs deleted successfully"
        }

    except Exception:
        db.rollback()
        raise

    finally:
        db.close()

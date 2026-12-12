from datetime import datetime, timedelta, timezone
import jwt
from app.core.config import settings
def create_access_token(subject: str):
    exp=datetime.now(timezone.utc)+timedelta(minutes=settings.access_token_expire_minutes)
    return jwt.encode({"sub":subject,"exp":exp},settings.jwt_secret_key,algorithm=settings.jwt_algorithm)
def decode_token(token: str): return jwt.decode(token,settings.jwt_secret_key,algorithms=[settings.jwt_algorithm])

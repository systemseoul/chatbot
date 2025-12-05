from pydantic_settings import BaseSettings
from typing import List

class Settings(BaseSettings):
    APP_NAME: str = "Sports Matching Chatbot"
    ENV: str = "dev"
    DATABASE_URL: str = "sqlite:///./chatbot.db"

    ALLOWED_HOSTS: str = "http://localhost:8000"

    OPENAI_API_KEY: str = ""
    OPENAI_MODEL: str = "gpt-4o-mini"
    KAKAO_REST_API_KEY: str = ""

    # Server-to-Server Auth
    INTERNAL_API_SECRET: str = "change-me-in-production"

    # JWT Settings
    SECRET_KEY: str = "your-super-secret-key-for-jwt-change-this-in-production"
    ALGORITHM: str = "HS256"

    class Config:
        env_file = ".env"
        env_file_encoding = "utf-8"

settings = Settings()

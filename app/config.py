from __future__ import annotations

from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    user_a_name: str = "Användare A"
    user_b_name: str = "Användare B"
    database_url: str = "sqlite:///./data/economy.db"
    app_title: str = "Hushållsekonomi"
    currency: str = "kr"

    def account_labels(self) -> dict[str, str]:
        return {
            "shared": "Gemensamt konto",
            "user_a": self.user_a_name,
            "user_b": self.user_b_name,
        }

    def split_labels(self) -> dict[str, str]:
        return {
            "50/50": "50/50 (Gemensamt)",
            "100_a": f"100% {self.user_a_name}",
            "100_b": f"100% {self.user_b_name}",
        }

    def user_labels(self) -> dict[str, str]:
        return {
            "user_a": self.user_a_name,
            "user_b": self.user_b_name,
        }


@lru_cache
def get_settings() -> Settings:
    return Settings()

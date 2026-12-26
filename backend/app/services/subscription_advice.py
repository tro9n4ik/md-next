"""Публичные рекомендации администратора на странице подписки."""
from pydantic import BaseModel, Field, HttpUrl, ValidationError, field_validator


class AdviceLink(BaseModel):
    label: str = Field(min_length=1, max_length=48)
    url: HttpUrl

    @field_validator("label")
    @classmethod
    def clean_label(cls, value):
        if not value.strip():
            raise ValueError("Введите название ссылки")
        return value.strip()

    @field_validator("url")
    @classmethod
    def secure_link(cls, value):
        if value.scheme != "https" or value.username or value.password:
            raise ValueError("Используйте HTTPS без логина и пароля")
        return value


class SubscriptionAdvice(BaseModel):
    text: str = Field(default="", max_length=500)
    links: list[AdviceLink] = Field(default_factory=list, max_length=3)

    @classmethod
    def load(cls, raw):
        try:
            return cls.model_validate_json(raw) if raw else cls()
        except ValidationError:
            return cls()

import pytest

from app.core.config import Settings


@pytest.mark.parametrize(
    "overrides",
    [
        {"JWT_SECRET": "dev-secret-change-me"},
        {"JWT_SECRET": "short"},
        {"COOKIE_SECURE": False},
        {"ALLOWED_ORIGINS": "http://localhost:3000"},
        {"DATABASE_URL": "postgresql://xray:password@db/xray"},
        {"JWT_ALG": "none"},
    ],
)
def test_production_rejects_insecure_runtime_settings(overrides):
    values = {
        "ENV": "production",
        "JWT_SECRET": "a" * 32,
        "COOKIE_SECURE": True,
        "ALLOWED_ORIGINS": "https://app.example.com",
        "DATABASE_URL": "postgresql://xray_app:password@db/xray",
    }
    values.update(overrides)
    settings = Settings(_env_file=None, **values)
    with pytest.raises(RuntimeError):
        settings.validate_runtime()


def test_development_allows_local_defaults():
    Settings(_env_file=None).validate_runtime()

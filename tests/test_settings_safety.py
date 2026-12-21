"""Production must never run on the development settings."""

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def start_django(settings_module, **env):
    """Import settings and set Django up in a fresh interpreter; return the process result."""
    environment = {
        key: value
        for key, value in os.environ.items()
        if key not in ("DEBUG", "DJANGO_SETTINGS_MODULE")
    }
    environment.update(
        {
            "DJANGO_SETTINGS_MODULE": settings_module,
            "SECRET_KEY": "test-only",
            "ADMIN_URL": "private-admin/",
            "ALLOWED_HOSTS": "example.com",
            **env,
        }
    )
    return subprocess.run(  # noqa: S603
        [sys.executable, "-c", "import django; django.setup()"],
        cwd=ROOT,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )


def test_dev_settings_refuse_to_start_with_debug_off():
    result = start_django("config.settings.dev", DEBUG="False")
    assert result.returncode != 0
    assert "config.settings.prod" in result.stderr


def test_dev_settings_start_with_debug_on():
    assert start_django("config.settings.dev").returncode == 0
    assert start_django("config.settings.dev", DEBUG="True").returncode == 0


def test_prod_settings_start():
    assert start_django("config.settings.prod").returncode == 0


def env_example():
    lines = (ROOT / ".env.example").read_text().splitlines()
    return dict(line.split("=", 1) for line in lines if line and not line.startswith("#"))


def test_env_example_uses_production_settings():
    values = env_example()
    assert values["DJANGO_SETTINGS_MODULE"] == "config.settings.prod"
    assert values["DEBUG"] == "False"
    text = (ROOT / ".env.example").read_text()
    assert "config.settings.dev" in text


def test_production_compose_runs_gunicorn_with_production_requirements():
    compose = (ROOT / "docker-compose.prod.yml").read_text()
    assert "gunicorn config.wsgi:application" in compose
    assert "runserver" not in compose
    assert "REQUIREMENTS: requirements.txt" in compose
    assert "requirements-dev" not in compose
    assert ".:/app" not in compose
    assert "DJANGO_SETTINGS_MODULE: config.settings.prod" in compose
    for service in ("web:", "worker:", "beat:", "db:", "redis:"):
        assert service in compose


def test_dockerfile_installs_the_requirements_it_is_given():
    dockerfile = (ROOT / "Dockerfile").read_text()
    assert "ARG REQUIREMENTS=requirements-dev.txt" in dockerfile
    assert 'pip install --no-cache-dir -r "$REQUIREMENTS"' in dockerfile


def env_file_keys(name):
    lines = (ROOT / name).read_text().splitlines()
    return {line.split("=", 1)[0] for line in lines if "=" in line and not line.startswith("#")}


def test_production_env_example_lists_every_setting():
    production = env_file_keys(".env.production.example")
    missing = env_file_keys(".env.example") - production
    assert not missing, f"Add to .env.production.example: {sorted(missing)}"
    for key in ("DOMAIN", "SITE_URL", "SECURE_COOKIES", "BACKUP_RCLONE_REMOTE"):
        assert key in production


def test_production_env_example_values():
    lines = (ROOT / ".env.production.example").read_text().splitlines()
    values = dict(line.split("=", 1) for line in lines if "=" in line and not line.startswith("#"))
    assert values["DJANGO_SETTINGS_MODULE"] == "config.settings.prod"
    assert values["DEBUG"] == "False"
    assert values["BUSINESS_NAME"] == '"Atglace Event Rental LLC"'
    assert values["CLIENT_IP_HEADER"] == "CF-Connecting-IP"
    assert "change-me" in values["SECRET_KEY"]


def test_prod_settings_keep_cookies_secure_by_default():
    check = (
        "import django; django.setup(); from django.conf import settings; "
        "print(settings.SESSION_COOKIE_SECURE, settings.CSRF_COOKIE_SECURE)"
    )
    environment = {
        key: value
        for key, value in os.environ.items()
        if key not in ("DEBUG", "DJANGO_SETTINGS_MODULE", "SECURE_COOKIES")
    }
    environment.update(
        {
            "DJANGO_SETTINGS_MODULE": "config.settings.prod",
            "SECRET_KEY": "test-only",
            "ADMIN_URL": "private-admin/",
            "ALLOWED_HOSTS": "example.com",
        }
    )

    def run(**env):
        return subprocess.run(  # noqa: S603
            [sys.executable, "-c", check],
            cwd=ROOT,
            env={**environment, **env},
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()

    assert run() == "True True"
    assert run(SECURE_COOKIES="False") == "False False"

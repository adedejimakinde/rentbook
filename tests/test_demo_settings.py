"""The Codespaces demo: CSRF origins set by scripts/demo.sh, and .env.example without "$"."""

import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_demo_script_trusts_the_forwarded_https_origins():
    script = (ROOT / "scripts/demo.sh").read_text()
    assert 'set_env DEV_CSRF_ORIGINS "https://localhost:8000,https://*.app.github.dev"' in script


def test_env_example_has_no_unescaped_dollar_in_any_value():
    for line in (ROOT / ".env.example").read_text().splitlines():
        if line.startswith("#") or "=" not in line:
            continue
        value = line.split("=", 1)[1]
        assert not re.search(r"(?<!\$)\$(?!\$)", value), line


def cashapp_tag(value):
    environment = {
        key: item for key, item in os.environ.items() if key not in ("CASHAPP_TAG", "DEBUG")
    }
    environment.update(
        {
            "DJANGO_SETTINGS_MODULE": "config.settings.base",
            "SECRET_KEY": "test-only",
            "CASHAPP_TAG": value,
        }
    )
    code = (
        "import django; django.setup(); "
        "from django.conf import settings; print(settings.CASHAPP_TAG)"
    )
    result = subprocess.run(  # noqa: S603
        [sys.executable, "-c", code],
        cwd=ROOT,
        env=environment,
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout.strip()


def test_cash_app_tag_gets_its_dollar_sign_whichever_way_it_is_written():
    assert cashapp_tag("AtglaceEvents") == "$AtglaceEvents"
    assert cashapp_tag("$AtglaceEvents") == "$AtglaceEvents"
    assert cashapp_tag("") == ""

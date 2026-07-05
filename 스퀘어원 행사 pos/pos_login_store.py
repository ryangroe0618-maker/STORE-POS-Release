# -*- coding: utf-8 -*-

from __future__ import annotations

import json

from pos_config import POS_LOGIN_CACHE_PATH


def load_saved_login() -> dict[str, str]:
    if not POS_LOGIN_CACHE_PATH.exists():
        return {}
    try:
        data = json.loads(POS_LOGIN_CACHE_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {
        "login_id": str(data.get("login_id", "")),
        "password": str(data.get("password", "")),
    }


def save_login(login_id: str, password: str) -> None:
    POS_LOGIN_CACHE_PATH.write_text(
        json.dumps(
            {"login_id": login_id, "password": password},
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )


def clear_saved_login() -> None:
    try:
        POS_LOGIN_CACHE_PATH.unlink()
    except FileNotFoundError:
        pass
    except OSError:
        pass

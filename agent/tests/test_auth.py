import base64
import json

import pytest
from auth import MissingTokenError, extract_bearer, sub_from_token


def test_extract_bearer_case_insensitive():
    assert extract_bearer({"authorization": "Bearer abc.def.ghi"}) == "abc.def.ghi"
    assert extract_bearer({"Authorization": "bearer xyz"}) == "xyz"


def test_extract_bearer_missing():
    with pytest.raises(MissingTokenError):
        extract_bearer({"x-other": "1"})
    with pytest.raises(MissingTokenError):
        extract_bearer(None)


def _jwt(payload: dict) -> str:
    seg = base64.urlsafe_b64encode(json.dumps(payload).encode()).decode().rstrip("=")
    return f"h.{seg}.s"


def test_sub_from_token():
    assert sub_from_token(_jwt({"sub": "user-1"})) == "user-1"
    assert sub_from_token("garbage") == "unknown"

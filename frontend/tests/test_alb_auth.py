import base64
import json

import pytest
from alb_auth import NotAuthenticated, get_user


def _jwt(payload, keep_padding=False):
    seg = base64.urlsafe_b64encode(json.dumps(payload).encode()).decode()
    return f"e30.{seg if keep_padding else seg.rstrip('=')}.sig"


def test_get_user_with_email_from_alb_claims():
    tok = _jwt({"sub": "abc-123"})
    # ALB の x-amzn-oidc-data はパディング付き
    claims = _jwt({"sub": "abc-123", "email": "user-a@example.com", "pad": "x"}, keep_padding=True)
    u = get_user({"X-Amzn-Oidc-Accesstoken": tok, "X-Amzn-Oidc-Data": claims})
    assert (u.token, u.sub, u.email) == (tok, "abc-123", "user-a@example.com")


def test_get_user_without_claims_header_has_no_email():
    u = get_user({"x-amzn-oidc-accesstoken": _jwt({"sub": "abc"})})
    assert u.sub == "abc" and u.email is None


def test_missing_access_token():
    with pytest.raises(NotAuthenticated):
        get_user({})

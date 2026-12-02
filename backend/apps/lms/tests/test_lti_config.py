"""LTI platform registration config document + management command."""

import io
import json
from urllib.parse import urlparse

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import override_settings
from django.urls import reverse

from apps.lms import lti_config

BASE = "https://cornmark.example.com"


def test_canvas_config_endpoints() -> None:
    config = lti_config.canvas_config(BASE)
    launch = f"{BASE}{reverse('lti-launch')}"
    assert config["oidc_initiation_url"] == f"{BASE}{reverse('lti-login')}"
    assert config["target_link_uri"] == launch
    assert config["redirect_uris"] == [launch]
    assert config["public_jwk_url"] == f"{BASE}{reverse('lti-jwks')}"


def test_canvas_config_scopes_and_extension() -> None:
    config = lti_config.canvas_config(BASE)
    scopes = config["scopes"]
    assert "https://purl.imsglobal.org/spec/lti-ags/scope/lineitem" in scopes
    assert "https://purl.imsglobal.org/spec/lti-ags/scope/score" in scopes
    assert "https://purl.imsglobal.org/spec/lti-nrps/scope/contextmembership.readonly" in scopes
    (extension,) = config["extensions"]
    assert extension["platform"] == "canvas.instructure.com"
    assert extension["domain"] == urlparse(BASE).hostname
    assert extension["privacy_level"] == "public"


def test_canvas_config_placements() -> None:
    config = lti_config.canvas_config(BASE)
    launch = f"{BASE}{reverse('lti-launch')}"
    (extension,) = config["extensions"]
    placements = {p["placement"]: p for p in extension["settings"]["placements"]}
    assert placements["assignment_selection"]["message_type"] == "LtiDeepLinkingRequest"
    assert placements["course_navigation"]["message_type"] == "LtiResourceLinkRequest"
    for placement in placements.values():
        assert placement["target_link_uri"] == launch


def test_normalize_base_url() -> None:
    assert lti_config.normalize_base_url("https://CornMark.Example.com/path/") == BASE
    assert lti_config.normalize_base_url("https://cornmark.example.com:8443/") == (
        "https://cornmark.example.com:8443"
    )
    with pytest.raises(ValueError):
        lti_config.normalize_base_url("http://cornmark.example.com")
    with pytest.raises(ValueError):
        lti_config.normalize_base_url("not-a-url")


def test_command_prints_json() -> None:
    out = io.StringIO()
    err = io.StringIO()
    with override_settings(LTI_TOOL_PRIVATE_KEY="pem"):
        call_command("lti_platform_config", base_url=f"{BASE}/ignored/path", stdout=out, stderr=err)
    config = json.loads(out.getvalue())
    assert config["public_jwk_url"] == f"{BASE}{reverse('lti-jwks')}"
    assert err.getvalue() == ""


def test_command_uses_issuer_setting() -> None:
    out = io.StringIO()
    with override_settings(LTI_TOOL_ISSUER=BASE, LTI_TOOL_PRIVATE_KEY="pem"):
        call_command("lti_platform_config", stdout=out)
    assert json.loads(out.getvalue())["target_link_uri"].startswith(BASE)


def test_command_requires_base_url() -> None:
    with override_settings(LTI_TOOL_ISSUER=""), pytest.raises(CommandError):
        call_command("lti_platform_config")


def test_command_warns_without_tool_key() -> None:
    out = io.StringIO()
    err = io.StringIO()
    with override_settings(LTI_TOOL_PRIVATE_KEY="", LTI_TOOL_ISSUER=BASE):
        call_command("lti_platform_config", stdout=out, stderr=err)
    assert "CORNMARK_LTI_TOOL_PRIVATE_KEY" in err.getvalue()

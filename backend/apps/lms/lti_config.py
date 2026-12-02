"""Platform-facing LTI 1.3 tool registration documents.

CornMark is an LTI *tool*: platforms register it by pasting a JSON
configuration (Canvas Admin → Developer Keys → + Key → LTI Key →
"Paste JSON"). The document carries CornMark's public endpoints plus
the scopes and placements the tool supports; platform-assigned values
(issuer, client id, deployment id) are filled in by the platform at
registration time and live on the ``LtiDeployment`` row created
afterwards — they are deliberately not part of this document.
"""

import json
from typing import Any
from urllib.parse import urlparse

from django.urls import reverse

from apps.lms import lti

AGS_SCOPE_SCORE = "https://purl.imsglobal.org/spec/lti-ags/scope/score"
AGS_SCOPE_RESULT_READONLY = "https://purl.imsglobal.org/spec/lti-ags/scope/result.readonly"


def normalize_base_url(base_url: str) -> str:
    """Reduce a public base URL to its https origin (no path/trailing slash)."""
    parsed = urlparse(base_url.strip())
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or not host:
        raise ValueError("LTI tool base URL must be an https URL with a host.")
    port = f":{parsed.port}" if parsed.port else ""
    return f"https://{host}{port}"


def _endpoint(name: str, base_url: str) -> str:
    return f"{base_url}{reverse(name)}"


def canvas_config(
    base_url: str, *, title: str = "CornMark", text: str = "CornMark"
) -> dict[str, Any]:
    """Canvas Developer Key "Paste JSON" document for this deployment.

    Placements: ``assignment_selection`` issues an
    ``LtiDeepLinkingRequest`` (course linking, setup-doc step 4) and
    ``course_navigation`` issues an ordinary ``LtiResourceLinkRequest``
    launch into an already-linked course.
    """
    launch_url = _endpoint("lti-launch", base_url)
    placement = {
        "text": text,
        "target_link_uri": launch_url,
        "windowTarget": "_blank",
    }
    return {
        "title": title,
        "description": "CornMark exam grading and course tool (LTI 1.3 Advantage).",
        "oidc_initiation_url": _endpoint("lti-login", base_url),
        "target_link_uri": launch_url,
        "redirect_uris": [launch_url],
        "public_jwk_url": _endpoint("lti-jwks", base_url),
        "scopes": [
            lti.AGS_SCOPE_LINEITEM,
            lti.AGS_SCOPE_LINEITEM_READONLY,
            AGS_SCOPE_SCORE,
            AGS_SCOPE_RESULT_READONLY,
            lti.NRPS_SCOPE,
        ],
        "extensions": [
            {
                "platform": "canvas.instructure.com",
                "domain": urlparse(base_url).hostname or "",
                "tool_id": "cornmark",
                "privacy_level": "public",
                "settings": {
                    "text": text,
                    "placements": [
                        {
                            "placement": "assignment_selection",
                            "message_type": "LtiDeepLinkingRequest",
                            **placement,
                        },
                        {
                            "placement": "course_navigation",
                            "message_type": "LtiResourceLinkRequest",
                            **placement,
                        },
                    ],
                },
            }
        ],
    }


def dumps(config: dict[str, Any]) -> str:
    return json.dumps(config, indent=2)

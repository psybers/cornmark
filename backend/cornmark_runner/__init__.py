"""Pure-Python building blocks for the isolated code runner (P16-01).

This package is shared by three consumers and must stay dependency-free
(stdlib only) so it can be baked into both the runner service image and
the student sandbox image:

- ``cornmark_runner.server``/``service``/``dockerapi``/``proxy`` — the
  runner control-plane service (adds ``httpx`` at the service layer).
- ``cornmark_runner.harness`` — the in-sandbox executor copied into the
  sandbox image; it never sees expected outputs or matchers.
- ``apps.runner`` (Django) — the application-side contract client.

Nothing in this package imports Django, the database, the broker, or any
application credential.
"""

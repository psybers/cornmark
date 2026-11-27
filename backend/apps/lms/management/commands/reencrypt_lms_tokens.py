"""Re-encrypt stored secrets under the current key.

Covers LMS provider tokens (``LmsConnection.credentials_encrypted``) and
course join invite codes (``CourseInvite.token_encrypted``, ADR 0059) —
both are Fernet ciphertexts under ``CORNMARK_LMS_TOKEN_KEY``.

Key rotation procedure (see apps/lms/crypto.py and DEVELOPMENT.md):

1. Generate a new Fernet key and set ``CORNMARK_LMS_TOKEN_KEY`` to
   ``<new-key>,<old-key>`` (new key first) and deploy.
2. Run ``manage.py reencrypt_lms_tokens`` — every row whose ciphertext
   decrypts under any configured key is rewritten under the newest key.
   Connections also get their ``key_version`` rewrite counter
   incremented (operational metadata, not a decryption input).
3. Once the command reports no remaining old-key rows, set
   ``CORNMARK_LMS_TOKEN_KEY`` to ``<new-key>`` alone and deploy again.

The application stays live during rotation, so each rewrite is a
conditional update: it only lands if the stored ciphertext is still the
one that was decrypted. A credential update committed concurrently is
preserved (reported as "changed"), never overwritten with stale key
material.

Tokens/codes are never printed; the command reports counts only.
"""

from django.core.management.base import BaseCommand, CommandError
from django.db.models import F

from apps.courses.models import CourseInvite
from apps.lms import crypto
from apps.lms.crypto import LMSCredentialError
from apps.lms.models import LmsConnection


class Command(BaseCommand):
    help = (
        "Re-encrypt LMS provider tokens and course invite codes under the "
        "current CORNMARK_LMS_TOKEN_KEY."
    )

    def handle(self, *args: object, **options: object) -> None:
        try:
            crypto.encrypt_token("")  # probe: key configured and valid
        except LMSCredentialError as exc:
            raise CommandError(str(exc)) from exc

        rewritten = 0
        changed = 0
        failed = 0
        for connection in LmsConnection.objects.exclude(credentials_encrypted=""):
            try:
                plaintext = crypto.decrypt_token(connection.credentials_encrypted)
            except LMSCredentialError:
                failed += 1
                self.stderr.write(
                    f"LmsConnection {connection.pk}: ciphertext could not be "
                    "decrypted with the configured keys; left unchanged."
                )
                continue
            new_ciphertext = crypto.encrypt_token(plaintext)
            # Conditional update: only rewrite if the row still holds the
            # ciphertext we decrypted — a concurrent credential update
            # (owner reconnect/PATCH) must win over the rotation.
            updated = LmsConnection.objects.filter(
                pk=connection.pk,
                credentials_encrypted=connection.credentials_encrypted,
            ).update(
                credentials_encrypted=new_ciphertext,
                key_version=F("key_version") + 1,
            )
            if updated == 0:
                changed += 1
                self.stderr.write(
                    f"LmsConnection {connection.pk}: credential changed during "
                    "rotation; concurrent update preserved."
                )
                continue
            rewritten += 1

        for invite in CourseInvite.objects.all().iterator():
            if not invite.token_encrypted:
                continue
            try:
                plaintext = crypto.decrypt_token(invite.token_encrypted)
            except LMSCredentialError:
                failed += 1
                self.stderr.write(
                    f"CourseInvite {invite.pk}: ciphertext could not be "
                    "decrypted with the configured keys; left unchanged."
                )
                continue
            new_ciphertext = crypto.encrypt_token(plaintext)
            # Same conditional update: a concurrent rotate must win.
            updated = CourseInvite.objects.filter(
                pk=invite.pk,
                token_encrypted=invite.token_encrypted,
            ).update(token_encrypted=new_ciphertext)
            if updated == 0:
                changed += 1
                self.stderr.write(
                    f"CourseInvite {invite.pk}: code changed during rotation; "
                    "concurrent update preserved."
                )
                continue
            rewritten += 1

        self.stdout.write(
            f"Re-encrypted {rewritten} stored secret(s); "
            f"{changed} changed concurrently and were preserved; "
            f"{failed} could not be decrypted and were left unchanged."
        )
        if failed:
            raise CommandError(
                f"{failed} secret(s) could not be decrypted; restore the previous "
                "CORNMARK_LMS_TOKEN_KEY before removing it."
            )

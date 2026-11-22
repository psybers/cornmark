"""Re-encrypt stored LMS provider tokens under the current key.

Key rotation procedure (see apps/lms/crypto.py and DEVELOPMENT.md):

1. Generate a new Fernet key and set ``GRADELY_LMS_TOKEN_KEY`` to
   ``<new-key>,<old-key>`` (new key first) and deploy.
2. Run ``manage.py reencrypt_lms_tokens`` — every connection whose
   ciphertext decrypts under any configured key is rewritten under the
   newest key and its ``key_version`` is incremented.
3. Once the command reports no remaining old-key rows, set
   ``GRADELY_LMS_TOKEN_KEY`` to ``<new-key>`` alone and deploy again.

Tokens are never printed; the command reports counts only.
"""

from django.core.management.base import BaseCommand, CommandError

from apps.lms import crypto
from apps.lms.crypto import LMSCredentialError
from apps.lms.models import LmsConnection


class Command(BaseCommand):
    help = "Re-encrypt LMS provider tokens under the current GRADELY_LMS_TOKEN_KEY."

    def handle(self, *args: object, **options: object) -> None:
        try:
            crypto.encrypt_token("")  # probe: key configured and valid
        except LMSCredentialError as exc:
            raise CommandError(str(exc)) from exc

        rewritten = 0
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
            connection.credentials_encrypted = crypto.encrypt_token(plaintext)
            connection.key_version += 1
            connection.save(update_fields=["credentials_encrypted", "key_version"])
            rewritten += 1

        self.stdout.write(
            f"Re-encrypted {rewritten} LMS connection token(s); "
            f"{failed} could not be decrypted and were left unchanged."
        )
        if failed:
            raise CommandError(
                f"{failed} token(s) could not be decrypted; restore the previous "
                "GRADELY_LMS_TOKEN_KEY before removing it."
            )

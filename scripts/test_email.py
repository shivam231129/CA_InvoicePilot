"""Send a test email to yourself, to check EMAIL_ADDRESS and EMAIL_APP_PASSWORD in .env.

    backend\\.venv\\Scripts\\python scripts\\test_email.py
"""

import smtplib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app.core.config import get_settings  # noqa: E402
from app.services import mailer  # noqa: E402


def main() -> None:
    settings = get_settings()
    if not settings.email_ready:
        sys.exit("Add EMAIL_ADDRESS and EMAIL_APP_PASSWORD to .env first, and save the file")
    try:
        mailer.send(settings.email_address.strip(), "InvoicePilot AI test",
                    "Email works. Password reset links can now be sent.")
    except smtplib.SMTPAuthenticationError:
        sys.exit("Gmail refused the sign-in. Use a 16-letter app password, not your normal Gmail "
                 "password, and check the address")
    except (smtplib.SMTPException, OSError) as exc:
        sys.exit(f"The email could not be sent ({type(exc).__name__}). Check the internet connection")
    print(f"Sent. Look in the inbox of {settings.email_address.strip()}")


if __name__ == "__main__":
    main()

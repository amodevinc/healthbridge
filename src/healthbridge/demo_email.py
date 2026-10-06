from __future__ import annotations

from healthbridge.demo import send_synthetic_email


def main() -> None:
    send_synthetic_email("mailhog", 1025)
    print("Sent one synthetic email to MailHog.")


if __name__ == "__main__":
    main()

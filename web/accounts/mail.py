"""Sending account emails (verify, reset, "someone tried to sign up as you").

  SMTP_HOST, SMTP_PORT (587), SMTP_USER, SMTP_PASSWORD, MAIL_FROM

Without SMTP_HOST (development) the email is printed to the console and kept
in `outbox`, so the links can be clicked locally and tests can read them.
In production that never happens: security.config_problems() flags the
missing SMTP_HOST at start, and an email that can't be sent is dropped with
a warning that names neither the address nor the link.
"""

import os
import smtplib
import ssl
from email.message import EmailMessage

from .. import security

outbox = []                                    # development / tests only


def configured():
    return bool(os.environ.get("SMTP_HOST"))


def send(to, subject, body):
    sender = os.environ.get("MAIL_FROM", "us-screener <no-reply@localhost>")
    if not configured():
        if security.PRODUCTION:
            print(f"WARNING: email not sent ({subject!r}): SMTP_HOST is not set")
            return
        outbox.append({"to": to, "subject": subject, "body": body})
        del outbox[:-50]
        print(f"\n--- email (not sent: no SMTP_HOST) ---\nTo: {to}\nSubject: {subject}\n\n{body}\n---\n")
        return
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = sender, to, subject
    msg.set_content(body)
    port = int(os.environ.get("SMTP_PORT", "587"))
    with smtplib.SMTP(os.environ["SMTP_HOST"], port, timeout=15) as s:
        s.starttls(context=ssl.create_default_context())
        if os.environ.get("SMTP_USER"):
            s.login(os.environ["SMTP_USER"], os.environ.get("SMTP_PASSWORD", ""))
        s.send_message(msg)


def verify_email(to, link):
    send(to, "Confirm your email for us-screener",
         f"Confirm this email address to finish setting up your account:\n\n{link}\n\n"
         "The link works once and expires in 24 hours. If you didn't sign up, ignore this email.")


def reset_password(to, link):
    send(to, "Reset your us-screener password",
         f"Use this link to choose a new password:\n\n{link}\n\n"
         "It works once and expires in 1 hour. If you didn't ask for this, ignore this email; "
         "your password stays the same.")


def already_registered(to, signin_link, reset_link):
    send(to, "Someone tried to sign up with your email",
         "Someone (probably you) tried to create a us-screener account with this email, "
         "but you already have one.\n\n"
         f"Sign in: {signin_link}\nForgot your password? {reset_link}\n\n"
         "If it wasn't you, you can ignore this email.")

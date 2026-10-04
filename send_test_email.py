"""Send ONE email, to prove the sending half works.

    py send_test_email.py

Nothing is read from Google, no worklogs are touched, and only one message
goes out. It goes to the address in email.redirect_all_to, or to GMAIL_USER
if that is blank — so it lands in your own inbox either way.

This exists so that "the email didn't arrive" can be answered without also
wondering whether the worklogs were read correctly. One question at a time.
"""

import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "src"))

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

import yaml

from mailer import SmtpMailer
from main import load_env


def main():
    load_env()
    cfg = yaml.safe_load(Path("config.yaml").read_text(encoding="utf-8"))

    import os
    user = os.environ.get("GMAIL_USER")
    password = os.environ.get("GMAIL_APP_PASSWORD")

    if not user or not password:
        print("\n  No sending account is set up yet.\n")
        print("  Make a file called  .env  next to config.yaml, containing")
        print("  these two lines and nothing else:\n")
        print("      GMAIL_USER=your.address@gmail.com")
        print("      GMAIL_APP_PASSWORD=abcd efgh ijkl mnop\n")
        print("  The app password comes from myaccount.google.com/apppasswords")
        print("  and only appears if 2-Step Verification is already on.\n")
        return 1

    to = (cfg["email"].get("redirect_all_to") or "").strip() or user
    print(f"\n  sending from  {user}")
    print(f"  sending to    {to}")

    when = datetime.now().strftime("%d %B %Y at %H:%M")
    html = f"""<!doctype html><html><head><meta charset="utf-8"></head>
<body style="font-family:system-ui,Segoe UI,Arial,sans-serif;
             max-width:520px;margin:24px auto;color:#1a1a1a;line-height:1.5">
  <h2 style="margin:0 0 4px">The worklog system can send email.</h2>
  <p style="margin:0 0 20px;color:#666">Sent {when}</p>
  <p>If you are reading this, the sending account works and the app password
     is correct. Nothing else was touched — no worklogs were read and nobody
     else was written to.</p>
  <p style="background:#f4f4f5;padding:12px 14px;border-radius:6px;
            border-left:3px solid #999">
     <strong>Characters to check:</strong> arrow &rarr; dash &mdash; dot &middot;
     rupee &#8377; &mdash; if any of those show as boxes or question marks,
     tell me, because the real emails use all of them.</p>
</body></html>"""

    try:
        SmtpMailer(cfg["email"]["from_name"]).send(
            [to], "Worklog system — test message", html)
    except Exception as exc:  # noqa: BLE001
        text = str(exc)
        print(f"\n  Could not send: {text}\n")
        low = text.lower()
        if "username and password not accepted" in low or "5.7.8" in low:
            print("  Google rejected the login. Almost always one of:")
            print("    - the value in .env is your normal password, not an")
            print("      APP password (an app password is 16 letters, often")
            print("      shown in four groups of four)")
            print("    - it was pasted with a stray quote or a missing letter")
            print("    - 2-Step Verification was turned off again, which")
            print("      silently invalidates every app password")
        elif "application-specific password required" in low:
            print("  This account needs an app password, not the normal one.")
            print("  Get one at myaccount.google.com/apppasswords")
        elif "timed out" in low or "getaddrinfo" in low:
            print("  Could not reach smtp.gmail.com at all. Usually a network")
            print("  or firewall block on port 465 rather than anything wrong")
            print("  with the account.")
        return 1

    print("\n  Sent. Check that inbox — including Spam for the first one.\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

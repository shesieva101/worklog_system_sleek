"""Sending the emails, or writing them to disk in a dry run.

Real sending is plain SMTP through Gmail using an app password on the ops
account. If your Workspace policy blocks app passwords, swap this one class
for the Gmail API — nothing else in the codebase needs to change.
"""

import os
import smtplib
import ssl
from email.message import EmailMessage
from pathlib import Path


class FileMailer:
    """Dry run: writes each email to out/emails/ so you can open them."""

    def __init__(self, out_dir="out/emails"):
        self.dir = Path(out_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        for old in self.dir.glob("*.html"):
            old.unlink()
        self.sent = []

    def send(self, to, subject, html, attachments=None, cc=None):
        cc = cc or []
        index = len(self.sent) + 1
        safe = "".join(c if c.isalnum() or c in "-_." else "_" for c in to[0])[:40]
        path = self.dir / f"{index:02d}_{safe}.html"
        # encoding is not optional here. Windows defaults to cp1252, which has
        # no arrow, no en dash and no bullet — the file write dies mid-run on a
        # character the email itself is built from.
        path.write_text(f"<!-- To: {', '.join(to)} -->\n"
                        f"<!-- Cc: {', '.join(cc)} -->\n"
                        f"<!-- Subject: {subject} -->\n{html}",
                        encoding="utf-8")
        # Attachments are written beside the email so a dry run shows exactly
        # what would have been sent, openable in a browser.
        for name, content in (attachments or []):
            (self.dir / name).write_text(content, encoding="utf-8")
        self.sent.append({"to": to, "cc": cc, "subject": subject, "file": str(path),
                          "attachments": [n for n, _ in (attachments or [])]})
        return path


class Redirector:
    """Wraps any mailer and sends everything to one address instead.

    This exists so that testing against real employees' docs cannot
    accidentally email those employees. The intended recipient is put at the
    front of the subject line so you can still see who would have got what.
    """

    def __init__(self, inner, address):
        self.inner = inner
        self.address = address

    @property
    def sent(self):
        return self.inner.sent

    def send(self, to, subject, html, attachments=None, cc=None):
        intended = [*to, *(cc or [])]
        return self.inner.send([self.address],
                               f"[to: {', '.join(intended)}] {subject}",
                               html, attachments)


class SmtpMailer:
    """Real sending via Gmail SMTP."""

    def __init__(self, from_name):
        self.user = os.environ["GMAIL_USER"]           # ops@yourcompany.com
        self.password = os.environ["GMAIL_APP_PASSWORD"]
        self.from_name = from_name
        self.sent = []

    def send(self, to, subject, html, attachments=None, cc=None):
        cc = cc or []
        message = EmailMessage()
        message["From"] = f"{self.from_name} <{self.user}>"
        message["To"] = ", ".join(to)
        if cc:
            message["Cc"] = ", ".join(cc)
        message["Subject"] = subject
        message.set_content("This message needs an HTML-capable mail client.")
        message.add_alternative(html, subtype="html")

        # add_attachment after add_alternative turns the message into
        # multipart/mixed on its own — the HTML body survives untouched.
        for name, content in (attachments or []):
            message.add_attachment(content.encode("utf-8"), maintype="text",
                                   subtype="html", filename=name)

        context = ssl.create_default_context()
        with smtplib.SMTP_SSL("smtp.gmail.com", 465, context=context) as server:
            server.login(self.user, self.password)
            server.send_message(message)

        self.sent.append({"to": to, "cc": cc, "subject": subject,
                          "attachments": [n for n, _ in (attachments or [])]})


class SendOnlyTo:
    """Send for real to these addresses; write everything else to disk.

    The halfway house between a dry run and going live, and the state a
    rollout actually sits in: one manager is getting their real email while
    the other sixty-nine are still being checked in a browser.

    Not the same as Redirector, which points every email at one inbox — that
    buries the one report somebody wants under sixty they do not. Not the
    same as suppressing the rest either, which was the first thing tried
    here: it left out/emails/ holding a single file and nothing to review.

    So every email is still built and still lands in out/emails/. Only the
    ones addressed to a listed recipient go near SMTP.
    """

    def __init__(self, live, filed, addresses):
        self.live = live
        self.filed = filed
        self.allow = {str(a).strip().lower() for a in addresses if str(a).strip()}
        self.sent = []          # everything, so the run can report on it all
        self.delivered = []     # the ones that genuinely went out

    def send(self, to, subject, html, attachments=None, cc=None):
        cc = cc or []
        wanted_to = [a for a in to if str(a).strip().lower() in self.allow]
        wanted_cc = [a for a in cc if str(a).strip().lower() in self.allow]
        # Filed FIRST, always: the copy on disk is the record of what was
        # built, and it should exist whether or not the send then works.
        path = self.filed.send(to, subject, html, attachments, cc)
        self.sent.append({"to": to, "cc": cc, "subject": subject,
                          "file": str(path), "live": bool(wanted_to or wanted_cc)})
        if wanted_to or wanted_cc:
            # SMTP requires a primary recipient. When only an intended CC
            # address is enabled during a staged rollout, deliver it as To.
            live_to = wanted_to or wanted_cc
            live_cc = wanted_cc if wanted_to else []
            self.live.send(live_to, subject, html, attachments, live_cc)
            self.delivered.append({"to": live_to, "cc": live_cc,
                                   "subject": subject})
        return path

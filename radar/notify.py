"""Mail a report (Markdown) through Resend, with Postmark as the fallback. Optional.

Environment: RESEND_API_KEY, EMAIL_FROM (an address on a domain you verified in Resend),
POSTMARK_SERVER_TOKEN (optional: used when Resend refuses the mail, e.g. its daily quota is
used up; EMAIL_FROM must be verified in Postmark too; POSTMARK_MESSAGE_STREAM, default outbound),
RADAR_EMAIL_TO (comma-separated for several). Without RADAR_EMAIL_TO it says so and does
nothing: a missing recipient must not fail the run that produced the report.
Needs the `markdown` package (pip install markdown).
"""
from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request

from . import UA

# Inline styles: Gmail drops a <style> block that sits outside <head>, which leaves
# tables unbordered with centred headers. Every tag carries its own.
FONT = "-apple-system,'Segoe UI','PingFang SC','Microsoft YaHei',sans-serif"
INLINE = {
    "h2": "font-size:18px;margin:0 0 12px;color:#1f2328",
    "h3": "font-size:15px;margin:24px 0 8px;color:#1f2328",
    "p": "margin:8px 0",
    "table": "border-collapse:collapse;margin:8px 0;width:100%",
    "th": "border:1px solid #d0d7de;padding:6px 10px;font-size:13px;background:#f6f8fa;text-align:left;white-space:nowrap",
    "td": "border:1px solid #d0d7de;padding:6px 10px;font-size:13px;vertical-align:top",
    "ul": "padding-left:0;margin:8px 0;list-style:none",
    "li": "margin:0 0 10px;padding:8px 12px;border-left:3px solid #d0d7de;background:#f6f8fa;font-size:13px",
    "a": "color:#0969da",
}
TAG = re.compile(r"<(" + "|".join(INLINE) + r")(\s[^>]*)?>")
_ADDRESS = re.compile(r"^[^@\s<>\"']+@[^@\s<>\"']+\.[a-z]{2,}$", re.I)


def _inline(m: re.Match) -> str:
    attrs = m.group(2) or ""
    if m.group(1) == "td" and 'style="text-align' in attrs:   # markdown's own column alignment
        return f"<td{attrs}>"
    return f'<{m.group(1)} style="{INLINE[m.group(1)]}"{attrs}>'


def html(md_text: str) -> str:
    import markdown
    body = TAG.sub(_inline, markdown.markdown(md_text, extensions=["tables"]))
    return f'<div style="font:14px/1.6 {FONT};color:#1f2328;max-width:900px">{body}</div>'


def recipients(raw: str) -> list[str]:
    """RADAR_EMAIL_TO as people type it: commas (also full-width), semicolons or spaces
    between addresses; quotes and angle brackets around them are dropped."""
    parts = re.split(r"[,，;；\s]+", raw.strip().strip("\"'"))
    return [p.strip("\"'<>") for p in parts if p.strip("\"'<>")]


def send(subject: str, md_text: str) -> str:
    to = recipients(os.environ.get("RADAR_EMAIL_TO", ""))
    if not to:
        return "mail skipped: RADAR_EMAIL_TO not set"
    bad = [i + 1 for i, a in enumerate(to) if not _ADDRESS.match(a)]
    if bad:   # the address itself stays out of the log
        raise SystemExit(f"RADAR_EMAIL_TO: {len(to)} address(es), number {bad} is not an email address")
    body_html = html(md_text)
    resend_key = os.environ.get("RESEND_API_KEY", "")
    postmark = os.environ.get("POSTMARK_SERVER_TOKEN", "")
    if not resend_key and postmark:
        return _postmark(postmark, to, subject, body_html)
    body = json.dumps({"from": os.environ["EMAIL_FROM"], "to": to, "subject": subject, "html": body_html}).encode()
    # Resend sits behind Cloudflare, which answers Python's default User-Agent with 403 "error code: 1010".
    req = urllib.request.Request("https://api.resend.com/emails", data=body, method="POST", headers={
        "Authorization": f"Bearer {resend_key}", "Content-Type": "application/json", "User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=30) as res:
            return f"mail sent ({res.status})"
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:300]
        # Quota (429), key (401/403) or Resend down (5xx): Postmark takes the mail. Not on a
        # timeout or network error, where Resend may already have sent it.
        if postmark and (exc.code in (401, 403, 429) or exc.code >= 500):
            return _postmark(postmark, to, subject, body_html) + f" after Resend {exc.code}"
        raise SystemExit(f"Resend {exc.code}: {detail}") from exc


def _postmark(token: str, to: list[str], subject: str, body_html: str) -> str:
    """https://postmarkapp.com/developer/api/email-api (checked 2026-12-15)."""
    body = json.dumps({"From": os.environ["EMAIL_FROM"], "To": ",".join(to), "Subject": subject,
                       "HtmlBody": body_html,
                       "MessageStream": os.environ.get("POSTMARK_MESSAGE_STREAM") or "outbound"}).encode()
    req = urllib.request.Request("https://api.postmarkapp.com/email", data=body, method="POST", headers={
        "X-Postmark-Server-Token": token, "Accept": "application/json",
        "Content-Type": "application/json", "User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=30) as res:
            return f"mail sent via Postmark ({res.status})"
    except urllib.error.HTTPError as exc:
        raise SystemExit(f"Postmark {exc.code}: {exc.read().decode('utf-8', 'replace')[:300]}") from exc

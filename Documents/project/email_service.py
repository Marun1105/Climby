# email_service.py — verification and password-reset email (Resend)
#
# These messages are deliberately on a LIGHT background even though the app is
# dark. Mail clients are not browsers: Outlook drops half of any stylesheet, and
# Gmail in dark mode inverts colours on its own, which turns dark layouts into
# a patchwork. A message that cannot be read is a student who cannot get in, so
# predictability wins here over matching the product.
#
# The layout is table-based for the same reason. Flexbox and grid simply do not
# exist in half of the mail clients in use.
import logging
import os

import resend

log = logging.getLogger("climby.email")

RESEND_API_KEY = os.environ.get("RESEND_API_KEY")

# The sender is set from the environment. Before it can become
# noreply@climby.com, the domain has to be verified in Resend (DNS records);
# without that Resend refuses to send at all and the codes stop silently.
# Once verified:
#     Render → Environment → RESEND_FROM = Climby <noreply@climby.com>
FROM_EMAIL = os.environ.get("RESEND_FROM", "Climby <onboarding@resend.dev>")

# The single accent colour in the product means "AI is working here". There is
# no AI in an email, so there is almost no colour: only the code is violet,
# because the code is the one thing the reader is hunting for.
_INK = "#16161a"
_SOFT = "#5c5c66"
_LINE = "#e4e4e7"
_ACCENT = "#7c3aed"


def _shell(title: str, intro: str, middle: str, footer: str, lang: str = "en") -> str:
    """The shared frame. `middle` is ready-made HTML — a code block, or nothing."""
    return f"""\
<!doctype html>
<html lang="{lang}">
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"></head>
<body style="margin:0;padding:0;background:#f4f4f6;">
  <!-- The preview line shown in the inbox list, before the message is opened. -->
  <div style="display:none;max-height:0;overflow:hidden;opacity:0;">{intro}</div>
  <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"
         style="background:#f4f4f6;padding:32px 16px;">
    <tr><td align="center">
      <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"
             style="max-width:440px;background:#ffffff;border:1px solid {_LINE};border-radius:16px;">
        <tr><td style="padding:30px 30px 8px;">
          <p style="margin:0 0 22px;font:600 12px/1 -apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Arial,sans-serif;
                    letter-spacing:.16em;text-transform:uppercase;color:{_SOFT};">Climby</p>
          <h1 style="margin:0 0 10px;font:650 21px/1.3 -apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Arial,sans-serif;
                     color:{_INK};">{title}</h1>
          <p style="margin:0;font:400 15px/1.6 -apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Arial,sans-serif;
                    color:{_SOFT};">{intro}</p>
        </td></tr>
        {middle}
        <tr><td style="padding:8px 30px 30px;">
          <p style="margin:0;padding-top:18px;border-top:1px solid {_LINE};
                    font:400 13px/1.6 -apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Arial,sans-serif;
                    color:{_SOFT};">{footer}</p>
        </td></tr>
      </table>
      <p style="margin:16px 0 0;font:400 12px/1.5 -apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Arial,sans-serif;
                color:#9a9aa4;">Climby — your way.</p>
    </td></tr>
  </table>
</body>
</html>"""


def _code_block(code: str) -> str:
    """The code is the only thing being hunted for, so it stands alone and large."""
    return f"""\
        <tr><td style="padding:22px 30px 6px;">
          <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"
                 style="background:#faf7ff;border:1px solid #e6d9ff;border-radius:12px;">
            <tr><td align="center" style="padding:18px 12px;">
              <span style="font:700 32px/1 ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;
                           letter-spacing:.28em;color:{_ACCENT};padding-left:.28em;">{code}</span>
            </td></tr>
          </table>
        </td></tr>"""


# The code NEVER goes in the subject line. Subjects appear in lock-screen
# notifications, and a password-reset code is on its own enough to take over an
# account: anyone who picks up the phone reads it without unlocking anything.
# The two seconds saved are not worth that.
# Whether messages are actually leaving. A silent failure is more dangerous than
# a loud one: while this went uncounted, registration answered "check your email"
# to people nothing had ever been sent to. /healthz reports it, so the outside
# monitor can see it too.
_delivery = {"sent": 0, "failed": 0, "last_error": None}


def delivery_status() -> dict:
    """How sending is going. Read by /healthz."""
    state = "failing" if _delivery["failed"] else ("ok" if _delivery["sent"] else "idle")
    return {"state": state, **_delivery}


# Resend refuses to write to anyone else's address until the domain is verified:
# from onboarding@resend.dev you may only mail the account owner, and every other
# recipient is a 403. This is not a temporary error and will not clear on its
# own, so it is recognised separately and says what to do about it.
_SANDBOX_HINT = (
    "Resend will not write to other people's addresses from {sender}. Until a "
    "domain is verified in Resend, only you receive codes — for everyone else "
    "registration looks successful and no message is ever sent. Verify a domain "
    "and set RESEND_FROM in the Render environment."
)


def _looks_like_the_sandbox_wall(err: Exception) -> bool:
    text = repr(err).lower()
    return "403" in text or "testing emails" in text or "verify a domain" in text


def _mask(address: str) -> str:
    """m***@example.com — enough to recognise in a log, not enough to collect."""
    name, _, domain = (address or "").partition("@")
    return f"{name[:1]}***@{domain}" if domain else "***"


def send_email(to: str, subject: str, html: str, text: str = "") -> None:
    if not RESEND_API_KEY:
        # No key (local development) — just print the code to the console.
        # On a real server (DATABASE_URL is set) the body is a sign-in code and
        # the address is a child's: neither belongs in the hosting logs.
        if os.environ.get("DATABASE_URL"):
            log.warning(f"RESEND_API_KEY is not set — nothing was sent ({subject!r} to {_mask(to)})")
        else:
            print(f"[email:dev] to {to}: {subject}\n{text or html}")
        return

    # The account already exists by the time we get here. If Resend refuses
    # (expired key, suspended domain, network), the failed request must not look
    # like a failed registration — otherwise the user sees an error, their
    # account exists anyway, and the retry tells them the email is taken.
    try:
        payload = {"from": FROM_EMAIL, "to": [to], "subject": subject, "html": html}
        # The plain-text alternative is not decoration: spam filters look for it,
        # and screen readers prefer it to a table layout.
        if text:
            payload["text"] = text
        resend.Emails.send(payload)
        _delivery["sent"] += 1
    except Exception as err:
        _delivery["failed"] += 1
        _delivery["last_error"] = repr(err)[:300]
        if _looks_like_the_sandbox_wall(err):
            log.error(_SANDBOX_HINT.format(sender=FROM_EMAIL))
        log.error(f"delivery to {_mask(to)} FAILED ({_delivery['failed']} so far): {err!r}")


def send_verification_email(to: str, code: str) -> None:
    html = _shell(
        "Confirm your email address",
        "One more step and you are in. Enter this code in Climby:",
        _code_block(code),
        "The code is valid for 15 minutes. If you did not create this account, "
        "you can safely delete this message — nothing will happen.",
    )
    text = (
        f"Confirm your email address\n\nYour Climby code: {code}\n\n"
        "The code is valid for 15 minutes. If you did not create this account, "
        "delete this message."
    )
    send_email(to, "Your Climby code", html, text)


def send_account_exists_email(to: str) -> None:
    """Sent when someone "registers" with an address that already has an account.

    The screen never says whether an address is taken — otherwise anyone could
    check which child has a Climby account simply by submitting their address.
    But a child who has forgotten they already signed up should not be left
    without an answer: they receive this and learn what to do.
    """
    html = _shell(
        "You already have an account",
        "Someone — most likely you — tried to create a new account with this address.",
        "",  # no code here: an empty block left a gap in the older design
        "Your account is untouched. Sign in with your password, or use "
        "“Forgot password” in Climby if you no longer remember it. If this "
        "was not you, you can safely delete this message — nothing has changed.",
    )
    text = (
        "You already have a Climby account\n\n"
        "Someone tried to create a new account with this address. Your account is "
        "untouched — sign in with your password, or use “Forgot password”.\n\n"
        "If this was not you, nothing has changed."
    )
    send_email(to, "You already have a Climby account", html, text)


def send_reset_email(to: str, code: str) -> None:
    html = _shell(
        "Set a new password",
        "It happens to everyone. Enter this code in Climby and choose a new one:",
        _code_block(code),
        "The code is valid for 15 minutes. If you did not ask for a new password, "
        "your current one is unchanged and you can delete this message.",
    )
    text = (
        f"Set a new Climby password\n\nCode: {code}\n\n"
        "The code is valid for 15 minutes. If you did not ask for this, your "
        "password is unchanged."
    )
    send_email(to, "Reset your Climby password", html, text)


def send_sign_in_code_email(to: str, code: str) -> None:
    """SEC-05: someone typed many wrong passwords for this account in a row.
    The right password now also needs this code, so a guessed password alone
    is not enough."""
    html = _shell(
        "Your sign-in code",
        "There were many wrong passwords for your account in a row, so signing in "
        "now also needs this code:",
        _code_block(code),
        "The code is valid for 15 minutes. If that was not you, someone may be "
        "guessing your password: it was not enough on its own, and you may want "
        "to change it in Settings.",
    )
    text = (
        f"Your Climby sign-in code: {code}\n\n"
        "There were many wrong passwords for your account in a row. The code is "
        "valid for 15 minutes. If that was not you, consider changing your password."
    )
    send_email(to, "Your Climby sign-in code", html, text)


# The parent check (parent_check.py). Written for a parent who may never have
# heard of Climby, in the language the child uses the app in. The child's name
# is typed by a child, so it is escaped before it goes anywhere near the HTML.
_PARENT = {
    "bg": {
        "ask_subject": "{name} иска разрешение за Приятели в Climby",
        "ask_title": "{name} иска да ползва Приятели в Climby",
        "ask_intro": "Climby е приложение за учене. В Приятели учениците си показват колко учат. "
                     "Под 14 години е нужно разрешение от родител.",
        "ask_btn": "Прегледай и разреши",
        "ask_foot": "Ще ви трябва 4‑цифреният код от екрана на {name}, затова отворете връзката, когато сте заедно. "
                    "Връзката важи 48 часа. Ако не познавате {name}, изтрийте това писмо. Нищо няма да се случи.",
        "ok_subject": "Приятели е разрешено за {name}",
        "ok_title": "Приятели е отворено за {name}",
        "ok_intro": "Благодарим ви. Можете да изключите Приятели по всяко време от бутона по-долу.",
        "ok_btn": "Изключи Приятели",
        "ok_foot": "Пазим адреса ви и датата на разрешението, докато акаунтът на {name} съществува.",
    },
    "en": {
        "ask_subject": "{name} asks to use Friends in Climby",
        "ask_title": "{name} asks to use Friends in Climby",
        "ask_intro": "Climby is a study app. In Friends, students see how much each other study. "
                     "Under 14, a parent has to allow it.",
        "ask_btn": "Review and allow",
        "ask_foot": "You will need the 4‑digit code on {name}'s screen, so open the link when you are together. "
                    "The link works for 48 hours. If you do not know {name}, delete this email. Nothing will happen.",
        "ok_subject": "Friends is allowed for {name}",
        "ok_title": "Friends is open for {name}",
        "ok_intro": "Thank you. You can switch Friends off at any time with the button below.",
        "ok_btn": "Switch off Friends",
        "ok_foot": "We keep your address and the date you allowed it for as long as {name}'s account exists.",
    },
}


# The account check (PRI-03): only the words that differ from Friends.
_PARENT_ACCOUNT = {
    "bg": {
        "ask_subject": "{name} иска разрешение да ползва Climby",
        "ask_title": "{name} иска да ползва Climby",
        "ask_intro": "Climby е приложение за учене с асистент с изкуствен интелект, който обяснява домашните "
                     "стъпка по стъпка. Под 14 години е нужно разрешение от родител.",
        "ok_subject": "Climby е разрешено за {name}",
        "ok_title": "Climby е отворено за {name}",
        "ok_intro": "Благодарим ви. Можете да оттеглите разрешението по всяко време от бутона по-долу.",
        "ok_btn": "Оттегли разрешението",
    },
    "en": {
        "ask_subject": "{name} asks for permission to use Climby",
        "ask_title": "{name} asks to use Climby",
        "ask_intro": "Climby is a study app with an AI tutor that explains homework step by step. "
                     "Under 14, a parent has to allow it.",
        "ok_subject": "Climby is allowed for {name}",
        "ok_title": "Climby is open for {name}",
        "ok_intro": "Thank you. You can withdraw permission at any time with the button below.",
        "ok_btn": "Withdraw permission",
    },
}


# Messages between friends (messages.py): again only what differs.
_PARENT_MESSAGES = {
    "bg": {
        "ask_subject": "{name} иска разрешение да си пише с приятели в Climby",
        "ask_title": "{name} иска да си пише с приятели в Climby",
        "ask_intro": "Climby е приложение за учене. Детето си пише само с приети приятели, а всяко съобщение се "
                     "проверява, преди да бъде доставено. Под 14 години е нужно разрешение от родител.",
        "ok_subject": "Съобщенията са разрешени за {name}",
        "ok_title": "{name} може да си пише с приятели",
        "ok_intro": "Благодарим ви. Можете да изключите съобщенията по всяко време от бутона по-долу.",
        "ok_btn": "Изключи съобщенията",
    },
    "en": {
        "ask_subject": "{name} asks to message friends in Climby",
        "ask_title": "{name} asks to message friends in Climby",
        "ask_intro": "Climby is a study app. Your child can write only to friends they accepted, and every message is "
                     "checked before it is delivered. Under 14, a parent has to allow it.",
        "ok_subject": "Messages are allowed for {name}",
        "ok_title": "{name} can message friends",
        "ok_intro": "Thank you. You can switch messages off at any time with the button below.",
        "ok_btn": "Switch off messages",
    },
}
_PARENT_OWN = {"account": _PARENT_ACCOUNT, "messages": _PARENT_MESSAGES}


def _button(href: str, label: str) -> str:
    return f"""\
        <tr><td style="padding:22px 30px 6px;">
          <a href="{href}" style="display:inline-block;padding:14px 22px;border-radius:12px;background:{_INK};color:#ffffff;
             text-decoration:none;font:600 15px/1 -apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Arial,sans-serif;">{label}</a>
        </td></tr>"""


def _parent_mail(to: str, lang: str, child: str, link: str, kind: str, purpose: str = "friends") -> None:
    import html as _html
    words = _PARENT.get(lang, _PARENT["bg"])
    if purpose in _PARENT_OWN:
        words = {**words, **_PARENT_OWN[purpose].get(lang, _PARENT_OWN[purpose]["bg"])}
    name = _html.escape((child or "").strip()[:60] or "—")
    raw_name = (child or "").strip()[:60] or "—"
    w = {k: v.format(name=name) for k, v in words.items()}
    href = _html.escape(link, quote=True)
    page = _shell(w[f"{kind}_title"], w[f"{kind}_intro"], _button(href, w[f"{kind}_btn"]), w[f"{kind}_foot"],
                  lang if lang in _PARENT else "bg")
    text = "\n\n".join([words[f"{kind}_title"].format(name=raw_name), words[f"{kind}_intro"],
                        f"{words[f'{kind}_btn']}: {link}", words[f"{kind}_foot"].format(name=raw_name)])
    # The subject is plain text in every client; it is not HTML-escaped, only kept short.
    send_email(to, words[f"{kind}_subject"].format(name=raw_name), page, text)


def send_parent_check_email(to: str, lang: str, child: str, link: str, purpose: str = "friends") -> None:
    _parent_mail(to, lang, child, link, "ask", purpose)


def send_parent_allowed_email(to: str, lang: str, child: str, off_link: str, purpose: str = "friends") -> None:
    _parent_mail(to, lang, child, off_link, "ok", purpose)

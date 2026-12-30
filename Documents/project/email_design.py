# email_design.py — how every email from Climby looks
#
# The app's night with the paper bird on top, and the words on a light sheet
# below it. The sheet stays light on purpose. Mail apps are not browsers: Gmail
# and Outlook recolour messages in their own dark mode, and light paper with
# dark ink is what they turn over cleanly. Colours are solid for the same
# reason: a gradient stays as it is while the text on it flips.
#
# Tables and inline styles, because Outlook knows neither flexbox nor grid.
#
# Everything here takes plain text and escapes it. Names, notes and chat
# messages are typed by students, so no caller has to remember to.
import html

SITE = "https://marun1105.github.io/Climby"

NIGHT = "#0a0618"
MOON = "#c3b9dc"       # quiet text on the night
SHEET = "#ffffff"
INK = "#1b0c30"
SOFT = "#5d5470"
LINE = "#e6e0f0"
WASH = "#f5f2fa"
CORAL = "#ff8a5c"      # as in the app: warm paper is the thing to do
CORAL_WASH = "#fff0ea"

FONT = "-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Arial,sans-serif"
MONO = "ui-monospace,SFMono-Regular,Menlo,Consolas,monospace"
TABLE = 'role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"'
WRAP = "word-break:break-word;overflow-wrap:anywhere;"

_ABOUT = {"en": ("Climby. Your way.", "Privacy"), "bg": ("Climby. По твоя начин.", "Поверителност")}

# The inbox shows the first words of a message next to its subject, on a lock
# screen too. This invisible filler keeps a code further down out of that line.
_FILLER = "&#847;&zwnj;&nbsp;" * 90


def esc(text) -> str:
    return html.escape(str(text), quote=True).replace("\n", "<br>")


def page(title: str, intro: str, middle: str = "", footer: str = "", lang: str = "en") -> str:
    """The whole message. `middle` is HTML made by the functions below."""
    tagline, privacy = _ABOUT.get(lang, _ABOUT["en"])
    foot = f"""
        <tr><td style="padding:26px 32px 0;">
          <p style="margin:0;padding-top:18px;border-top:1px solid {LINE};font:400 13px/1.6 {FONT};color:{SOFT};{WRAP}">{esc(footer)}</p>
        </td></tr>""" if footer else ""
    return f"""\
<!doctype html>
<html lang="{lang}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="light">
<meta name="supported-color-schemes" content="light">
<title>{esc(title)}</title>
</head>
<body style="margin:0;padding:0;background:{NIGHT};">
  <div style="display:none;max-height:0;overflow:hidden;opacity:0;">{esc(intro)}{_FILLER}</div>
  <table {TABLE} bgcolor="{NIGHT}" style="background:{NIGHT};">
    <tr><td align="center" style="padding:12px 12px 36px;">
      <table role="presentation" width="480" cellpadding="0" cellspacing="0" border="0" style="width:100%;max-width:480px;">
        <tr><td bgcolor="{NIGHT}">
          <img src="{SITE}/mail-header.png" width="480" alt="Climby"
               style="display:block;width:100%;max-width:480px;height:auto;border:0;padding:0;font:600 28px/2.4 {FONT};color:#f7f4ff;">
        </td></tr>
        <tr><td bgcolor="{SHEET}" style="background:{SHEET};border-radius:18px;padding:0 0 32px;">
          <table {TABLE}>
        <tr><td style="padding:32px 32px 0;">
          <h1 style="margin:0 0 10px;font:700 24px/1.25 {FONT};letter-spacing:-.01em;color:{INK};{WRAP}">{esc(title)}</h1>
          <p style="margin:0;font:400 16px/1.6 {FONT};color:{SOFT};{WRAP}">{esc(intro)}</p>
        </td></tr>{middle}{foot}
          </table>
        </td></tr>
        <tr><td align="center" style="padding:20px 12px 0;font:400 13px/1.6 {FONT};color:{MOON};">
          {tagline} &nbsp; <a href="{SITE}/privacy.html" style="color:{MOON};text-decoration:underline;">{privacy}</a>
        </td></tr>
      </table>
    </td></tr>
  </table>
</body>
</html>"""


def code(value: str) -> str:
    """The code is the one thing the reader is looking for: a sheet of its own."""
    return f"""
        <tr><td style="padding:24px 32px 0;">
          <table {TABLE}><tr><td align="center" bgcolor="{CORAL}" style="background:{CORAL};border-radius:14px;padding:22px 12px;">
            <span style="font:700 34px/1 {MONO};letter-spacing:.24em;padding-left:.24em;color:{INK};">{esc(value)}</span>
          </td></tr></table>
        </td></tr>"""


def button(href: str, label: str, quiet: bool = False) -> str:
    """Coral asks for something. A quiet one only offers it, like switching off."""
    paint = f"background:{SHEET};border:1px solid #b9aecb;" if quiet else f"background:{CORAL};border:1px solid {CORAL};"
    return f"""
        <tr><td style="padding:24px 32px 0;">
          <table role="presentation" cellpadding="0" cellspacing="0" border="0"><tr>
            <td bgcolor="{SHEET if quiet else CORAL}" style="{paint}border-radius:12px;">
              <a href="{esc(href)}" style="display:inline-block;padding:15px 24px;font:600 16px/1.2 {FONT};color:{INK};text-decoration:none;">{esc(label)}</a>
            </td>
          </tr></table>
        </td></tr>"""


def _facts(rows) -> str:
    cells = "".join(f"""
            <tr>
              <td width="104" valign="top" style="width:104px;padding:11px 12px 11px 0;border-top:1px solid {LINE};font:400 14px/1.5 {FONT};color:{SOFT};">{esc(label)}</td>
              <td valign="top" style="padding:11px 0;border-top:1px solid {LINE};font:400 15px/1.5 {FONT};color:{INK};{WRAP}">{esc(value)}</td>
            </tr>""" for label, value in rows)
    return f"""
        <tr><td style="padding:24px 32px 0;">
          <table {TABLE}>{cells}
          </table>
        </td></tr>"""


def _note(text: str) -> str:
    return f"""
        <tr><td style="padding:24px 32px 0;">
          <table {TABLE}><tr><td bgcolor="{WASH}" style="background:{WASH};border-radius:14px;padding:16px 18px;font:400 16px/1.6 {FONT};color:{INK};{WRAP}">{esc(text)}</td></tr></table>
        </td></tr>"""


def _picture(src: str) -> str:
    return f"""
        <tr><td style="padding:24px 32px 0;">
          <img src="{esc(src)}" width="416" alt="A picture of the screen" style="display:block;width:100%;max-width:100%;height:auto;border:1px solid {LINE};border-radius:12px;">
        </td></tr>"""


def _when(at: str) -> str:
    return at[:16].replace("T", " ")


def _chat(messages) -> str:
    out = []
    for m in messages:
        held = bool(m.get("held"))
        paint = f"background:{CORAL_WASH};border:1px solid {CORAL};" if held else f"background:{WASH};border:1px solid {WASH};"
        out.append(f"""
        <tr><td style="padding:16px 32px 0;">
          <p style="margin:0 0 5px;font:400 13px/1.4 {FONT};color:{SOFT};{WRAP}"><strong style="color:{INK};">{esc(m['by'])}</strong> &nbsp;{esc(_when(m['at']))}{' &nbsp;<strong style="color:#a33a10;">Not delivered</strong>' if held else ''}</p>
          <table role="presentation" cellpadding="0" cellspacing="0" border="0"><tr><td bgcolor="{CORAL_WASH if held else WASH}" style="{paint}border-radius:4px 14px 14px 14px;padding:10px 14px;font:400 15px/1.5 {FONT};color:{INK};{WRAP}">{esc(m['text'])}</td></tr></table>
        </td></tr>""")
    return "".join(out)


def report(title: str, intro: str, facts=(), note: str = "", chat=(), footer: str = "", picture: str = "") -> tuple:
    """An email to the developer, as (HTML, plain text), both from the same parts
    so that neither can say less than the other."""
    middle = (_note(note) if note else "") + (_picture(picture) if picture else "") + (_facts(facts) if facts else "") + (_chat(chat) if chat else "")
    lines = [title, "", intro]
    if note:
        lines += ["", note]
    if picture:
        lines += ["", "A picture of the screen is attached."]
    if facts:
        lines += ["", *(f"{label}: {value}" for label, value in facts)]
    if chat:
        lines += ["", *(f"{_when(m['at'])}  {m['by']}{' (NOT DELIVERED)' if m.get('held') else ''}: {m['text']}" for m in chat)]
    if footer:
        lines += ["", footer]
    return page(title, intro, middle, footer), "\n".join(lines)

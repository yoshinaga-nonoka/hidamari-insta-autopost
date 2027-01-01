import json, os, sys
import bot, draftbox, sheets
from discord import Discord
from members import Members
t = os.environ["DISCORD_BOT_TOKEN"].strip()
s = json.loads(draftbox.unseal_text((bot.ROOT / "shift/settings.enc").read_bytes(), t))["sheet"]
m = Members(Discord(t), bot.channel_id(), s)
for tab in (sheets.MEMBERS, sheets.ANSWERS, sheets.ROLES, sheets.ENTRY):
    r = sheets.rows(s, tab)
    print("一致 rows", len(r), "first", [bool(c) for c in r[0][:3]] if r else None, "filled", [sum(bool(x[i]) for x in r if len(x) > i) for i in range(3)])
for f in (lambda: len(m.registry()), lambda: len(m.hr_names()), lambda: bool(m.form_url()),
          lambda: sheets.table(s, sheets.ANSWERS, ("送信日時", "対象月", "名前"))):
    try: print("一致 ok", f())
    except Exception as e: print("一致 error", type(e).__name__)
# 2
# 3

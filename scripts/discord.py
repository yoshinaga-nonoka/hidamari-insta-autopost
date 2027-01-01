"""Discord の Bot として、下書きを送り、✅ と返信を読む部品。"""
import json
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

API = "https://discord.com/api/v10"
UA = "DiscordBot (https://github.com/yoshinaga-nonoka/hidamari-insta-autopost, 1.0)"
CHECK = "✅"
TYPES = {"jpg": "image/jpeg", "mp4": "video/mp4"}


class DiscordError(RuntimeError):
    def __init__(self, status, code=None):
        # 公開のログに出るので、本文は入れない
        super().__init__(f"Discord API {status} (code {code})")
        self.status = status


def _multipart(payload, files):
    boundary = uuid.uuid4().hex
    out = [f'--{boundary}\r\nContent-Disposition: form-data; name="payload_json"\r\n'
           f'Content-Type: application/json\r\n\r\n{json.dumps(payload, ensure_ascii=False)}\r\n'.encode()]
    for i, (name, data) in enumerate(files):
        kind = TYPES.get(name.rsplit(".", 1)[-1].lower(), "application/octet-stream")
        out.append(f'--{boundary}\r\nContent-Disposition: form-data; name="files[{i}]"; filename="{name}"\r\n'
                   f'Content-Type: {kind}\r\n\r\n'.encode() + data + b"\r\n")
    out.append(f"--{boundary}--\r\n".encode())
    return b"".join(out), f"multipart/form-data; boundary={boundary}"


class Discord:
    def __init__(self, token):
        self.token = token

    def call(self, method, path, payload=None, files=None):
        headers = {"Authorization": f"Bot {self.token}", "User-Agent": UA}
        body = None
        if files:
            body, headers["Content-Type"] = _multipart(payload or {}, files)
        elif payload is not None:
            body, headers["Content-Type"] = json.dumps(payload).encode(), "application/json"
        for _ in range(5):
            req = urllib.request.Request(API + path, data=body, method=method, headers=headers)
            try:
                with urllib.request.urlopen(req, timeout=120) as r:
                    raw = r.read()
                    return json.loads(raw) if raw else None
            except urllib.error.HTTPError as e:
                try:
                    info = json.loads(e.read() or b"{}")
                except ValueError:
                    info = {}
                if e.code == 429:
                    time.sleep(min(60, float(info.get("retry_after", 2))) + 0.5)
                    continue
                raise DiscordError(e.code, info.get("code")) from None
        raise DiscordError(429)

    def send(self, channel, text, embed=None, files=None, mentions=()):
        """mentions に入れたIDの人だけに通知が届く。本文の @everyone などは効かない。"""
        payload = {"content": text[:2000], "allowed_mentions": {"parse": [], "users": list(mentions)[:100]}}
        if embed:
            payload["embeds"] = [embed]
        return self.call("POST", f"/channels/{channel}/messages", payload, files)

    def edit(self, channel, message, text):
        self.call("PATCH", f"/channels/{channel}/messages/{message}", {"content": text[:2000]})

    def delete(self, channel, message):
        self.call("DELETE", f"/channels/{channel}/messages/{message}")

    def start_thread(self, channel, message, name):
        return self.call("POST", f"/channels/{channel}/messages/{message}/threads",
                         {"name": name[:100], "auto_archive_duration": 10080})["id"]

    def _reaction(self, channel, message):
        return f"/channels/{channel}/messages/{message}/reactions/{urllib.parse.quote(CHECK)}"

    def add_check(self, channel, message):
        self.call("PUT", self._reaction(channel, message) + "/@me")

    def remove_check(self, channel, message):
        self.call("DELETE", self._reaction(channel, message) + "/@me")

    def checkers(self, channel, message):
        """✅ を押した人（Bot を除く）のID。"""
        users = self.call("GET", self._reaction(channel, message) + "?limit=100") or []
        return {u["id"] for u in users if not u.get("bot")}

    def messages_after(self, channel, after):
        """after より新しいメッセージを古い順に全部返す。"""
        found = []
        while True:
            page = self.call("GET", f"/channels/{channel}/messages?limit=100&after={after}") or []
            page.sort(key=lambda m: int(m["id"]))
            found += page
            if len(page) < 100:
                return found
            after = page[-1]["id"]

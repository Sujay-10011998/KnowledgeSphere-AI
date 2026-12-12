"""Slack: the recent history of chosen channels, one Markdown document per channel."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Iterator

from app.services.connectors.base import ConnectorError, FetchedFile, Field, Provider, RemoteItem, parse_time
from app.services.url_import import safe_filename

API = "https://slack.com/api"
MAX_MESSAGES = 5000


class SlackProvider(Provider):
    kind = "slack"
    label = "Slack"
    description = "Message history of selected channels (one document per channel, with threads)."
    help = (
        "Create a Slack app at api.slack.com/apps (From scratch), add the Bot Token Scopes channels:history, "
        "channels:read, groups:history, groups:read and users:read under OAuth & Permissions, install it to the "
        "workspace and copy the Bot User OAuth Token (xoxb-…). Invite the bot to every channel to sync "
        "(/invite @your-app). Channel IDs are under the channel name → About (they start with C or G)."
    )
    config_fields = (
        Field("channel_ids", "Channel IDs", kind="textarea", required=True, placeholder="C0123ABCD\nC0456EFGH"),
        Field("days", "Days of history", kind="number", default=90, help="Messages older than this are not imported"),
        Field("include_threads", "Include thread replies", kind="boolean", default=True),
    )
    credential_fields = (
        Field("bot_token", "Bot token", kind="password", required=True, placeholder="xoxb-…"),
    )

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._users: dict[str, str] = {}

    def auth_headers(self) -> dict:
        return {"Authorization": f"Bearer {self.credentials.get('bot_token', '')}"}

    def call(self, method: str, **params) -> dict:
        body = self.request("GET", f"{API}/{method}", params=params).json()
        if not body.get("ok"):
            error = body.get("error", "unknown_error")
            hints = {
                "invalid_auth": "the token is invalid",
                "not_authed": "no token was sent",
                "not_in_channel": "the bot is not a member of the channel (/invite it)",
                "channel_not_found": "the channel was not found (check the ID, and invite the bot to private channels)",
                "missing_scope": "the app lacks a required scope",
                "ratelimited": "Slack is rate limiting requests",
            }
            raise ConnectorError(f"Slack {method} failed: {hints.get(error, error)}")
        return body

    def _channels(self) -> list[str]:
        raw = str(self.config.get("channel_ids") or "")
        return [item.strip().lstrip("#") for item in raw.replace(",", "\n").splitlines() if item.strip()]

    def _oldest(self) -> str:
        try:
            days = int(self.config.get("days") or 90)
        except (TypeError, ValueError):
            days = 90
        moment = datetime.now(timezone.utc) - timedelta(days=max(1, min(days, 3650)))
        return f"{moment.timestamp():.6f}"

    def test(self) -> str:
        auth = self.call("auth.test")
        names = []
        for channel in self._channels():
            info = self.call("conversations.info", channel=channel)
            names.append("#" + (info.get("channel", {}).get("name") or channel))
        return f"Connected to {auth.get('team') or 'Slack'} as {auth.get('user') or 'bot'}; channels {', '.join(names) or 'none'}"

    def list_items(self) -> Iterator[RemoteItem]:
        for channel in self._channels()[: self.max_items()]:
            info = self.call("conversations.info", channel=channel).get("channel", {})
            latest = self.call("conversations.history", channel=channel, limit=1).get("messages", [])
            name = info.get("name") or channel
            yield RemoteItem(
                external_id=channel,
                name=safe_filename(f"Slack #{name}", ".md"),
                modified_at=parse_time(latest[0].get("ts")) if latest else None,
                extra={"channel_name": name},
            )

    def _user(self, user_id: str | None) -> str:
        if not user_id:
            return "unknown"
        if user_id not in self._users:
            try:
                profile = self.call("users.info", user=user_id).get("user", {})
                self._users[user_id] = profile.get("real_name") or profile.get("name") or user_id
            except ConnectorError:
                self._users[user_id] = user_id
        return self._users[user_id]

    def _history(self, method: str, **params) -> list[dict]:
        messages: list[dict] = []
        cursor = None
        while len(messages) < MAX_MESSAGES:
            if cursor:
                params["cursor"] = cursor
            body = self.call(method, limit=200, **params)
            messages.extend(body.get("messages", []))
            cursor = (body.get("response_metadata") or {}).get("next_cursor")
            if not body.get("has_more") or not cursor:
                break
        return messages

    def _line(self, message: dict, indent: str = "") -> str:
        when = parse_time(message.get("ts"))
        stamp = when.strftime("%Y-%m-%d %H:%M") if when else ""
        who = message.get("user_profile", {}).get("real_name") or self._user(message.get("user")) if message.get("user") else message.get("username") or "bot"
        text = " ".join(str(message.get("text") or "").split())
        return f"{indent}- **{who}** ({stamp} UTC): {text}"

    def fetch(self, item: RemoteItem) -> FetchedFile:
        channel = item.external_id
        messages = self._history("conversations.history", channel=channel, oldest=self._oldest())
        messages = sorted((m for m in messages if m.get("type") == "message" and m.get("subtype") not in {"channel_join", "channel_leave"}), key=lambda m: float(m.get("ts") or 0))
        lines = [f"# Slack channel #{item.extra.get('channel_name') or channel}", ""]
        current_day = None
        for message in messages:
            when = parse_time(message.get("ts"))
            day = when.strftime("%Y-%m-%d") if when else ""
            if day != current_day:
                lines += ["", f"## {day}", ""]
                current_day = day
            lines.append(self._line(message))
            if self.config.get("include_threads", True) and message.get("reply_count") and message.get("thread_ts"):
                replies = self._history("conversations.replies", channel=channel, ts=message["thread_ts"])
                for reply in replies:
                    if reply.get("ts") != message.get("ts"):
                        lines.append(self._line(reply, "  "))
        return FetchedFile(item.name, "\n".join(lines).encode("utf-8"), "text/markdown")

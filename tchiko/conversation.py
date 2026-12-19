"""Humanized natural conversation, anaphora resolution, and interactive clarification for Tchiko.

Provides:
- `PendingTask`: persistent state when Tchiko pauses to ask the user for clarifying details.
- `ConversationAnalyzer`: distinguishes casual chat, anaphoric follow-ups ("run it"),
  underspecified/ambiguous requests, clarification replies, and clear actionable tasks.
- XML tag extraction for `<ask_user question="..." context="..."><option>...</option></ask_user>`.
"""

from __future__ import annotations

import html
import re
import secrets
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple


PENDING_TASK_TTL_SEC = 15 * 60  # 15 minutes before a stale clarification auto-expires

ANAPHORIC_TOKENS = frozenset({
    "it", "that", "this", "them", "those", "one", "again",
    "the command", "that command", "last command", "the script",
})

CANCEL_PHRASES = frozenset({
    "cancel", "never mind", "nevermind", "forget it", "skip", "abort",
    "stop", "no thanks", "leave it", "dont", "don't", "nope", "nah",
})

ORDINAL_MAP = {
    "1": 0, "first": 0, "1st": 0, "one": 0, "option 1": 0, "the first": 0, "the first one": 0,
    "2": 1, "second": 1, "2nd": 1, "two": 1, "option 2": 1, "the second": 1, "the second one": 1,
    "3": 2, "third": 2, "3rd": 2, "three": 2, "option 3": 2, "the third": 2, "the third one": 2,
    "4": 3, "fourth": 3, "4th": 3, "four": 3, "option 4": 3, "the fourth": 3, "the fourth one": 3,
}

CASUAL_GREETINGS: Dict[str, str] = {
    "hi": "Hey! What are we working on today?",
    "hello": "Hello! Tell me what you want to check, install, or fix on this machine.",
    "hey": "Hey there! Need a hand with something on your system?",
    "hey tchiko": "Hey! I'm right here — what do you need done?",
    "hi tchiko": "Hi! Ready whenever you are — just tell me what's on your mind.",
    "hello tchiko": "Hello! What can I help you with on this machine?",
    "yo": "Yo! What's up — anything on the system you want me to look at?",
    "sup": "All quiet on this machine! What would you like to tackle?",
    "good morning": "Good morning! Want a quick `/doctor` health check, or jumping straight into a task?",
    "good afternoon": "Good afternoon! What can I help you with today?",
    "good evening": "Good evening! What are we working on tonight?",
    "how are you": "Doing great and keeping an eye on your system! What can I help you with?",
    "how are you?": "Doing great and keeping an eye on your system! What can I help you with?",
    "who are you": "I'm **Tchiko**, your local Ubuntu sysadmin companion. Talk to me naturally to diagnose issues, install or configure apps, manage services, or build reusable Python Experiences.",
    "who are you?": "I'm **Tchiko**, your local Ubuntu sysadmin companion. Talk to me naturally to diagnose issues, install or configure apps, manage services, or build reusable Python Experiences.",
    "what can you do": "Tell me in plain words what you need — I can inspect logs, manage services/ports/Docker/SSH, install or fix apps, learn reusable Python **Experiences** from solved tasks, and ask when something is unclear.",
    "what can you do?": "Tell me in plain words what you need — I can inspect logs, manage services/ports/Docker/SSH, install or fix apps, learn reusable Python **Experiences** from solved tasks, and ask when something is unclear.",
    "thanks": "Anytime! Let me know if anything else comes up.",
    "thank you": "You're welcome! Always here if you need another hand.",
    "thx": "Anytime!",
    "ty": "You got it!",
    "awesome": "Glad that worked out! What's next?",
    "nice": "Nice! Let me know whenever you need anything else.",
    "cool": "Cool — just ping me when you want to do the next thing.",
    "great": "Awesome! Holler if anything else needs attention.",
    "ok": "Got it! Let me know when you're ready for the next step.",
    "okay": "Sounds good! I'm right here if you need anything.",
}


@dataclass
class PendingTask:
    """State saved while waiting for the user to clarify details before proceeding."""

    id: str
    original_prompt: str
    question: str
    options: List[str] = field(default_factory=list)
    context: str = ""
    collected_details: Dict[str, str] = field(default_factory=dict)
    created_at: float = field(default_factory=time.time)

    def is_expired(self, now: Optional[float] = None) -> bool:
        t = time.time() if now is None else now
        return (t - float(self.created_at)) > PENDING_TASK_TTL_SEC

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "original_prompt": self.original_prompt,
            "question": self.question,
            "options": list(self.options),
            "context": self.context,
            "collected_details": dict(self.collected_details),
            "created_at": self.created_at,
        }

    @classmethod
    def from_dict(cls, data: Any) -> Optional["PendingTask"]:
        if not isinstance(data, dict) or not data.get("original_prompt"):
            return None
        return cls(
            id=str(data.get("id") or f"clarify_{secrets.token_hex(4)}"),
            original_prompt=str(data.get("original_prompt", "")),
            question=str(data.get("question", "")),
            options=[str(o) for o in (data.get("options") or []) if str(o).strip()],
            context=str(data.get("context", "")),
            collected_details={
                str(k): str(v) for k, v in (data.get("collected_details") or {}).items()
            },
            created_at=float(data.get("created_at") or time.time()),
        )


@dataclass
class ClarificationRequest:
    """Structured clarification emitted by either the pre-flight gate or `<ask_user>`."""

    id: str
    question: str
    options: List[str] = field(default_factory=list)
    context: str = ""
    original_prompt: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "question": self.question,
            "options": list(self.options),
            "context": self.context,
            "original_prompt": self.original_prompt,
        }

    def format_markdown(self) -> str:
        lines = ["### 💬 Quick Clarification", self.question]
        if self.context:
            lines.append(f"*{self.context}*")
        if self.options:
            lines.append("")
            for idx, opt in enumerate(self.options, 1):
                lines.append(f"{idx}. **{opt}**")
            lines.append("\nReply with a number, click an option below, or tell me in your own words.")
        return "\n".join(lines)


@dataclass
class ConversationDecision:
    """Outcome of analyzing a user turn before command/LLM dispatch."""

    kind: str  # casual_chat | cancel_pending | clarification_reply | needs_clarification | anaphora_command | clear_task
    resolved_prompt: str = ""
    reply_text: str = ""
    suggested_command: str = ""
    clarification: Optional[ClarificationRequest] = None


def extract_suggested_command(assistant_text: str) -> str:
    """Extract the most likely runnable command suggested by the assistant in its reply."""
    if not assistant_text:
        return ""
    # Prefer fenced ```bash / ```sh blocks near the end (e.g. Next Step)
    bash_blocks = re.findall(
        r"```(?:bash|sh|shell)\s*\n(.*?)```",
        assistant_text,
        flags=re.DOTALL | re.IGNORECASE,
    )
    for block in reversed(bash_blocks):
        lines = [
            ln.strip()
            for ln in block.splitlines()
            if ln.strip() and not ln.strip().startswith("#")
        ]
        if len(lines) == 1 and len(lines[0]) <= 180:
            return lines[0]
        if lines and len(lines) <= 2:
            joined = " && ".join(lines)
            if len(joined) <= 180:
                return joined

    # Fallback: inline backtick command prefixed with pkexec / sudo / systemctl / docker / tailscale
    inline_cmds = re.findall(
        r"`((?:pkexec|sudo|systemctl|docker|tailscale|apt|apt-get|snap|flatpak|git|ssh)\s+[^`\n]{2,120})`",
        assistant_text,
    )
    if inline_cmds:
        return inline_cmds[-1].strip()
    return ""


_FENCED_CODE_RE = re.compile(r"```[\s\S]*?(?:```|$)")
_ASK_ATTRS_PAT = r"""(?:[^>"']|"[^"]*"|'[^']*')*"""
_ASK_SELF_CLOSING_RE = re.compile(
    rf"<ask_user(?=\s|/)({_ASK_ATTRS_PAT})/\s*>",
    flags=re.IGNORECASE | re.DOTALL,
)
_ASK_FULL_RE = re.compile(
    rf"<ask_user(?=\s|>)({_ASK_ATTRS_PAT})>(.*?)</ask_user\s*>",
    flags=re.IGNORECASE | re.DOTALL,
)


def _apply_outside_fences(text: str, transform: Any) -> str:
    """Apply `transform(segment)` only to prose segments outside fenced ``` code blocks."""
    if "```" not in text:
        return transform(text)
    parts: List[str] = []
    pos = 0
    for m in _FENCED_CODE_RE.finditer(text):
        if m.start() > pos:
            parts.append(transform(text[pos : m.start()]))
        parts.append(m.group(0))
        pos = m.end()
    if pos < len(text):
        parts.append(transform(text[pos:]))
    return "".join(parts)


def _parse_single_ask_user_match(
    attrs_str: str,
    body: str,
    original_prompt: str = "",
) -> Optional[ClarificationRequest]:
    q_match = re.search(r"""question\s*=\s*(?:"([^"]*)"|'([^']*)')""", attrs_str, flags=re.IGNORECASE)
    c_match = re.search(
        r"""(?:context|reason)\s*=\s*(?:"([^"]*)"|'([^']*)')""",
        attrs_str,
        flags=re.IGNORECASE,
    )
    raw_q = (q_match.group(1) if q_match and q_match.group(1) is not None else (q_match.group(2) if q_match else "")) or ""
    raw_c = (c_match.group(1) if c_match and c_match.group(1) is not None else (c_match.group(2) if c_match else "")) or ""
    question = html.unescape(raw_q).strip()
    context = html.unescape(raw_c).strip()

    options = [
        html.unescape(m.group(1)).strip()
        for m in re.finditer(r"<option>(.*?)</option>", body, flags=re.IGNORECASE | re.DOTALL)
        if html.unescape(m.group(1)).strip()
    ]
    if not question:
        # Allow plain text inside <ask_user> when no attribute was provided
        plain = re.sub(r"<option>.*?</option>", "", body, flags=re.IGNORECASE | re.DOTALL).strip()
        question = html.unescape(plain).strip()
    if not question:
        return None

    return ClarificationRequest(
        id=f"clarify_{secrets.token_hex(4)}",
        question=question,
        options=options[:5],
        context=context,
        original_prompt=original_prompt,
    )


def parse_ask_user_tag(text: str, original_prompt: str = "") -> Optional[ClarificationRequest]:
    """Parse an `<ask_user question="..." context="..."><option>...</option></ask_user>` block."""
    if not text:
        return None
    prose_only = _FENCED_CODE_RE.sub("", text) if "```" in text else text
    m_full = _ASK_FULL_RE.search(prose_only)
    if m_full:
        return _parse_single_ask_user_match(m_full.group(1) or "", m_full.group(2) or "", original_prompt)
    m_sc = _ASK_SELF_CLOSING_RE.search(prose_only)
    if m_sc:
        return _parse_single_ask_user_match(m_sc.group(1) or "", "", original_prompt)
    return None


def strip_ask_user_tags(text: str) -> str:
    """Remove `<ask_user>...</ask_user>` or `<ask_user ... />` tags from visible prose."""
    if not text:
        return ""

    def _strip(seg: str) -> str:
        s = _ASK_FULL_RE.sub("", seg)
        return _ASK_SELF_CLOSING_RE.sub("", s)

    return _apply_outside_fences(text, _strip).strip()


def format_ask_user_tags_as_markdown(text: str) -> str:
    """Convert any raw `<ask_user>` XML blocks outside code fences into clean readable Markdown."""
    if not text or "<ask_user" not in text.lower():
        return text

    def _replace_full(m: "re.Match[str]") -> str:
        clar = _parse_single_ask_user_match(m.group(1) or "", m.group(2) or "")
        return ("\n\n" + clar.format_markdown() + "\n\n") if clar else ""

    def _replace_sc(m: "re.Match[str]") -> str:
        clar = _parse_single_ask_user_match(m.group(1) or "", "")
        return ("\n\n" + clar.format_markdown() + "\n\n") if clar else ""

    def _convert(seg: str) -> str:
        s = _ASK_FULL_RE.sub(_replace_full, seg)
        return _ASK_SELF_CLOSING_RE.sub(_replace_sc, s)

    return _apply_outside_fences(text, _convert).strip()


class AskUserStreamFilter:
    """Stateful token-stream filter that suppresses `<ask_user>` XML tags in real time.

    Passes normal prose and fenced ``` code blocks through immediately so streaming UI,
    speech bubbles, and live Voice TTS never display or speak raw `<ask_user>` tags.
    """

    _TAG_PREFIX = "<ask_user"

    def __init__(self) -> None:
        self._buf: str = ""
        self._in_fence: bool = False
        self._in_open_tag: bool = False
        self._in_body: bool = False

    @staticmethod
    def _find_unquoted_gt(s: str) -> int:
        quote: Optional[str] = None
        for idx, ch in enumerate(s):
            if quote is not None:
                if ch == quote:
                    quote = None
            elif ch in ('"', "'"):
                quote = ch
            elif ch == ">":
                return idx
        return -1

    def feed(self, chunk: str) -> str:
        if not chunk:
            return ""
        self._buf += chunk
        out: List[str] = []

        while self._buf:
            if self._in_open_tag:
                gt = self._find_unquoted_gt(self._buf)
                if gt == -1:
                    break
                before_gt = self._buf[:gt].rstrip()
                self_closing = before_gt.endswith("/")
                self._buf = self._buf[gt + 1 :]
                self._in_open_tag = False
                if not self_closing:
                    self._in_body = True
                continue

            if self._in_body:
                m_close = re.search(r"</ask_user\s*>", self._buf, flags=re.IGNORECASE)
                if m_close:
                    self._buf = self._buf[m_close.end() :]
                    self._in_body = False
                    continue
                # Retain only a short tail in case `</ask_user>` spans chunk boundaries
                if len(self._buf) > 20:
                    self._buf = self._buf[-20:]
                break

            fence_idx = self._buf.find("```")
            lt_idx = -1 if self._in_fence else self._buf.find("<")

            if fence_idx != -1 and (lt_idx == -1 or fence_idx < lt_idx):
                out.append(self._buf[: fence_idx + 3])
                self._buf = self._buf[fence_idx + 3 :]
                self._in_fence = not self._in_fence
                continue

            if lt_idx != -1:
                if lt_idx > 0:
                    out.append(self._buf[:lt_idx])
                    self._buf = self._buf[lt_idx:]
                low = self._buf.lower()
                plen = len(self._TAG_PREFIX)
                if len(low) < plen:
                    if self._TAG_PREFIX.startswith(low):
                        break
                    out.append("<")
                    self._buf = self._buf[1:]
                    continue
                if len(low) == plen:
                    if low == self._TAG_PREFIX:
                        break
                    out.append("<")
                    self._buf = self._buf[1:]
                    continue
                if low.startswith(self._TAG_PREFIX) and (low[plen].isspace() or low[plen] in (">", "/")):
                    self._in_open_tag = True
                    self._buf = self._buf[plen:]
                    continue
                out.append("<")
                self._buf = self._buf[1:]
                continue

            # Neither ``` nor unmasked `<` found; hold up to 2 trailing backticks for split ``` fences
            hold = 0
            if self._buf.endswith("``"):
                hold = 2
            elif self._buf.endswith("`"):
                hold = 1
            emit_len = len(self._buf) - hold
            if emit_len > 0:
                out.append(self._buf[:emit_len])
                self._buf = self._buf[emit_len:]
            break

        return "".join(out)

    def flush(self) -> str:
        if self._in_open_tag or self._in_body:
            self._buf = ""
            self._in_open_tag = False
            self._in_body = False
            return ""
        rem = self._buf
        self._buf = ""
        if rem.lower().startswith(self._TAG_PREFIX):
            return ""
        return rem


# ── Live Mode `<tchiko_response tone="...">...</tchiko_response>` support ────

VALID_VOICE_TONES = frozenset({
    "warm", "excited", "calm", "concerned", "playful", "focused", "proud", "brief", "neutral",
})

LIVE_RESPONSE_TAG_INSTRUCTION = (
    "[LIVE VOICE RESPONSE TAG — REQUIRED]:\n"
    "Because Tchiko Live Mode is active, your full detailed answer stays in the chat window for reading, "
    "while Tchiko speaks ONLY the brief summary inside `<tchiko_response>`. "
    "At the very end of your reply, ALWAYS append exactly one tag:\n"
    "`<tchiko_response tone=\"warm\">1-2 short, natural spoken sentences summarizing the result or key takeaway like a real human colleague.</tchiko_response>`\n"
    "Rules for `<tchiko_response>`:\n"
    "- Pick a fitting `tone`: `warm`, `excited`, `calm`, `concerned`, `playful`, `focused`, `proud`, or `brief`.\n"
    "- Keep it natural and conversational (under ~30 words when possible).\n"
    "- NEVER read code blocks, raw file paths, URLs, markdown symbols, tables, or long lists aloud.\n"
    "- React naturally as a companion (e.g. \"All set! Nginx is back up and serving cleanly on port 80.\" "
    "or \"Heads up, I found two errors in the config — want me to patch them?\")."
)

_TCHIKO_RESP_FULL_RE = re.compile(
    rf"<tchiko_response(?=\s|>)({_ASK_ATTRS_PAT})>(.*?)</tchiko_response\s*>",
    flags=re.IGNORECASE | re.DOTALL,
)
_TCHIKO_RESP_CLOSE_RE = re.compile(r"</tchiko_response\s*>", flags=re.IGNORECASE)


@dataclass
class TchikoResponse:
    """Brief spoken Live Mode reply extracted from `<tchiko_response tone="...">...</tchiko_response>`."""

    text: str
    tone: str = "warm"


def _normalize_tone(raw_tone: str) -> str:
    t = (raw_tone or "").strip().lower()
    return t if t in VALID_VOICE_TONES else "warm"


def _parse_tchiko_response_match(attrs_str: str, body: str) -> Optional[TchikoResponse]:
    t_match = re.search(
        r"""(?:tone|mood|style)\s*=\s*(?:"([^"]*)"|'([^']*)')""",
        attrs_str,
        flags=re.IGNORECASE,
    )
    raw_tone = (
        t_match.group(1)
        if t_match and t_match.group(1) is not None
        else (t_match.group(2) if t_match else "")
    ) or ""
    clean_body = html.unescape(body or "").strip()
    clean_body = re.sub(r"\s+", " ", clean_body)
    if not clean_body:
        return None
    return TchikoResponse(text=clean_body, tone=_normalize_tone(raw_tone))


def parse_tchiko_response_tag(text: str) -> Optional[TchikoResponse]:
    """Extract the latest `<tchiko_response tone="...">...</tchiko_response>` outside code fences."""
    if not text or "<tchiko_response" not in text.lower():
        return None
    prose_only = _FENCED_CODE_RE.sub("", text) if "```" in text else text
    matches = list(_TCHIKO_RESP_FULL_RE.finditer(prose_only))
    if not matches:
        return None
    last = matches[-1]
    return _parse_tchiko_response_match(last.group(1) or "", last.group(2) or "")


def strip_tchiko_response_tags(text: str) -> str:
    """Remove `<tchiko_response>...</tchiko_response>` tags outside fenced code blocks."""
    if not text or "<tchiko_response" not in text.lower():
        return text or ""

    def _strip(seg: str) -> str:
        s = _TCHIKO_RESP_FULL_RE.sub("", seg)
        return re.sub(r"\n{3,}", "\n\n", s)

    return _apply_outside_fences(text, _strip).strip()


class TchikoResponseStreamFilter:
    """Stateful token-stream filter that hides `<tchiko_response>` from chat UI while capturing it for TTS.

    Fires `on_response(TchikoResponse)` as soon as `</tchiko_response>` closes so Live Voice
    can speak the brief natural summary right away without reading the entire detailed chat reply.
    """

    _TAG_PREFIX = "<tchiko_response"

    def __init__(self, on_response: Optional[Any] = None) -> None:
        self._on_response = on_response
        self._buf: str = ""
        self._in_fence: bool = False
        self._in_open_tag: bool = False
        self._in_body: bool = False
        self._open_attrs: str = ""
        self._body_parts: List[str] = []
        self.last_response: Optional[TchikoResponse] = None

    def _emit_response(self, attrs: str, body: str) -> None:
        resp = _parse_tchiko_response_match(attrs, body)
        if resp is None:
            return
        self.last_response = resp
        if self._on_response is not None:
            try:
                self._on_response(resp)
            except Exception:
                pass

    def feed(self, chunk: str) -> str:
        if not chunk:
            return ""
        self._buf += chunk
        out: List[str] = []

        while self._buf:
            if self._in_open_tag:
                gt = AskUserStreamFilter._find_unquoted_gt(self._buf)
                if gt == -1:
                    break
                before_gt = self._buf[:gt]
                self._buf = self._buf[gt + 1 :]
                self._in_open_tag = False
                if before_gt.rstrip().endswith("/"):
                    # Self-closing <tchiko_response ... /> carries nothing useful
                    self._open_attrs = ""
                    continue
                self._open_attrs = before_gt
                self._body_parts = []
                self._in_body = True
                continue

            if self._in_body:
                m_close = _TCHIKO_RESP_CLOSE_RE.search(self._buf)
                if m_close:
                    self._body_parts.append(self._buf[: m_close.start()])
                    self._emit_response(self._open_attrs, "".join(self._body_parts))
                    self._buf = self._buf[m_close.end() :]
                    self._in_body = False
                    self._open_attrs = ""
                    self._body_parts = []
                    continue
                # Hold a small tail in case `</tchiko_response>` spans chunk boundaries
                tail_len = 24
                if len(self._buf) > tail_len:
                    self._body_parts.append(self._buf[:-tail_len])
                    self._buf = self._buf[-tail_len:]
                break

            fence_idx = self._buf.find("```")
            lt_idx = -1 if self._in_fence else self._buf.find("<")

            if fence_idx != -1 and (lt_idx == -1 or fence_idx < lt_idx):
                out.append(self._buf[: fence_idx + 3])
                self._buf = self._buf[fence_idx + 3 :]
                self._in_fence = not self._in_fence
                continue

            if lt_idx != -1:
                if lt_idx > 0:
                    out.append(self._buf[:lt_idx])
                    self._buf = self._buf[lt_idx:]
                low = self._buf.lower()
                plen = len(self._TAG_PREFIX)
                if len(low) < plen:
                    if self._TAG_PREFIX.startswith(low):
                        break
                    out.append("<")
                    self._buf = self._buf[1:]
                    continue
                if len(low) == plen:
                    if low == self._TAG_PREFIX:
                        break
                    out.append("<")
                    self._buf = self._buf[1:]
                    continue
                if low.startswith(self._TAG_PREFIX) and (low[plen].isspace() or low[plen] in (">", "/")):
                    self._in_open_tag = True
                    self._buf = self._buf[plen:]
                    continue
                out.append("<")
                self._buf = self._buf[1:]
                continue

            hold = 0
            if self._buf.endswith("``"):
                hold = 2
            elif self._buf.endswith("`"):
                hold = 1
            emit_len = len(self._buf) - hold
            if emit_len > 0:
                out.append(self._buf[:emit_len])
                self._buf = self._buf[emit_len:]
            break

        return "".join(out)

    def flush(self) -> str:
        if self._in_body:
            # Unclosed <tchiko_response> at end of stream: salvage body for TTS
            self._body_parts.append(self._buf)
            self._emit_response(self._open_attrs, "".join(self._body_parts))
            self._buf = ""
            self._in_body = False
            self._open_attrs = ""
            self._body_parts = []
            return ""
        if self._in_open_tag:
            self._buf = ""
            self._in_open_tag = False
            return ""
        rem = self._buf
        self._buf = ""
        if rem.lower().startswith(self._TAG_PREFIX):
            return ""
        return rem


def is_anaphoric_run_target(cmd_candidate: str) -> bool:
    """Return True if a candidate after `run`/`execute` is a pronoun/reference rather than a binary."""
    norm = re.sub(r"[?!.,]+$", "", cmd_candidate.strip().lower())
    return norm in ANAPHORIC_TOKENS or norm in ("", "now", "please", "that now", "it now")


class ConversationAnalyzer:
    """Understands casual conversation, resolves references, and catches underspecified tasks."""

    def analyze(
        self,
        prompt: str,
        memory: Dict[str, Any],
        ask_before_ambiguous: bool = True,
    ) -> ConversationDecision:
        raw = prompt.strip()
        lower = raw.lower()
        norm = re.sub(r"[!.,]+$", "", lower).strip()

        # 0. Explicit slash commands or `$ cmd` always bypass conversational gating
        if raw.startswith(("/", "$")):
            return ConversationDecision(kind="clear_task", resolved_prompt=raw)

        # 1. Check active pending clarification first
        pending = PendingTask.from_dict(memory.get("pending_task"))
        if pending is not None and not pending.is_expired():
            if norm in CANCEL_PHRASES:
                return ConversationDecision(
                    kind="cancel_pending",
                    reply_text="No problem — I've cancelled that request. Let me know what you'd like to do instead!",
                )
            # If user started a brand new unrelated long request, don't trap them in the old clarification
            if not self._looks_like_topic_switch(lower, pending):
                chosen_detail = self._resolve_option_choice(raw, pending.options)
                merged = (
                    f"{pending.original_prompt}\n\n"
                    f"Clarification question asked: {pending.question}\n"
                    f"User answer: {chosen_detail}"
                )
                return ConversationDecision(
                    kind="clarification_reply",
                    resolved_prompt=merged,
                )

        # 2. Pure casual greetings / thanks / small talk
        norm_no_q = re.sub(r"[?!.,]+$", "", norm).strip()
        # Collapse repeated trailing letters on greetings ("heyyy" -> "hey", "hiiii" -> "hi")
        norm_dedup = re.sub(r"\b(hi|hey|hello|yo|hiya)([a-z])\2+\b", r"\1", norm_no_q)
        norm_dedup = re.sub(r"\b(he|hi|yo)([yi])\2+\b", lambda m: m.group(1) + m.group(2), norm_dedup)
        if norm in CASUAL_GREETINGS:
            return ConversationDecision(
                kind="casual_chat",
                reply_text=CASUAL_GREETINGS[norm],
            )
        if norm_no_q in CASUAL_GREETINGS:
            return ConversationDecision(
                kind="casual_chat",
                reply_text=CASUAL_GREETINGS[norm_no_q],
            )
        if re.fullmatch(
            r"(?:hi+|hey+|hello+|yo+|hiya|greetings|sup|what'?s\s+up)(?:\s+there)?(?:\s+(?:tchiko|buddy|mate|bro|friend))?",
            norm_dedup,
        ):
            return ConversationDecision(
                kind="casual_chat",
                reply_text="Hey! I'm Tchiko — tell me what you'd like to check, set up, or fix on this machine.",
            )
        if re.fullmatch(r"(?:good\s+)?(?:night|gn|bye|goodbye|see\s+ya|see\s+you|later)(?:\s+tchiko)?", norm_no_q):
            return ConversationDecision(
                kind="casual_chat",
                reply_text="Good night! I'll keep an eye on things — ping me anytime you need a hand.",
            )
        if re.fullmatch(
            r"(?:thanks|thank\s+you|thx|ty|appreciate\s+it|much\s+appreciated)(?:\s+(?:so\s+much|a\s+lot|tchiko|buddy|mate|bro|man|friend))*",
            norm_no_q,
        ):
            return ConversationDecision(
                kind="casual_chat",
                reply_text="You're welcome! Let me know whenever you need help with anything else.",
            )
        if re.fullmatch(
            r"(?:how\s+are\s+you(?:\s+doing)?|how'?s\s+(?:it\s+going|everything)|are\s+you\s+(?:there|online|awake|ready|listening)|"
            r"good\s+job|nice\s+job|well\s+done|you'?re\s+(?:awesome|the\s+best|great)|tell\s+me\s+a\s+joke|what'?s\s+new)(?:\s+tchiko)?",
            norm_no_q,
        ):
            return ConversationDecision(
                kind="casual_chat",
                reply_text="I'm right here and ready to help! What would you like to check, install, or fix?",
            )

        # 3. Anaphoric "run it" / "execute it" / "try it" / "do it" / "run that"
        m_run_ref = re.match(
            r"^(?:tchiko\s+)?(?:please\s+)?(?:run|execute|do|try)\s+(it|that|this|the\s+command|that\s+command|it\s+now|that\s+now)$",
            norm_no_q,
        )
        if m_run_ref or norm_no_q in ("go ahead", "do it", "proceed", "run it", "execute it", "try it"):
            suggested = str(memory.get("last_suggested_command") or "").strip()
            if not suggested:
                # Inspect the latest assistant turn in history for a suggested command
                for turn in reversed(memory.get("history", [])):
                    if turn.get("role") == "assistant":
                        suggested = extract_suggested_command(str(turn.get("content", "")))
                        if suggested:
                            break
            if suggested:
                # Convert leading `sudo ` to `pkexec ` for desktop compatibility
                if suggested.startswith("sudo "):
                    suggested = "pkexec " + suggested[5:]
                return ConversationDecision(
                    kind="anaphora_command",
                    suggested_command=suggested,
                    resolved_prompt=raw,
                )
            # If no suggested command exists, ask what they want to run instead of running `it`!
            return ConversationDecision(
                kind="needs_clarification",
                clarification=ClarificationRequest(
                    id=f"clarify_{secrets.token_hex(4)}",
                    question="Which command or task would you like me to run?",
                    context="I didn't find a suggested command from my previous message.",
                    options=[
                        "Run a system health check (/doctor)",
                        "Repeat my last command (retry)",
                        "I'll type the command",
                    ],
                    original_prompt=raw,
                ),
            )

        # 4. Pre-flight ambiguity detection for underspecified / risky asks
        if ask_before_ambiguous:
            clar = self._detect_underspecified_task(raw, lower, norm_no_q, memory)
            if clar is not None:
                return ConversationDecision(kind="needs_clarification", clarification=clar)

        return ConversationDecision(kind="clear_task", resolved_prompt=raw)

    @staticmethod
    def _resolve_option_choice(raw: str, options: List[str]) -> str:
        norm = re.sub(r"[.!?,]+$", "", raw.strip().lower())
        if options and norm in ORDINAL_MAP:
            idx = ORDINAL_MAP[norm]
            if 0 <= idx < len(options):
                return options[idx]
        return raw.strip()

    @staticmethod
    def _looks_like_topic_switch(lower: str, pending: PendingTask) -> bool:
        """Heuristic: a brand-new multi-word command unrelated to the clarification overrides it."""
        words = lower.split()
        if len(words) < 5:
            return False
        starters = (
            "check ", "diagnose ", "create an ssh", "list ", "show me ",
            "find files", "kill port", "what is using port",
        )
        return lower.startswith(starters) and not any(
            tok in lower for tok in pending.original_prompt.lower().split() if len(tok) > 3
        )

    @staticmethod
    def _detect_underspecified_task(
        raw: str, lower: str, norm: str, memory: Dict[str, Any]
    ) -> Optional[ClarificationRequest]:
        """Catch clearly incomplete or destructive-ambiguous requests before guessing blindly."""
        words = norm.split()
        if not words:
            return None

        # Open-ended help request without a stated task
        if norm in ("can you help me", "can you help", "i need help", "help me", "help me out"):
            return ClarificationRequest(
                id=f"clarify_{secrets.token_hex(4)}",
                question="Of course! What would you like help with?",
                context="Pick a quick starting point or describe the issue in your own words.",
                options=[
                    "Run a full System Doctor check (/doctor)",
                    "Troubleshoot an app, service, or Docker issue",
                    "Install, update, or clean up packages/files",
                    "Network, SSH, or port diagnostics",
                ],
                original_prompt=raw,
            )

        # Bare action verbs with no target: "install", "remove", "delete", "restart", "fix"
        if norm in ("install", "install app", "install something", "install a package"):
            return ClarificationRequest(
                id=f"clarify_{secrets.token_hex(4)}",
                question="What application or package would you like me to install?",
                context="Share the name (or a link / .deb / Snap / Flatpak preference) and I'll handle the rest.",
                options=["Install via APT (.deb)", "Install via Snap", "Install via Flatpak"],
                original_prompt=raw,
            )

        if norm in ("update my apps", "update apps", "update everything", "upgrade my apps", "upgrade my system"):
            return ClarificationRequest(
                id=f"clarify_{secrets.token_hex(4)}",
                question="Which package sources should I update?",
                context="I can check available updates first or upgrade them right away.",
                options=[
                    "Check what updates are available first (read-only)",
                    "Update APT packages only",
                    "Update APT + Snap + Flatpak",
                ],
                original_prompt=raw,
            )

        if norm in ("clean", "clean up", "cleanup", "clean my pc", "clean my system", "free up space", "free space"):
            return ClarificationRequest(
                id=f"clarify_{secrets.token_hex(4)}",
                question="What level of cleanup would you like me to perform?",
                context="I want to make sure I don't remove anything you still need.",
                options=[
                    "Safe audit first (show largest folders & caches, delete nothing)",
                    "Clean safe caches (APT cache, old journald logs > 200M, thumbnails)",
                    "Include Docker unused images & build cache",
                ],
                original_prompt=raw,
            )

        if norm in ("fix it", "fix this", "fix my pc", "something is broken", "my pc is broken", "help me fix"):
            last_err = str(memory.get("last_output") or "")
            has_recent_err = bool(last_err) and any(
                w in last_err.lower() for w in ("error", "failed", "denied", "not found", "traceback")
            )
            if not has_recent_err:
                return ClarificationRequest(
                    id=f"clarify_{secrets.token_hex(4)}",
                    question="What seems to be going wrong? Give me a quick hint and I'll dig in.",
                    options=[
                        "Run full System Doctor (/doctor)",
                        "App or IDE is crashing",
                        "Network / VPN / remote connection issue",
                        "High CPU, RAM, or full disk",
                    ],
                    original_prompt=raw,
                )

        if re.fullmatch(r"(?:my\s+)?docker\s+(?:is\s+)?(?:acting\s+weird|broken|failing|not\s+working|has\s+issues?)", norm):
            return ClarificationRequest(
                id=f"clarify_{secrets.token_hex(4)}",
                question="What part of Docker should I investigate first?",
                context="Narrowing it down avoids touching healthy containers.",
                options=[
                    "Check Docker daemon status & failed containers",
                    "Inspect recent logs of a specific container",
                    "Check Docker disk usage & build cache",
                ],
                original_prompt=raw,
            )

        if re.fullmatch(r"(?:my\s+)?(?:network|internet|wifi|connection)\s+(?:is\s+)?(?:slow|laggy|broken|acting\s+weird|down)", norm):
            return ClarificationRequest(
                id=f"clarify_{secrets.token_hex(4)}",
                question="Which network symptom should I diagnose first?",
                options=[
                    "Test DNS resolution & gateway/internet latency",
                    "Inspect active interfaces, Wi-Fi signal & routes",
                    "Check processes using bandwidth / open sockets",
                ],
                original_prompt=raw,
            )

        if re.fullmatch(r"fix\s+(?:my\s+|the\s+)?permissions?", norm):
            return ClarificationRequest(
                id=f"clarify_{secrets.token_hex(4)}",
                question="Which folder, file, or service has a permission problem?",
                context="I need the exact path or user/group so I don't weaken system security.",
                options=[
                    "Check SSH (~/.ssh) permissions",
                    "Check Docker socket permissions for current user",
                    "I'll type the exact file or folder path",
                ],
                original_prompt=raw,
            )

        if re.fullmatch(r"(?:restart|stop|start|reload)\s+(?:the\s+)?(?:service|app|server|container)", norm):
            return ClarificationRequest(
                id=f"clarify_{secrets.token_hex(4)}",
                question="Which service, app, or container should I target?",
                options=[
                    "List failed systemd services first",
                    "List running Docker containers first",
                    "I'll type the exact name",
                ],
                original_prompt=raw,
            )

        if re.fullmatch(r"(?:kill|stop)\s+(?:a\s+|the\s+)?(?:process|port)", norm):
            return ClarificationRequest(
                id=f"clarify_{secrets.token_hex(4)}",
                question="Which process name, PID, or port number should I stop?",
                options=[
                    "Show top CPU/RAM processes first",
                    "Show listening ports first",
                    "I'll type the PID or port",
                ],
                original_prompt=raw,
            )

        if re.fullmatch(r"(?:delete|remove|wipe)\s+(?:old\s+|unused\s+|temp\s+)?(?:files|folder|logs|backups|cache)", norm):
            return ClarificationRequest(
                id=f"clarify_{secrets.token_hex(4)}",
                question="Which exact path or folder should I clean up, and do you want a preview list first?",
                context="Destructive deletion needs an exact target path.",
                options=[
                    "Show me what's taking up space first (read-only)",
                    "I'll specify the exact path",
                ],
                original_prompt=raw,
            )

        if re.fullmatch(r"(?:deploy|setup|set\s+up|configure)\s+(?:my\s+|a\s+)?(?:server|vps|ssh)", norm):
            return ClarificationRequest(
                id=f"clarify_{secrets.token_hex(4)}",
                question="What details should I use for this server setup?",
                context="Let me know the host/IP, username, and whether you want an SSH key generated.",
                options=[
                    "Generate a new Ed25519 SSH key first",
                    "Add an existing server IP to ~/.ssh/config",
                    "Audit local SSH & firewall security",
                ],
                original_prompt=raw,
            )

        return None

"""Attach verified QQ provenance to accepted AstrBot 4.30 follow-ups."""

from hashlib import sha256
from time import time

from astrbot.api import logger
from astrbot.core.utils.quoted_message.chain_parser import ReplyChainParser

from .input_view import STEER, QUOTED
from .message_time import event_timing, message_clock
from .qq_context import provenance


def fingerprint(text):
    return sha256(text.encode()).hexdigest()


def origin(event, text, host):
    sender = dict(
        name=event.get_sender_name(),
        id=str(event.get_sender_id()),
        chat="群聊" if event.get_group_id() else "私聊",
    )
    timing = event_timing(event.message_obj, int(time()))
    timing.pop("processing_at")
    meta = provenance(event.get_messages(), sender["id"])
    if str(event.get_self_id()) in meta.get("mentions", []):
        meta["bot_mentions"] = [
            "@" + str(p.name or p.qq)
            for p in event.get_messages()
            if str(getattr(p, "qq", "")) == str(event.get_self_id())
        ]
    if host.get("provider_settings", {}).get("datetime_system_prompt", True):
        if clock := message_clock(timing, host.get("timezone")):
            meta["time"] = clock
    # Only store the boundary and fingerprint, never the raw QQ event.
    quote = ReplyChainParser().format_embedded_replies(event)
    return dict(
        sender=sender,
        timing=timing,
        qq=meta,
        digest=fingerprint(text),
        quote_chars=len(quote) if quote and text.endswith(quote) else 0,
    )


def observe(turn, event, run_context, host):
    """Observe this handle only. Leave admission, ordering and receipts to AstrBot."""
    native = getattr(run_context.context, "_output_turn", None)
    if (
        not native
        or native.input.event is not event
        or turn.detach
        or not hasattr(native.session, "_steering")
    ):
        return
    original = native.steer
    previous = vars(native).get("steer")

    def steer(input):
        receipt = original(input)
        if receipt is None or turn.cleared:
            return receipt
        try:
            ticket, ack = native.session._steering[-1]
            follow = input.event
            if (
                ack is receipt
                and input.content is None
                and follow.unified_msg_origin == event.unified_msg_origin
                and str(follow.get_self_id()) == turn.bot_id
                and str(follow.get_group_id() or "") == turn.group_id
            ):
                turn.tickets[ticket.seq] = origin(follow, ticket.text, host)
        except Exception as exc:
            logger.warning("追加消息来源未确认 (%s)", type(exc).__name__)
        return receipt

    def detach():
        if getattr(native, "steer", None) is steer:
            if previous is None:
                del native.steer
            else:
                native.steer = previous
        turn.detach = turn.runtime_context = None
        turn.tickets.clear()

    native.steer = steer
    turn.detach = detach
    turn.runtime_context = run_context


def restore_flags(messages, turn):
    """Modality conversion can strip flags. Never restore removed content."""
    source = getattr(turn.runtime_context, "messages", ())
    if len(source) != len(messages):
        return
    for msg, original in zip(messages, source):
        if msg.get("role") != "user" or getattr(original, "role", None) != "user":
            continue
        parts, raw = msg.get("content"), original.content
        if (
            not isinstance(parts, list)
            or not isinstance(raw, list)
            or len(parts) != len(raw)
        ):
            continue
        if any(p.get("text") != getattr(r, "text", None) for p, r in zip(parts, raw)):
            continue
        if getattr(original, "_turn_continuation", False):
            msg["_turn_continuation"] = True
        msg["content"] = [
            {**p, "_no_save": True} if getattr(r, "_no_save", False) else p
            for p, r in zip(parts, raw)
        ]


def mark_batches(messages):
    """Preserve separate ticket parts; never interpret a second user's text as a reminder."""
    for msg in messages:
        parts = msg.get("content")
        if msg["role"] != "user" or not isinstance(parts, list) or not parts:
            continue
        if any(p.get("type") != "text" for p in parts):
            continue
        marker = parts[-1].get("text", "").strip()
        active = (
            len(parts) > 1
            and marker.startswith("<system_reminder>")
            and marker.removeprefix("<system_reminder>").lstrip().startswith(STEER)
        )
        if not active and not msg.get("_turn_continuation"):
            continue
        if not active and (parts[0].get("text") or "").startswith(
            ("[Image from tool '", "<system_reminder>")
        ):
            continue
        texts = [
            p["text"]
            for p in (parts[:-1] if active else parts)
            if not p.get("_no_save")
        ]
        if not texts:
            continue
        msg["_tickets"] = [
            s.removeprefix("\n") if i else s for i, s in enumerate(texts)
        ]
        msg["_live_batch"] = active
        msg.pop("_turn_continuation", None)
        msg["content"] = [{"type": "text", "text": s} for s in texts]


def bind_batches(rounds, current, turn):
    batches = []
    total = sum(len(g[0].get("_tickets", [])) for g in rounds[current + 1 :])
    # A trimmed or unrecognized batch makes positional matching ambiguous.
    valid = total == max(turn.tickets, default=-1) + 1
    index = 0
    for group in rounds[current + 1 :]:
        msg = group[0]
        batch = []
        for text in msg.get("_tickets", []):
            source = turn.tickets.get(index, {}) if valid else {}
            index += 1
            batch.append(source if source.get("digest") == fingerprint(text) else {})
        msg["_origins"] = batch
        batches.append(batch)
    turn.batches = batches


def entries_for(msg):
    origins = msg.get("_origins", [])
    for i, text in enumerate(msg["_tickets"]):
        record = origins[i] if i < len(origins) else {}
        if record.get("digest") != fingerprint(text):
            record = {}
        value = dict(record.get("qq", {}))
        if record:
            value["sender"] = record["sender"]
        size = record.get("quote_chars", 0)
        if size:
            quoted = text[-size:]
            text = text[:-size].removesuffix("\n\n")
            for item in quoted.split("</Quoted Message>\n\n<Quoted Message>"):
                item = (
                    item.removeprefix("<Quoted Message>")
                    .removesuffix("</Quoted Message>")
                    .strip()
                )
                name, sep, body = item.partition("): ")
                quote = (
                    {"name": name[1:], "text": body}
                    if sep and name.startswith("(")
                    else {"text": item}
                )
                value.setdefault("quoted_messages", []).append(quote)
        elif not record and (match := QUOTED.search(text)):
            value["quoted_messages"] = [{"name": match[1], "text": match[2]}]
            text = text[: match.start()]
        yield {**value, "user_input": text}, record.get("timing", {})

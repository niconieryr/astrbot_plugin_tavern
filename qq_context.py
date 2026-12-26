"""Explicit group-scoped context and QQ message provenance."""

import re


GROUP_FIELDS = {
    "group_backgrounds": ("群聊背景", 2),
    "member_profiles": ("群友资料", 3),
    "group_states": ("动态状态", 4),
}


def valid_id(value):
    return isinstance(value, str) and bool(re.fullmatch(r"[1-9][0-9]{0,19}", value))


def group_rows(key, value):
    title, count = GROUP_FIELDS[key]
    seen = set()
    for i, line in enumerate(value.splitlines(), 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        row = [part.strip() for part in line.split("|", count - 1)]
        error = f"{title}第 {i} 行"
        if len(row) != count or not all(row) or not valid_id(row[0]):
            raise ValueError(error + "缺少内容或群号无效。")
        if key == "member_profiles" and not valid_id(row[1]):
            raise ValueError(error + "的 QQ 号无效。")
        identity = tuple(row[: min(2, count - 1)])
        if identity in seen:
            raise ValueError(error + "重复，请合并同一对象。")
        seen.add(identity)
        if key == "group_states":
            words = [s.strip().casefold() for s in row[2].replace("，", ",").split(",")]
            if not all(words):
                raise ValueError(error + "的关键词为空。")
            row[2] = words
        yield row


def group_context(config, group_id):
    # The caller supplies the host's group ID. Never route by nicknames,
    # quoted text, names of groups or model-generated information.
    if not valid_id(group_id):
        return {}, {}
    base, states = {}, {}
    for key in GROUP_FIELDS:
        for group, *row in group_rows(key, config.get(key, "")):
            if group != group_id:
                continue
            if key == "group_backgrounds":
                base["group_background"] = row[0]
            elif key == "member_profiles":
                base.setdefault("member_profiles", {})[row[0]] = row[1]
            else:
                states[row[0]] = (row[1], row[2])
    return base, states


def changes(payload, previous, current):
    delta = {
        name: {"status": "updated" if name in previous else "activated", "value": value}
        for name, value in current.items()
        if previous.get(name) != value
    }
    expired = [name for name in previous if name not in current]
    if delta:
        payload["d0_injections"] = delta
    if expired:
        payload["deactivated_d0"] = expired


def provenance(parts, sender_id):
    """Read only verified platform segments, never persist URLs or filenames."""
    from astrbot.api.message_components import At, Image, Reply

    meta = {}
    for part in parts:
        if isinstance(part, At):
            meta.setdefault("mentions", []).append(str(part.qq))
        elif isinstance(part, Image):
            meta.setdefault("image_sources", []).append(
                {"source": "sender", "id": str(sender_id)}
            )
        elif isinstance(part, Reply):
            source = {"source": "quote"}
            if valid_id(str(part.sender_id)):
                source["id"] = str(part.sender_id)
                meta.setdefault("quoted_sender_ids", []).append(source["id"])
            for item in part.chain or []:
                if isinstance(item, Image):
                    meta.setdefault("image_sources", []).append(source)
                elif isinstance(item, At):
                    meta.setdefault("quoted_mentions", []).append(str(item.qq))
    return meta

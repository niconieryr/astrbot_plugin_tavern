"""Keep the explicit reply parameter visible only in opt-in inspection details."""

import re

from .speech import REPLY_TOOL

HIDDEN = "〔已隐藏〕"
SENSITIVE = re.compile(
    r"authorization|cookie|password|passwd|secret|apikey|accesstoken|refreshtoken|"
    r"^token$|signature|encrypted|privatekey|headers|fileuri|imageurl|audiourl|"
    r"inlineData|fileData|serverparts|searchsuggestions|renderedcontent|"
    r"^think(nya)?$|^reasoning(content)?$|^analysis$|^key$",
    re.I,
)
CREDENTIAL = re.compile(
    r"""(?i)(\b(?:bearer\s+|(?:password|passwd|api[_-]?key|access[_-]?token|refresh[_-]?token|secret|token|cookie|authorization|thought[_-]?signature|密码)["']?\s*[:=：]\s*["']?(?:bearer\s+)?))[^,\s"'&;}]+"""
)
BLOB = re.compile(
    r"data:[^,\s]{1,100};base64,[A-Za-z0-9+/=_-]+|(?:sk-|AIza)[\w-]{20,}|[A-Za-z0-9+/=_-]{600,}"
)


PRIVATE_TEXT = re.compile(
    r"<(think|thinking|think_nya|thought|reasoning|analysis)\b[^>]*>.*?(?:</\1\s*>|$)",
    re.I | re.S,
)

# None represents an array index. Only trust the declaration and the bridge's
# explicit reply marker, never a lookalike object inside history or tool results.
_TOOLS = ("request", "tools", None)
_DECLARATIONS = {
    _TOOLS,  # projected
    (*_TOOLS, "function"),  # OpenAI
    (*_TOOLS, "functionDeclarations", None),  # Gemini
    (*_TOOLS, "function_declarations", None),
}
_SCHEMA, _REPLY = object(), object()


def clean(value, depth=0):
    """Default for previews, tool results, notes and all non-trace callers."""
    return _clean(value, depth, None)


def clean_request(body):
    return _clean(body, 0, ("request",))


def clean_trace(data):
    return _clean(data, 0, ())


def _text(value, *, literal=False):
    if not literal:
        value = PRIVATE_TEXT.sub(HIDDEN, value)
    return CREDENTIAL.sub(lambda m: m[1] + HIDDEN, BLOB.sub(HIDDEN, value))


def _clean(value, depth, path):
    if depth > 36:
        return "〔层级过深〕"
    if isinstance(value, dict):
        if value.get("thought") is True or value.get("type") == "think":
            return HIDDEN
        if value.get("name") == REPLY_TOOL:
            if path in _DECLARATIONS:
                path = (_SCHEMA,)
            elif path == ("output", "calls", None) and value.get("reply") is True:
                path = (_REPLY,)
        result = {}
        for key, item in value.items():
            child = (*path, key) if path is not None else None
            if child == (_REPLY, "args", "think_nya") and (
                item is None or isinstance(item, str)
            ):
                result[key] = _text(item, literal=True) if item is not None else None
            elif child == (_SCHEMA, "parameters", "properties", "think_nya") and isinstance(
                item, dict
            ):
                result[key] = _clean(item, depth + 1, child)
            elif SENSITIVE.search(re.sub(r"[-_]", "", str(key))):
                result[key] = HIDDEN
            else:
                result[key] = _clean(item, depth + 1, child)
        return result
    if isinstance(value, (list, tuple)):
        child = (*path, None) if path is not None else None
        return [_clean(v, depth + 1, child) for v in value]
    if isinstance(value, str):
        # The declaration literally mentions the opening <think_nya> tag.
        literal = path == (_SCHEMA, "parameters", "properties", "think_nya", "description")
        return _text(value, literal=literal)
    return value if value is None or type(value) in (int, float, bool) else HIDDEN

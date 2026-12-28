"""Read only search evidence from this Gemini response, never from history."""

from contextlib import aclosing, suppress

TOOL = "google_search_native"


def _field(obj, name, alias=None):
    if isinstance(obj, dict):
        return obj.get(name, obj.get(alias))
    return getattr(obj, name, None)


def _queries(values):
    if isinstance(values, str):
        values = [values]
    if not isinstance(values, (list, tuple)):
        return []
    return [v.strip() for v in values if isinstance(v, str) and v.strip()]


class Searches:
    """One accumulator per request attempt. Do not retain SDK objects or HTML."""

    def __init__(self):
        self.calls = {}
        self.returned = set()
        self.grounding = {}

    def parts(self, parts):
        for part in parts or ():
            if _field(part, "thought"):
                continue
            call = _field(part, "tool_call", "toolCall")
            response = _field(part, "tool_response", "toolResponse")
            tool = call or response
            if _field(tool, "tool_type", "toolType") not in ("GOOGLE_SEARCH_WEB", 2):
                continue
            uid = _field(tool, "id")
            # Equal queries with different IDs are independent searches.
            key = uid if isinstance(uid, str) and uid else None
            if call:
                args = _field(call, "args")
                queries = _queries(_field(args, "queries") or _field(args, "query"))
                if key is None:
                    key = len(self.calls)
                if queries or key not in self.calls:
                    self.calls[key] = queries
            elif key is not None:
                self.returned.add(key)

    def observe(self, item):
        candidates = _field(item, "candidates")
        if not candidates:
            return
        candidate = candidates[0]
        self.parts(_field(_field(candidate, "content"), "parts"))
        meta = _field(candidate, "grounding_metadata", "groundingMetadata")
        for q in _queries(_field(meta, "web_search_queries", "webSearchQueries")):
            self.grounding[q] = None

    def complete(self, reply):
        # Some providers only expose earlier SSE parts on the first custom call.
        # Never merge a second copy of a stream we have already observed.
        if not self.calls:
            for extra in (
                getattr(reply, "tools_call_extra_content", None) or {}
            ).values():
                google = _field(extra, "google")
                self.parts(_field(google, "server_parts", "serverParts"))
        if not self.calls:
            self.observe(getattr(reply, "raw_completion", None))

    def rows(self):
        for key, queries in self.calls.items():
            yield {
                "name": TOOL,
                "source": "google_native",
                "args": {"queries": queries},
                "status": "returned" if key in self.returned else "observed",
            }
        if not self.calls and self.grounding:
            # Grounding metadata contains queries, not individual invocations.
            yield {
                "name": TOOL,
                "source": "google_native",
                "args": {"queries": list(self.grounding)},
                "status": "grounding",
            }


async def observe_stream(stream, capture):
    async with aclosing(stream):
        async for item in stream:
            # Unrecognized optional metadata must never interrupt generation.
            with suppress(AttributeError, LookupError, TypeError, ValueError):
                capture["searches"].observe(item)
            yield item

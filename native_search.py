"""Track Gemini's native search and URL calls separately from external tools."""

from contextlib import aclosing, suppress

TOOL = "google_search_native"
URL_TOOL = "google_url_context"


def _field(obj, name, alias=None):
    if isinstance(obj, dict):
        return obj.get(name, obj.get(alias))
    return getattr(obj, name, None)


def _strings(values):
    if isinstance(values, str):
        values = [values]
    if not isinstance(values, (list, tuple)):
        return []
    return [v.strip() for v in values if isinstance(v, str) and v.strip()]


def _results(meta):
    for row in _field(meta, "url_metadata", "urlMetadata") or ():
        url = _field(row, "retrieved_url", "retrievedUrl")
        status = _field(row, "url_retrieval_status", "urlRetrievalStatus")
        if isinstance(url, str) and url.strip():
            yield url.strip(), getattr(status, "value", status) or ""


class Searches:
    """One accumulator per request attempt. Do not retain SDK objects or HTML."""

    def __init__(self):
        self.calls = {}
        self.returned = set()
        self.grounding = {}
        self.results = {}
        self.metadata = {}

    def parts(self, parts):
        for part in parts or ():
            if _field(part, "thought"):
                continue
            call = _field(part, "tool_call", "toolCall")
            response = _field(part, "tool_response", "toolResponse")
            tool = call or response
            kind = _field(tool, "tool_type", "toolType")
            if kind in ("GOOGLE_SEARCH_WEB", 2):
                name = TOOL
            elif kind in ("URL_CONTEXT", 3):
                name = URL_TOOL
            else:
                continue
            uid = _field(tool, "id")
            # Equal queries with different IDs are independent searches.
            uid = uid if isinstance(uid, str) and uid else None
            key = (name, uid if uid else len(self.calls))
            if call:
                args = _field(call, "args")
                if name == URL_TOOL:
                    values = _strings(_field(args, "urls") or _field(args, "url"))
                    if not values:
                        continue
                else:
                    values = _strings(_field(args, "queries") or _field(args, "query"))
                if values or key not in self.calls:
                    self.calls[key] = values
            else:
                if uid:
                    self.returned.add(key)
                if name == URL_TOOL:
                    results = dict(_results(_field(response, "response")))
                    if uid:
                        self.results.setdefault(key, {}).update(results)
                    else:
                        self.metadata.update(results)

    def observe(self, item):
        candidates = _field(item, "candidates")
        if not candidates:
            return
        candidate = candidates[0]
        self.parts(_field(_field(candidate, "content"), "parts"))
        meta = _field(candidate, "grounding_metadata", "groundingMetadata")
        for q in _strings(_field(meta, "web_search_queries", "webSearchQueries")):
            self.grounding[q] = None
        context = _field(candidate, "url_context_metadata", "urlContextMetadata")
        self.metadata.update(_results(context))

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
        has_search = False
        seen = set()
        for key, values in self.calls.items():
            name, uid = key
            if name == URL_TOOL:
                results = self.results.get(key, {})
                urls = list(dict.fromkeys([*values, *results]))
                seen.update(urls)
                yield url_row(urls, self.metadata | results, uid, key in self.returned)
                continue
            has_search = True
            yield {
                "name": TOOL,
                "source": "google_native",
                "args": {"queries": values},
                "status": "returned" if key in self.returned else "observed",
            }
        for key, results in self.results.items():
            if key not in self.calls and results:
                seen.update(results)
                yield url_row(list(results), results, key[1], True)
        extra = [u for u in self.metadata if u not in seen]
        if extra:
            yield url_row(extra, self.metadata, None, False)
        if not has_search and self.grounding:
            # Grounding metadata contains queries, not individual invocations.
            yield {
                "name": TOOL,
                "source": "google_native",
                "args": {"queries": list(self.grounding)},
                "status": "grounding",
            }


def url_row(urls, results, uid, returned):
    # The server can return URLs in a different order from the request.
    return {
        "name": URL_TOOL,
        "source": "google_native",
        "args": {"urls": urls},
        "status": "returned" if returned else "metadata" if results else "observed",
        "result": [{"url": url, "status": results.get(url, "")} for url in urls],
        **({"id": uid} if isinstance(uid, str) else {}),
    }


def restore_urls(previous, step, data):
    """Reconstruct old displays only from the immediately following tool reply."""
    calls = previous["output"].get("calls", [])
    if data.get("source") != "gemini" or any(c.get("name") == URL_TOOL for c in calls):
        return
    ids = {
        (c["name"], c["id"])
        for c in calls
        if c.get("id") and c.get("id") != c.get("name") and not c.get("reply")
    }
    if not ids:
        return
    contents = data["request"].get("contents") or []
    model = next((m for m in reversed(contents) if m.get("role") == "model"), {})
    parts = model.get("parts") or []
    if not any(
        (fn.get("name"), fn.get("id")) in ids
        for part in parts
        if isinstance(part, dict)
        if (fn := part.get("functionCall") or part.get("function_call"))
    ):
        return
    native = Searches()
    native.parts(parts)
    rows = list(native.rows())
    urls = [row for row in rows if row["name"] == URL_TOOL]
    if not urls:
        return
    for row in urls:
        row["reconstructed"] = True
    searches = [c for c in calls if c.get("name") == TOOL]
    rest = [c for c in calls if c.get("name") != TOOL]
    if [r["args"] for r in rows if r["name"] == TOOL] == [c["args"] for c in searches]:
        ordered = iter(searches)
        native_rows = [r if r["name"] == URL_TOOL else next(ordered) for r in rows]
    else:
        native_rows = searches + urls
    previous["output"] = {**previous["output"], "calls": native_rows + rest}
    step["tools"] = [r["name"] for r in native_rows] + [
        name for name in step.get("tools", []) if name != TOOL
    ]


async def observe_stream(stream, capture):
    async with aclosing(stream):
        async for item in stream:
            # Unrecognized optional metadata must never interrupt generation.
            with suppress(AttributeError, LookupError, TypeError, ValueError):
                capture["searches"].observe(item)
            yield item

"""Provider-agnostic LLM client with JSON output, disk cache and latency stats.

Providers: Ollama native, OpenAI-compatible (/chat/completions), Anthropic.
The user configures provider / URL / key / models on the Settings page.
"""
from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import json
import re
import threading
import time
from typing import Any

import httpx

from . import wording
from .config import CACHE_DIR, PROMPT_VERSION, STATS_PATH, load_settings, model_for, write_text_atomic


class LLMError(Exception):
    """What went wrong between GRETA and the model, in words for the user. `kind` names a fault
    that asking again will not mend ("incompatible", "memory", "unknown", "refused"; "" for the
    rest); `raw` is what the server itself said."""

    def __init__(self, message: str, kind: str = "", raw: str = ""):
        super().__init__(message)
        self.kind, self.raw = kind, raw or message


class Stopped(Exception):
    """Stop was pressed: a question to the model was broken off, or not asked."""


LOOK = 0.2                         # how often, in seconds, Stop is looked for while a model is working
_asking = threading.local()        # `.stopped`: says whether Stop has been pressed, for the questions of this thread


@contextlib.contextmanager
def breakable(stopped):
    """The questions this thread asks inside are broken off as soon as `stopped()` says so, and
    `Stopped` is raised. The connection is closed with that, which is also what makes a model server
    leave off working on the answer."""
    before = getattr(_asking, "stopped", None)
    _asking.stopped = stopped
    try:
        yield
    finally:
        _asking.stopped = before


def _pause(seconds: float) -> None:
    """Wait before asking again, but not past a press on Stop."""
    stopped = getattr(_asking, "stopped", None)
    if stopped is None:
        time.sleep(seconds)
        return
    until = time.monotonic() + seconds
    while not stopped():
        left = until - time.monotonic()
        if left <= 0:
            return
        time.sleep(min(LOOK, left))
    raise Stopped()


def _send(client: httpx.Client, url: str, headers: dict, body: dict):
    """One request. Inside `breakable` it is sent in a way that can be broken off while the answer
    is awaited, which a plain request cannot be."""
    stopped = getattr(_asking, "stopped", None)
    if stopped is None:
        return client.post(url, headers=headers, json=body)
    if stopped():
        raise Stopped()
    return asyncio.run(_send_until(client.timeout, url, headers, body, stopped))


async def _send_until(timeout, url: str, headers: dict, body: dict, stopped):
    async with httpx.AsyncClient(timeout=timeout) as client:
        asked = asyncio.ensure_future(client.post(url, headers=headers, json=body))
        while not asked.done():
            if stopped():
                asked.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await asked
                raise Stopped()
            await asyncio.wait([asked], timeout=LOOK)
        return asked.result()


# What a model server says when it cannot use the model at all. Ollama and llama.cpp end the
# process that was to run the model, and say why: a chat template it cannot read (the recipe
# for how a question is put to the model), an architecture it does not know, a file it cannot
# load. Lower case; looked for anywhere in the answer.
CANNOT_START = ("process has terminated", "runner process", "failed to load model", "unable to load model",
                "error loading model", "unknown model architecture", "unsupported model", "parser error",
                "chat template", "jinja")
NO_MEMORY = ("requires more system memory", "out of memory", "not enough memory", "insufficient memory",
             "cudamalloc failed", "failed to allocate")


def explain(status: int, text: str, model: str) -> LLMError:
    """An HTTP error from the model server as the user is to read it. A fault of the model
    or its setting gets a sentence that says what is wrong and what to do, and keeps what the
    server said at the end; any other keeps the server's words."""
    said = " ".join(text.split())[:300]
    low, name = said.lower(), f"“{model}”" if model else "the model"
    if any(x in low for x in NO_MEMORY):
        return LLMError(f"The model server does not have enough memory to run {name}. Choose a smaller model on the "
                        f"Settings tab, or close other models on the server. What the server said: {said}",
                        "memory", said)
    if any(x in low for x in CANNOT_START):
        why = (" It could not read the model's chat template (how a question is put to the model)."
               if any(x in low for x in ("parser error", "template", "jinja")) else "")
        return LLMError(f"The model server could not start {name}: the model does not work with that server.{why} "
                        "Choose another model on the Settings tab, or make the model work on the server (a newer "
                        "version of the server, or the model set up with a chat template of its own). "
                        f"What the server said: {said}", "incompatible", said)
    if status == 404 and "not found" in low:
        return LLMError(f"The model server has no model called {name}. Check the name on the Settings tab (for "
                        f"Ollama: “ollama pull {model}” on the server). What the server said: {said}",
                        "unknown", said)
    if status in (401, 403):
        return LLMError(f"The model server refused the request (HTTP {status}): check the key on the Settings tab. "
                        f"What the server said: {said}", "refused", said)
    return LLMError(f"HTTP {status}: {said}", "", said)


_stats_lock = threading.Lock()


def _cache_path(key: str):
    d = CACHE_DIR / "llm" / key[:2]
    d.mkdir(parents=True, exist_ok=True)
    return d / f"{key}.json"


def cache_key(settings: dict, role: str, system: str, user: str) -> str:
    llm = settings["llm"]
    payload = json.dumps([PROMPT_VERSION, llm["provider"], model_for(settings, role), system, user])
    return hashlib.sha256(payload.encode()).hexdigest()


def is_cached(settings: dict, role: str, system: str, user: str) -> bool:
    return _cache_path(cache_key(settings, role, system, user)).exists()


# ---------------------------------------------------------------- parsing
def parse_json(text: str) -> Any | None:
    if not text:
        return None
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip())
    try:
        return json.loads(text)
    except ValueError:
        pass
    for o, c in (("{", "}"), ("[", "]")):
        i, j = text.find(o), text.rfind(c)
        if 0 <= i < j:
            try:
                return json.loads(text[i:j + 1])
            except ValueError:
                continue
    return _salvage(text)


def _salvage(text: str) -> Any | None:
    """Recover the complete items from output cut off mid-list (token limit).

    `{"key": [ {...}, {...}, {"quo` → keeps the two finished objects.
    """
    m = re.search(r'\{\s*"(\w+)"\s*:\s*\[', text)
    if not m:
        return None
    body = text[m.end():]
    if body.lstrip().startswith('"'):                 # a list of words: the finished ones
        words = re.findall(r'\s*("(?:[^"\\\n]|\\.)*")\s*,', body)
        try:
            return {m.group(1): [json.loads(w) for w in words]} if words else None
        except ValueError:
            return None
    cut = body.rfind("}")
    while cut > 0:
        try:
            return {m.group(1): json.loads("[" + body[:cut + 1] + "]")}
        except ValueError:
            cut = body.rfind("}", 0, cut)
    return None


def rows(data, key: str) -> list[dict]:
    """The list of objects the model was asked for, whatever it actually returned
    (a bare list, a number, a string, null …). Never raises."""
    if isinstance(data, dict):
        data = data.get(key)
    return [d for d in data if isinstance(d, dict)] if isinstance(data, list) else []


def norm_id(value, prefix: str) -> str:
    """Models return ids as "r12", "R12 ", "12" or 12 — all mean r12."""
    s = re.sub(r"[^a-z0-9]", "", str(value).lower())
    return prefix + s if s.isdigit() else s


# --------------------------------------------------------------- backends
def _headers(llm: dict) -> dict:
    if llm["provider"] == "anthropic":
        return {"x-api-key": llm["api_key"], "anthropic-version": "2023-06-01"}
    return {"Authorization": f"Bearer {llm['api_key']}"} if llm["api_key"] else {}


RETRY_STATUS = {408, 425, 429, 500, 502, 503, 504, 529}    # busy, restarting, rate-limited
RETRY_WAITS = (2, 6, 15)


def _post(client: httpx.Client, url: str, headers: dict, body: dict) -> dict:
    """POST with some patience: a busy or restarting model server, or one dropped
    connection, must not end a two-hour run."""
    timeouts = 0
    for i in range(len(RETRY_WAITS) + 1):
        last = i == len(RETRY_WAITS)
        try:
            r = _send(client, url, headers, body)
        except httpx.TimeoutException as e:
            timeouts += 1
            if timeouts > 1 or last:           # one second chance, not four ten-minute waits
                raise LLMError("The model did not answer in time (tried twice). Check that the model server is "
                               "running, or raise the timeout.") from e
            continue
        except httpx.TransportError as e:
            if last:
                raise LLMError(f"Cannot reach the model server at {url} ({type(e).__name__}).") from e
            _pause(RETRY_WAITS[i])
            continue
        fault = explain(r.status_code, r.text, str(body.get("model") or "")) if r.status_code >= 400 else None
        if fault is not None and fault.kind:   # a model that cannot be started is not started by asking again
            raise fault
        if r.status_code in RETRY_STATUS and not last:
            try:
                wait = min(60.0, float(r.headers.get("retry-after", "")))
            except ValueError:
                wait = RETRY_WAITS[i]
            _pause(wait)
            continue
        if fault is not None:
            raise fault
        try:
            data = r.json()
        except ValueError as e:
            raise LLMError(f"The model server sent something that is not JSON: {r.text[:120]!r}") from e
        if not isinstance(data, dict):
            raise LLMError(f"Unexpected answer from the model server: {str(data)[:120]!r}")
        return data
    raise LLMError("The model server could not be reached.")     # not reached; keeps the type checker honest


# Newer Claude models refuse `temperature`, and several of them think before they answer; the thinking
# counts against the length allowed for the answer. Which models these are is learnt from the refusal,
# not from a list of names, which the next model would make out of date.
THINKING_ROOM = 12000
_NO_TEMPERATURE: set[tuple[str, str]] = set()      # (address, model) that has refused it, while GRETA runs


def _post_anthropic(client: httpx.Client, base: str, headers: dict, body: dict) -> dict:
    """POST to Anthropic's interface. Temperature 0 keeps the answers as steady as the model allows;
    a model that will not take it is asked without it, and given room to think."""
    key, url = (base, body["model"]), f"{base}/v1/messages"
    if key not in _NO_TEMPERATURE:
        try:
            return _post(client, url, headers, body)
        except LLMError as e:
            if e.kind or "temperature" not in e.raw.lower():
                raise
        _NO_TEMPERATURE.add(key)
    body.pop("temperature")
    body["max_tokens"] += THINKING_ROOM
    return _post(client, url, headers, body)


def _complete(settings: dict, role: str, system: str, user: str, max_tokens: int,
              image: bytes | None = None, as_json: bool = True, info: dict | None = None) -> str:
    """One question, one answer. With no `system` the question goes alone. `image` (a PNG) goes with the question to a model that can
    read pictures; `as_json=False` asks for plain text. `info["cut"]` is set when the model
    was stopped at `max_tokens`, or declined, instead of finishing."""
    info = info if info is not None else {}
    llm = settings["llm"]
    model = model_for(settings, role)
    if not model:
        raise LLMError("No model configured — set one on the Settings page.")
    base = llm["base_url"].rstrip("/")
    b64 = base64.b64encode(image).decode() if image else ""
    with httpx.Client(timeout=llm["timeout_s"]) as client:
        h = _headers(llm)
        if llm["provider"] == "ollama":
            ask = {"role": "user", "content": user, **({"images": [b64]} if image else {})}
            body = {"model": model, "stream": False, "think": False, **({"format": "json"} if as_json else {}),
                    "messages": [*([{"role": "system", "content": system}] if system else []), ask],
                    "options": {"temperature": 0, "num_ctx": 12288, "num_predict": max_tokens}}
            try:
                data = _post(client, f"{base}/api/chat", h, body)
            except LLMError as e:
                if e.kind or "think" not in e.raw.lower():     # only a server that does not know "think"
                    raise
                body.pop("think")
                data = _post(client, f"{base}/api/chat", h, body)
            info["cut"] = data.get("done_reason") == "length"
            msg = data.get("message")
            return str(msg.get("content") or "") if isinstance(msg, dict) else ""
        if llm["provider"] == "anthropic":
            content = ([{"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": b64}},
                        {"type": "text", "text": user}] if image else user)
            body = {"model": model, "max_tokens": max_tokens, "temperature": 0,
                    **({"system": system} if system else {}), "messages": [{"role": "user", "content": content}]}
            data = _post_anthropic(client, base, h, body)
            info["cut"] = data.get("stop_reason") in ("max_tokens", "refusal")
            blocks = data.get("content")
            return "".join(str(b.get("text") or "") for b in blocks if isinstance(b, dict)) if isinstance(blocks, list) else ""
        content = ([{"type": "text", "text": user},
                    {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}}] if image else user)
        body = {"model": model, "temperature": 0, "max_tokens": max_tokens,
                **({"response_format": {"type": "json_object"}} if as_json else {}),
                "messages": [*([{"role": "system", "content": system}] if system else []),
                             {"role": "user", "content": content}]}
        try:
            data = _post(client, f"{base}/chat/completions", h, body)
        except LLMError as e:
            if e.kind or "response_format" not in body:
                raise
            body.pop("response_format")
            data = _post(client, f"{base}/chat/completions", h, body)
        try:
            info["cut"] = data["choices"][0].get("finish_reason") == "length"
            return data["choices"][0]["message"]["content"] or ""
        except (KeyError, IndexError, TypeError, AttributeError) as e:
            raise LLMError(f"Unexpected answer from the model server: {str(data)[:160]!r}") from e


# ------------------------------------------------------------------ stats
def _record(settings: dict, role: str, chars: int, secs: float, kind: str = "") -> None:
    """`kind` keeps a measure of its own, e.g. "picture": seconds per picture read (two to a page), not per character."""
    with _stats_lock:
        try:
            st = json.loads(STATS_PATH.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            st = {}
        if not isinstance(st, dict):
            st = {}
        key = f"{settings['llm']['provider']}|{model_for(settings, role)}" + (f"|{kind}" if kind else "")
        e = st.get(key)
        if not (isinstance(e, dict) and all(isinstance(e.get(k), (int, float)) for k in ("calls", "chars", "secs"))):
            e = st[key] = {"calls": 0, "chars": 0, "secs": 0.0}
        e["calls"] += 1
        e["chars"] += chars
        e["secs"] += secs
        try:
            STATS_PATH.parent.mkdir(parents=True, exist_ok=True)
            write_text_atomic(STATS_PATH, json.dumps(st))
        except OSError:
            pass                      # speed statistics are a convenience, never a reason to stop


def seconds_per_1k_chars(settings: dict, role: str) -> tuple[float, bool]:
    """(rate, measured). Falls back to a conservative default until calibrated."""
    try:
        st = json.loads(STATS_PATH.read_text(encoding="utf-8"))
        e = st.get(f"{settings['llm']['provider']}|{model_for(settings, role)}")
        if e and e["calls"] >= 3 and e["chars"] > 0:
            return e["secs"] / (e["chars"] / 1000), True
    except (OSError, ValueError, KeyError, TypeError, AttributeError, ZeroDivisionError):
        pass
    return (1.5 if settings["llm"]["provider"] != "ollama" else 6.0), False


def seconds_per_picture(settings: dict) -> tuple[float, bool]:
    """(seconds one reading of a scanned page takes the model, measured). A page is read twice:
    the caller counts both."""
    try:
        e = json.loads(STATS_PATH.read_text(encoding="utf-8")).get(f"{settings['llm']['provider']}|{model_for(settings, 'ocr')}|picture")
        if e and e["calls"] >= 3 and e["secs"] > 0:
            return e["secs"] / e["calls"], True
    except (OSError, ValueError, KeyError, TypeError, AttributeError, ZeroDivisionError):
        pass
    return (8.0 if settings["llm"]["provider"] != "ollama" else 12.0), False


# ----------------------------------------------------------------- public
def call_json(role: str, system: str, user: str, *, settings: dict | None = None,
              max_tokens: int = 3000, reuse: bool = True) -> Any | None:
    """Return parsed JSON (cached) or None if the model's output is unusable.

    Transport/config errors raise LLMError; unparseable output returns None so
    a re-run can retry it (failures are never cached). `reuse=False` asks the
    model again even when an answer to the same question is stored.
    """
    settings = settings or load_settings()
    key = cache_key(settings, role, system, user)
    cp = _cache_path(key)
    if reuse and cp.exists():
        try:
            return json.loads(cp.read_text(encoding="utf-8"))
        except ValueError:
            pass
    for attempt in range(2):
        t0 = time.time()
        try:
            # At temperature 0 an identical retry would likely fail identically — the second
            # attempt gets twice the room for the answer instead (a model asked without
            # temperature gets THINKING_ROOM on top, both times: `_post_anthropic`).
            raw = _complete(settings, role, system, user, max_tokens * (attempt + 1))
        except httpx.HTTPError as e:
            raise LLMError(f"Connection problem: {e}") from e
        _record(settings, role, len(system) + len(user), time.time() - t0)
        data = parse_json(raw)
        if data is not None:
            try:
                write_text_atomic(cp, json.dumps(data))
            except OSError:
                pass                  # a full or read-only disk costs the cache, not the answer
            return data
    return None


# ------------------------------------------------------- reading pictures
# What a model is asked when it reads a scanned page. Part of `reader_tag`: change the
# words and the pages are read again.
READ_SYSTEM = ("You copy out the text of a scanned page. Write exactly the words that are on the page, in reading "
               "order, line by line. Do not correct, complete, translate, summarise, explain or describe anything. "
               "Leave out stamps, signatures, logos and pictures. Where a word cannot be read, write [?] in its "
               "place. If the page has no readable text, write only: NO TEXT")
READ_USER = "Copy out the text of this page."
READ_VERSION = 1


def reader_tag(settings: dict) -> str:
    """Who reads the scanned pages, and with which instruction — readings by different
    readers are kept apart."""
    payload = json.dumps([READ_VERSION, settings["llm"]["provider"], model_for(settings, "ocr"), READ_SYSTEM, READ_USER])
    return hashlib.sha256(payload.encode()).hexdigest()[:12]


def plain(text: str) -> str:
    """A model's plain-text answer without its thinking, code fences or the NO TEXT mark."""
    text = re.sub(r"<think>.*?</think>", "", text or "", flags=re.S).strip()
    text = re.sub(r"^```[a-z]*\s*|\s*```$", "", text).strip()
    return "" if re.fullmatch(r"\W*no text\W*", text, flags=re.I) else text


def read_picture(png: bytes, *, settings: dict | None = None, max_tokens: int = 4000, info: dict | None = None) -> str:
    """What the model reads on a picture of a page ('' = it sees no text there). Not
    stored here: the caller keeps the readings with the document. `info["cut"]` tells
    that the model did not stop by itself — it ran on or declined, which is not a reading;
    `info["raw"]` is the answer as the model gave it. Raises LLMError."""
    settings = settings or load_settings()
    info = info if info is not None else {}
    t0 = time.time()
    try:
        raw = _complete(settings, "ocr", READ_SYSTEM, READ_USER, max_tokens, image=png, as_json=False, info=info)
    except httpx.HTTPError as e:
        raise LLMError(f"Connection problem: {e}") from e
    _record(settings, "ocr", 0, time.time() - t0, kind="picture")
    info["raw"] = raw
    return plain(raw)


def look_json(role: str, question: str, png: bytes, *, settings: dict, max_tokens: int = 300) -> Any | None:
    """A question about a picture, answered in JSON (None: the answer cannot be used). Not
    stored here: the caller keeps the answers with the document. Raises LLMError."""
    t0 = time.time()
    try:
        raw = _complete(settings, role, "", question, max_tokens, image=png)
    except httpx.HTTPError as e:
        raise LLMError(f"Connection problem: {e}") from e
    _record(settings, role, 0, time.time() - t0, kind="page")
    return parse_json(raw)


def seconds_per_page_look(settings: dict, role: str = "extract") -> float:
    """Seconds one such question takes the model: measured, or a rough default."""
    try:
        e = json.loads(STATS_PATH.read_text(encoding="utf-8")).get(f"{settings['llm']['provider']}|{model_for(settings, role)}|page")
        if e and e["calls"] >= 3 and e["secs"] > 0:
            return e["secs"] / e["calls"]
    except (OSError, ValueError, KeyError, TypeError, AttributeError, ZeroDivisionError):
        pass
    return 4.0 if settings["llm"]["provider"] != "ollama" else 6.0


def sees_pictures(llm: dict, model: str) -> bool | None:
    """Does the model say it can read pictures? Only Ollama tells; None = cannot be known
    in advance (the test with a real picture decides)."""
    if llm["provider"] != "ollama" or not model:
        return None
    try:
        with httpx.Client(timeout=10) as c:
            r = c.post(f"{llm['base_url'].rstrip('/')}/api/show", json={"model": model})
            r.raise_for_status()
            caps = r.json().get("capabilities")
        return ("vision" in caps) if isinstance(caps, list) else None
    except (httpx.HTTPError, ValueError, TypeError, AttributeError):
        return None


def model_details(llm: dict, model: str) -> dict | None:
    """What the service says of a model: family, parameter size, quantization. Only Ollama
    tells; None when it cannot be asked or does not answer (the report says so)."""
    if llm.get("provider") != "ollama" or not model:
        return None
    try:
        with httpx.Client(timeout=5) as c:
            r = c.post(f"{llm['base_url'].rstrip('/')}/api/show", json={"model": model})
            r.raise_for_status()
            d = r.json().get("details") or {}
        return {k: str(d[k]) for k in ("family", "parameter_size", "quantization_level") if d.get(k)} or None
    except (httpx.HTTPError, ValueError, TypeError, AttributeError):
        return None


# ------------------------------------------------------- settings helpers
RECOMMENDED_READER = "maternion/LightOnOCR-2:1b"     # small, made for reading pages; a name Ollama can fetch


def vision_models(llm: dict, models: list[str]) -> list[str] | None:
    """Those of `models` that say they can read pictures. None when that cannot be known:
    only Ollama tells."""
    if llm["provider"] != "ollama":
        return None
    said = [(m, sees_pictures(llm, m)) for m in models]
    if models and all(s is None for _m, s in said):
        return None                                   # an old server that does not say
    return [m for m, s in said if s]


def ask_json(role: str, system: str, user: str, *, settings: dict, max_tokens: int = 900) -> Any | None:
    """One question of a conversation → parsed JSON, or None when the answer cannot be used. Nothing
    is kept: neither the answer nor the time it took, which would skew the estimates of a run."""
    for attempt in (1, 2):
        try:
            data = parse_json(_complete(settings, role, system, user, max_tokens * attempt))
        except httpx.HTTPError as e:
            raise LLMError(f"Connection problem: {e}") from e
        if data is not None:
            return data
    return None


SEARCH_MODEL = "nomic-embed-text"       # small, searches by meaning in a conversation; a name Ollama can fetch


def embed(settings: dict, model: str, texts: list[str]) -> list[list[float]]:
    """The meaning of each text as numbers, from a model made for that, at the configured service."""
    llm = settings["llm"]
    base = llm["base_url"].rstrip("/")
    out: list[list[float]] = []
    try:
        with httpx.Client(timeout=llm["timeout_s"]) as c:
            for i in range(0, len(texts), 32):
                body = {"model": model, "input": texts[i:i + 32]}
                url = f"{base}/api/embed" if llm["provider"] == "ollama" else f"{base}/embeddings"
                data = _post(c, url, _headers(llm), body)
                got = data["embeddings"] if llm["provider"] == "ollama" else \
                    [x["embedding"] for x in sorted(data["data"], key=lambda x: x.get("index", 0))]
                if len(got) != len(body["input"]):
                    raise LLMError(f"{model} answered for {len(got)} of {len(body['input'])} texts")
                out += got
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as e:
        raise LLMError(f"{model}: {type(e).__name__}: {e}") from e
    return out


def list_models(llm: dict) -> list[str]:
    base = llm["base_url"].rstrip("/")
    try:
        with httpx.Client(timeout=10) as c:
            if llm["provider"] == "ollama":
                r = c.get(f"{base}/api/tags")
                r.raise_for_status()
                return sorted(m["name"] for m in r.json().get("models", []))
            if llm["provider"] == "anthropic":
                r = c.get(f"{base}/v1/models", headers=_headers(llm))
                r.raise_for_status()
                return [m["id"] for m in r.json().get("data", [])]
            r = c.get(f"{base}/models", headers=_headers(llm))
            r.raise_for_status()
            return sorted(m["id"] for m in r.json().get("data", []))
    except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError) as e:
        raise LLMError(f"{type(e).__name__}: {e}") from e


TEST_ROOM = 1000                     # the answer asked for is a few words; some models think first


def test_connection(settings: dict) -> list[float]:
    """Ask each of the two models for a tiny answer: the one that reads the documents, then
    the one that judges and summarises (once, when they are the same model). → the seconds each
    took, in that order. Raises with the name of the model that did not answer, or whose answer
    cannot be used."""
    took, asked = [], set()
    for role in ("extract", "reason"):
        model = model_for(settings, role)
        if model in asked:
            continue
        asked.add(model)
        t0 = time.time()
        info: dict = {}
        try:
            answer = _complete(settings, role, "Reply with the JSON object {\"ok\": true}.", "ping", TEST_ROOM, info=info)
            if parse_json(answer) is None:
                raise LLMError(wording.connection_unusable(answer, bool(info.get("cut"))))
        except LLMError as e:
            if e.kind:                         # the sentence names the model already
                raise
            raise LLMError(f"{model}: {e}" if model else str(e), raw=e.raw) from e
        except Exception as e:
            raise LLMError(f"{model}: {e}" if model else str(e)) from e
        took.append(time.time() - t0)
    return took

"""Structured result envelopes + the runner-managed ESR state cache.

The enclave executor returns results as a structured envelope:

    {"ecld": 1, "type": "json"|"text"|"base64", "data": ..., "esr": {...}|null}

A text is an envelope by spec handover.json objects.plaintexts.result: one
JSON text of RFC 8259 with only space, tab, LF and CR around its one value,
no byte order mark, arrays and objects nested at most ENVELOPE_MAX_DEPTH deep
(the outermost at 1), of a member written twice the last, its outermost
value an object whose ecld is a number of value 1. A number is read by its
value from its text, of any length. An envelope of a task's result is bound
to its order where its order_id is a number of the order's value and its
challenge a string equal to the run's enclave challenge, as both
trustedzones read it; nothing else of it is held to anything.
`parse_result_envelope` decodes it (and passes every other text through
untouched), exposing both the typed view and a legacy string view so
existing dApp code that treats results as strings keeps working.

`StateCache` stores the ESR state carried by result envelopes, keyed by
(network, enclave wallet, state key). The runner auto-populates it from every result
and gates reads behind a free on-chain check (`getState` eth_call): while the
cached version is current, a read costs zero orders and zero gas.
"""

import base64
import json
import os
import re
import threading
import time
from decimal import Decimal, InvalidOperation
from typing import Optional

ENVELOPE_MAX_DEPTH = 512
# The digits of a whole number int() reads from its text; a longer one is
# read through Decimal, which int() converts with no bound of digits.
INT_TEXT_DIGITS = 4000
_STRUCTURE = re.compile(r'["\[\]{}]')


class _Number(str):
    """A JSON number's text, kept as it stands."""


def _refused(constant):
    raise ValueError(f"{constant} is no JSON value")


def _whole(text: str) -> int:
    return int(text) if len(text) <= INT_TEXT_DIGITS else int(Decimal(text))


def _value(number) -> Optional[Decimal]:
    """The value a number's text states, None where it is none."""
    try:
        return Decimal(number) if isinstance(number, _Number) else None
    except InvalidOperation:
        return None


def _nested_within(text: str, bound: int) -> bool:
    """Whether no array or object of the JSON text `text` nests deeper than
    `bound`, the outermost at 1; strings are passed over, each to its
    closing quote."""
    depth, at = 0, 0
    while True:
        found = _STRUCTURE.search(text, at)
        if found is None:
            return True
        c = found.group()
        at = found.end()
        if c == '"':
            while True:
                end = text.find('"', at)
                if end < 0:
                    return True
                slashes = end
                while slashes > at and text[slashes - 1] == "\\":
                    slashes -= 1
                at = end + 1
                if (end - slashes) % 2 == 0:
                    break
        elif c in "[{":
            depth += 1
            if depth > bound:
                return False
        else:
            depth -= 1


def envelope_members(raw) -> Optional[dict]:
    """The members of the outermost object of `raw` where it is an envelope
    (module docstring), each number as its text (a str of the class
    _Number); None where it is none."""
    if not isinstance(raw, str) or not _nested_within(raw, ENVELOPE_MAX_DEPTH):
        return None
    try:
        value = json.loads(raw, parse_int=_Number, parse_float=_Number, parse_constant=_refused)
    except ValueError:
        return None
    if not isinstance(value, dict) or _value(value.get("ecld")) != 1:
        return None
    return value


def envelope_bound(members: dict, order_id: int, challenge: str) -> bool:
    """Whether an envelope's members bind it to order `order_id` and the
    run's enclave challenge `challenge`: order_id a number of that value,
    challenge a string equal to it."""
    claimed = members.get("challenge")
    return (_value(members.get("order_id")) == int(order_id) and isinstance(claimed, str)
            and not isinstance(claimed, _Number) and claimed == challenge)


def parse_result_envelope(raw, order_id: Optional[int] = None, challenge: Optional[str] = None):
    """Decode a task result; every text that is no envelope passes through.
    Where `order_id` and `challenge` are given, an envelope is taken only
    where they bind it (envelope_bound).

    Returns a dict:
        is_envelope  True when the result was a structured envelope
        type         "json" | "text" | "base64"
        data         typed value (json -> object, base64 -> bytes, text -> str)
        esr          the envelope's esr attachment (dict) or None
        raw          the exact result string as received
        legacy       the legacy string view (what a string-treating dApp sees)
    """
    out = {
        "is_envelope": False,
        "type": "text",
        "data": raw,
        "esr": None,
        "raw": raw,
        "legacy": raw,
    }
    members = envelope_members(raw)
    if members is None or (order_id is not None and not envelope_bound(members, order_id, challenge)):
        return out
    env = json.loads(raw, parse_int=_whole, parse_constant=_refused)
    rtype = env.get("type", "text")
    rdata = env.get("data")
    out["is_envelope"] = True
    out["esr"] = env.get("esr")
    if rtype == "base64":
        try:
            out["type"] = "base64"
            out["data"] = base64.b64decode(rdata or "")
            out["legacy"] = rdata or ""
        except Exception:
            out["type"] = "text"
            out["data"] = rdata
            out["legacy"] = _text_view(lambda: str(rdata), raw)
    elif rtype == "json":
        out["type"] = "json"
        out["data"] = rdata
        out["legacy"] = _text_view(lambda: json.dumps(rdata, separators=(",", ":")), raw)
    else:
        out["type"] = "text"
        out["data"] = "" if rdata is None else _text_view(lambda: str(rdata), raw)
        out["legacy"] = out["data"]
    return out


def _text_view(view, raw: str) -> str:
    """`view()`, the text a value is shown as; the envelope's text `raw`
    where the value holds a whole number Python does not write as text
    (sys.get_int_max_str_digits)."""
    try:
        return view()
    except ValueError:
        return raw


class StateCache:
    """Pluggable (network, enclave wallet, key) -> state cache.

    Default backend is an in-memory dict; pass `file=` for JSON persistence
    across restarts, or `backend=` with any dict-like object implementing
    __getitem__/__setitem__/__delitem__/__contains__ (plus .keys()) to plug in
    custom storage.

    get, set and invalidate take the network an entry belongs to as
    `network`, and an entry set under one network is found under no other:
    the Enclave State Registry of each network holds its own state for a
    wallet and a key. The runner passes its network's key, <network>_<type>
    in lower case (EthernityCloudRunner._state_network). The backend's key is
    "<network>|<wallet in lower case>|<key>"; without `network` it is
    "<wallet in lower case>|<key>", which the runner neither reads nor writes.
    """

    def __init__(self, backend=None, file=None):
        self._lock = threading.Lock()
        self._file = file
        self._backend = backend if backend is not None else {}
        if file and backend is None:
            try:
                if os.path.exists(file):
                    with open(file, "r", encoding="utf-8") as f:
                        self._backend = json.load(f)
            except Exception:
                self._backend = {}

    @staticmethod
    def _k(wallet, key, network=None):
        entry = f"{(wallet or '').lower()}|{key}"
        return f"{network}|{entry}" if network else entry

    def _persist(self):
        if not self._file:
            return
        try:
            tmp = self._file + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(dict(self._backend), f)
            os.replace(tmp, self._file)
        except Exception:
            pass

    def get(self, wallet, key, network=None):
        k = self._k(wallet, key, network)
        with self._lock:
            entry = self._backend.get(k) if hasattr(self._backend, "get") \
                else (self._backend[k] if k in self._backend else None)
            return dict(entry) if entry else None

    def set(self, wallet, key, state, version, cid, network=None):
        entry = {
            "state": state,
            "version": int(version),
            "cid": cid,
            "wallet": wallet,
            "savedAt": int(time.time()),
        }
        if network:
            entry["network"] = network
        with self._lock:
            self._backend[self._k(wallet, key, network)] = entry
            self._persist()

    def invalidate(self, wallet, key, network=None):
        with self._lock:
            try:
                del self._backend[self._k(wallet, key, network)]
            except KeyError:
                pass
            self._persist()

    def clear(self):
        with self._lock:
            try:
                keys = list(self._backend.keys())
            except Exception:
                keys = []
            for k in keys:
                try:
                    del self._backend[k]
                except KeyError:
                    pass
            self._persist()

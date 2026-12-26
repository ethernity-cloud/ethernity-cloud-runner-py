"""What the end of an order means (spec verdict-word.json ends;
result-fields.json v6.run and v6.limits): one row of data for each task code,
each class of the securelock where the class decides the end (field 17: 0 a
developer's own securelock, 1 a listed default one), each reading of field 20,
the run's block, and each reading of a stored result that fails a test
(stored_result.READ_TESTS). A row states its sentence, who the end lies
with, what is paid, whether the runner sends the task again by itself, and
the ends of verdict-word.json it rests on.

A row gives the end of a program that began and of a result in time. What
was decided is the validators' verdict, which the chain holds (the PoX's
verdictOf, the reader's settlementOf): every refund is the escrow less the
whole hours the order's rows on the chain prove, and a code that pays is
refunded where its result landed past its limit or the validators could not
get its file (ends[25], ends[29]). Where the template's mark decides an end
(47, 59, 62 and 63 are paid whole on a template without it: ends[30] to
ends[32]), the row names both readings.

row_of picks a result's row, in this order: a stored result that fails a
test of its reading; on a network that is not -unsafe, whose validators test
field 20 there, a field 20 outside its form and a field 20 of 0 under a code
other than those of BEFORE_PROGRAM_CODES; a 62 over one of RUN_TEXTS; a 39
or a 47 by the text of its limit; then the code's row, by the class where it
decides. A code without a row (37 among them: no enclave of the release
signs it, ends[9]) is told by its number.

FIXED_TEXTS is the table of the trustedzone's own ends whose field 2 is the
SHA-256 of their text (result-fields.json v6t.field2.fixedTexts): row_of
tells a row by that SHA-256, and result_seal.open_result takes a text of the
table under its code (is_fixed_text) with that SHA-256 as field 2.
"""
import hashlib
from typing import NamedTuple, Optional, Tuple

from .stored_result import field_refusal

REFUNDED = "refunded, less the whole hours the order's rows on the chain prove"
PAID = "paid"
# The codes under which field 20 of 0 stands (result-fields.json v6.run
# members): the ends of the request (6, 7, 32), of its data owner (43) and
# of the validators' key store (47).
BEFORE_PROGRAM_CODES = frozenset({6, 7, 32, 43, 47})
# The texts of a 62 of a program that did not begin in time
# (result-fields.json v6.run.texts), told by field 2.
RUN_TEXTS = (
    "SECURELOCK_SILENT: the securelock wrote no ready object that opens for this order within the wait; nothing "
    "was handed over.",
    "SECURELOCK_SILENT: the securelock marked no run start within the wait.",
    "SECURELOCK_SILENT: the run started after the start allowance.",
)
# The texts of the limits (result-fields.json v6.limits.texts): <p> the
# position of a session's input, a plain decimal below field 8 and below
# INPUT_ROW_BOUND.
ANSWER_LATE = "SESSION_RELAY_FAULT: a finished answer was not on the chain within the limit."
INPUT_LATE = "SESSION_RELAY_FAULT: session input <p> was not delivered within the limit."
ANSWER_UNREAD = "CHAIN_UNAVAILABLE: the limit of a finished answer passed while the chain was not read."
INPUT_UNREAD = "CHAIN_UNAVAILABLE: the limit of session input <p> passed while the chain was not read."
# The input rows of a session a field 2 is held to by position: the first
# 1,024, the rows the validators' members read and no more
# (result-fields.json v6.membersChecks.rowBound, v6.limits.textsRule).
INPUT_ROW_BOUND = 1024
# The text of a 47 where a read of the chain no attempt answered (key-set.json
# readers.trustedzone.ends[4]), and the text the trustedzone signs under code
# 32 where the challenge holds no result key of the form (challenge-blob.json
# trustedzone.texts.noResultKey).
READ_UNANSWERED = "CHAIN_UNAVAILABLE: a read of the chain was not answered by the leave point; the task is not run."
NO_RESULT_KEY_TEXT = ("CONFIG_ERROR: the challenge of a suite-2 order holds no result key of the form; the task is "
                      "not run.")


class FixedText(NamedTuple):
    """An entry of result-fields.json v6t.field2.fixedTexts: a task code and
    the text of an end the trustedzone itself signs under it, or the form of
    one, whose <p> is the position of a session's input row."""
    code: int
    text: Optional[str] = None
    form: Optional[str] = None


# The ends of the trustedzone's own whose field 2 is the SHA-256 of their text
# (result-fields.json v6t.field2.fixedTexts), in the file's order; every other
# result's field 2 is its digest under the result digest key
# (task_digest.result_digest).
FIXED_TEXTS = (
    FixedText(62, text=RUN_TEXTS[0]),
    FixedText(62, text=RUN_TEXTS[1]),
    FixedText(62, text=RUN_TEXTS[2]),
    FixedText(39, text=ANSWER_LATE),
    FixedText(39, form=INPUT_LATE),
    FixedText(47, text=ANSWER_UNREAD),
    FixedText(47, form=INPUT_UNREAD),
    FixedText(47, text=READ_UNANSWERED),
    FixedText(32, text=NO_RESULT_KEY_TEXT),
)
# The codes of a failure of the program or of its request that is paid.
PROGRAM_CODES = tuple(range(1, 9)) + tuple(range(21, 33)) + (35, 36, 38, 60)
# The readings of a stored result whose test the validators waive on an
# -unsafe network (session-rows.json suite2Starts; result-fields.json
# v6t.readers, v6.run.members waived).
WAIVED_TESTS = ("signer", "form", "tag", "fields")


class Row(NamedTuple):
    """An end: its name; the task codes it holds (none for a reading of the
    stored result or of field 20); the class it holds (None: every class);
    who it lies with; what is paid; whether the order's work is paid whole
    on every reading; whether the runner sends the task again by itself;
    the indexes of verdict-word.json ends it rests on; its sentence."""
    name: str
    codes: Tuple[int, ...]
    sl_class: Optional[int]
    lies_with: str
    pays: str
    paid: bool
    sent_again: bool
    ends: Tuple[int, ...]
    sentence: str


ROWS = (
    Row("success", (0,), None, "nobody", PAID, True, False, (0,), "The program ran and the result is its own."),
    Row("program", PROGRAM_CODES, None, "the program or its request", PAID, True, False, (0,),
        "The program or its request failed: the result holds its error report."),
    Row("declared", (34,), None, "the request", PAID, True, False, (0,),
        "The program made more saves than its request declared: its text counts them; a request declares them as "
        "commits and new_keys."),
    Row("tooLarge", (61,), None, "the program", PAID, True, False, (0,),
        "The program's answer is longer than the enclave hands on (8,388,608 bytes)."),
    Row("timeout", (33,), 0, "the program", PAID, True, False, (0, 5),
        "The program ran to the order's end without a result."),
    Row("timeoutDefault", (33,), 1, "the program, or the node where it ended before its time",
        f"paid; {REFUNDED} where it ended before its time (early33 of the network's PoxMatching)", False, False,
        (0, 4), "The program ran to the order's end without a result."),
    Row("signatureCustom", (20,), 0, "the developer's securelock", PAID, True, False, (5,),
        "An object between the two enclaves did not open."),
    Row("signatureDefault", (20,), 1, "the node", REFUNDED, False, True, (4,),
        "An object between the two enclaves did not open."),
    Row("silentCustom", (62,), 0, "the developer's securelock", f"{PAID}, on a template without the mark too", True,
        False, (5, 32), "The securelock fell silent."),
    Row("silentDefault", (62,), 1, "the node or the network's RPC",
        f"{REFUNDED}, or billed to field 15; paid whole on a template without the mark", False, False, (4, 7, 32),
        "The securelock fell silent."),
    Row("lateStart", (62,), None, "the node", REFUNDED, False, False, (21, 22),
        "The program did not begin in time: refunded."),
    Row("answerLate", (39,), None, "the node", REFUNDED, False, True, (23,),
        "The node missed a time limit (a message or an answer): refunded."),
    Row("inputLate", (39,), None, "the node, or the requester where nobody could get the input's file",
        f"{REFUNDED}; paid to field 16 where the validators could not get the input's file", False, True, (23, 26),
        "The node missed a time limit (a message or an answer): refunded."),
    Row("relay", (39,), None, "the node", REFUNDED, False, True, (3, 28),
        "The node missed a time limit (a message or an answer): refunded."),
    Row("cas", (40,), None, "the node", REFUNDED, False, True, (3,),
        "The node's enclave was provisioned by a CAS that failed its attestation."),
    Row("handedOver", (41, 42), None, "a reserved order handed over", PAID, True, False, (0,),
        "The reservation's session was handed over to its next order."),
    Row("terminated", (43,), None, "you: the order was terminated", "paid for the hours served", True, False, (1,),
        "The order was terminated by its data owner."),
    Row("trustedzone", (44,), None, "the node", REFUNDED, False, True, (36,), "The node's trustedzone failed."),
    Row("delivery", (45, 46), None, "the node", REFUNDED, False, True, (3, 36),
        "The node did not deliver the order's payload or input."),
    Row("limitUnread", (47,), None, "the network's RPC or the node", f"{REFUNDED}, or paid in part", False, False,
        (24, 27), "A limit passed while the trustedzone did not read the chain."),
    Row("chain", (47,), None, "the network's RPC or the node",
        f"{REFUNDED}, or billed to field 15; paid whole on a template without the mark", False, False, (3, 6, 30),
        "The trustedzone did not read the chain."),
    Row("outside", (59, 63), None, "a service outside the enclave",
        "billed to field 16, the end of the run; paid whole on a template without the mark", False, False, (8, 31),
        "A service outside the enclave failed the program."),
    Row("noRun", (), None, "the node", REFUNDED, False, True, (0,), "No program was started: refunded."),
    Row("runForm", (), None, "the node", REFUNDED, False, True, (0, 25),
        "The result states its run's block in no form the validators read: refunded."),
    Row("noTransaction", (), None, "the node", REFUNDED, False, True, (11, 33),
        "The node's result carries no transaction of the enclave: refunded."),
    Row("invalid", (), None, "the node", f"{REFUNDED}; the node is banned", False, True, (10, 35),
        "The stored result is not the enclave's result of this order."),
    Row("waived", (), None, "the node", "paid where the validators find nothing else", False, False, (10,),
        "On this -unsafe network the validators test neither the result's signer nor its tag: the order can be "
        "paid, the runner takes no result of it, and the task is not sent again."),
    Row("noCode", (), None, "the node", REFUNDED, False, True, (34,),
        "The enclave's transaction states no task code: refunded."),
    Row("ended", (), None, "the node", REFUNDED, False, True, (14, 16, 17),
        "The order ended without a result."),
)
ROWS_BY_NAME = {row.name: row for row in ROWS}
# The rows a code takes by the text field 2 names (row_of).
TEXT_ROWS = frozenset({"lateStart", "answerLate", "inputLate", "relay", "limitUnread"})
# The readings of a stored result (stored_result.READ_TESTS) by their row.
READING_ROWS = {"notV3": "noTransaction", "noTransaction": "noTransaction", "otherOrder": "invalid",
                "pox": "invalid", "chain": "invalid", "signer": "invalid", "form": "invalid", "tag": "invalid",
                "fields": "runForm", "noCode": "noCode"}


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


RUN_TEXT_DIGESTS = frozenset(_sha256(text) for text in RUN_TEXTS)


def limit_text(field2: str, texts: Tuple[str, str], inputs: Optional[int]) -> Optional[str]:
    """Which of `texts` (an answer's fixed text, an input's form) field 2 is
    the SHA-256 of: "answer", "input" for the form at a position below the
    smaller of `inputs` (field 8) and INPUT_ROW_BOUND, else None."""
    answer, form = texts
    if field2 == _sha256(answer):
        return "answer"
    for position in range(min(inputs or 0, INPUT_ROW_BOUND)):
        if field2 == _sha256(form.replace("<p>", str(position))):
            return "input"
    return None


def is_fixed_text(text: str, code: Optional[int]) -> bool:
    """Whether `text` is the text of an entry of FIXED_TEXTS under `code`, or
    its form with <p> a plain decimal (stored_result.field_refusal: no
    leading zero) below INPUT_ROW_BOUND."""
    for entry in FIXED_TEXTS:
        if entry.code != code:
            continue
        if entry.text is not None:
            if text == entry.text:
                return True
            continue
        head, tail = entry.form.split("<p>")
        if (len(text) > len(head) + len(tail) and text.startswith(head) and text.endswith(tail)
                and field_refusal(text[len(head):len(text) - len(tail)], INPUT_ROW_BOUND - 1) is None):
            return True
    return False


def row_of(reading: Optional[str], code: Optional[int], sl_class: Optional[int], run, field2: str,
           inputs: Optional[int], unsafe: bool) -> Optional[Row]:
    """The row of a result (module docstring): `reading` the first test of
    its stored result that fails (None: none); `code` its task code;
    `sl_class` field 17 (None where it states none, read as a developer's
    securelock); `run` field 20 (an int, or a stored_result.FieldRefused);
    `field2` the SHA-256 of its text; `inputs` field 8; `unsafe` whether the
    network is an -unsafe one. None for a code without a row."""
    if reading is not None:
        if unsafe and reading in WAIVED_TESTS:
            return ROWS_BY_NAME["waived"]
        return ROWS_BY_NAME[READING_ROWS[reading]]
    if not unsafe:
        if not isinstance(run, int):
            return ROWS_BY_NAME["runForm"]
        if run == 0 and code not in BEFORE_PROGRAM_CODES:
            return ROWS_BY_NAME["noRun"]
    if code == 62 and field2 in RUN_TEXT_DIGESTS:
        return ROWS_BY_NAME["lateStart"]
    if code == 39:
        kind = limit_text(field2, (ANSWER_LATE, INPUT_LATE), inputs)
        return ROWS_BY_NAME[{"answer": "answerLate", "input": "inputLate"}.get(kind, "relay")]
    if code == 47 and limit_text(field2, (ANSWER_UNREAD, INPUT_UNREAD), inputs) is not None:
        return ROWS_BY_NAME["limitUnread"]
    held = 1 if sl_class == 1 else 0
    return next((row for row in ROWS if code in row.codes and row.name not in TEXT_ROWS
                 and row.sl_class in (None, held)), None)


def told(row: Optional[Row], order_id: int, code: Optional[int], name: Optional[str]) -> str:
    """What the runner tells of an order's end by its row."""
    head = f"Order {order_id}" + ("" if code is None else f", task code {code} ({name})")
    decided = (f"The validators' verdict decides what is paid: settlement({order_id}) reads it (the PoX's "
               "verdictOf and the reader's settlementOf).")
    if row is None:
        return f"{head}: this release holds no row of the code. {decided}"
    again = "The task is sent again as a new request." if row.sent_again else "The task is not sent again."
    return f"{head}: {row.sentence} It lies with {row.lies_with}; the order is {row.pays}. {again} {decided}"

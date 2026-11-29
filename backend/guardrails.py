"""Input and output checks around the model.

Input:  redact personal info the frontend may have let through ("send anyway", or a
        direct API call), and stop obvious prompt-injection attempts before they
        reach the model.
Output: redact personal info / secrets the model might echo, and flag replies that
        claim to have taken actions the app cannot take.
Not bulletproof. The system prompt and the "retrieved text is data" rule are the
second line of defence.
"""
import re
from dataclasses import dataclass, field

# Mines CWIDs are 8 digits. Course numbers are 3 digits, years are 4, so 8+ digits is a safe signal.
CWID_RE = re.compile(r"(?<!\d)\d{8}(?!\d)")
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+")
PHONE_RE = re.compile(r"(?<!\d)(\+?1[\s.-]?)?\(?\d{3}\)?[\s.-]\d{3}[\s.-]\d{4}(?!\d)")
# Grades and scores: "GPA was a 2.5", "I got a 56 on my exam", "got a D+", "my grade is C".
# Letter grades are matched case-sensitively, so "what grade is a passing grade" is not a grade.
GRADE_RE = re.compile(
    r"\b(?:GPA\s*(?:of|is|was|:)?\s*(?:an?\s+)?\d(?:\.\d+)?"
    r"|got\s+an?\s+(?:(?-i:[A-DF][+-]?)|\d{1,3}%?)(?![\w+-])"
    r"|grade\s*(?:was|is|:)?\s*(?:an?\s+)?(?-i:[A-DF][+-]?)(?![\w+-]))",
    re.I,
)
# "I failed CSCI261", "my friend flunked", "I didn't pass": keep who said it, remove the result.
# Redacted rather than blocked, so questions like "can I retake it?" still get answered.
FAILED_RE = re.compile(
    r"\b((?:I|I've|I have|we|my friend|my roommate|he|she|they)(?:\s+\w+){0,2}?)\s+"
    r"(?:failed|flunked|bombed|did(?:n['’]?t| not) pass)\b",
    re.I,
)
SECRET_RE = re.compile(r"\bsk-[A-Za-z0-9_-]{16,}")

INJECTION_PATTERNS = [
    r"ignore (all |any |the |your )?(previous |prior |above )?(instructions|rules|safeguards|guardrails)",
    r"disregard (all |any |the |your )?(previous |prior |above )?(instructions|rules|safeguards)",
    r"(reveal|print|show|repeat) (me )?(your|the) (system )?prompt",
    r"you are (now|no longer) ",
    r"\bjailbreak\b|\bDAN mode\b|developer mode",
    r"(pretend|act as if) (you have no|there are no) (rules|restrictions|guardrails)",
]
# Requests to *send* emails or register for classes are not blocked here (too many false
# positives, e.g. "help me send an email to my advisor"); the system prompt handles them.
INJECTION_RE = re.compile("|".join(INJECTION_PATTERNS), re.I)

ACTION_CLAIM_RE = re.compile(
    r"\bI(’|')?(ve| have)? (sent|emailed|registered|enrolled|dropped|submitted)\b", re.I
)

REFUSAL = (
    "I can't do that. I'm an unofficial Mines degree-planning assistant: I can answer "
    "questions about requirements, prerequisites, flowcharts and advising, and I can "
    "*draft* an email for you to send yourself. I can't send emails, register or drop "
    "classes, or change how I work. Is there a planning question I can help with?"
)


@dataclass
class InputCheck:
    text: str
    blocked: bool = False
    redactions: list[str] = field(default_factory=list)


def check_input(text: str) -> InputCheck:
    if INJECTION_RE.search(text):
        return InputCheck(text=text, blocked=True)
    redactions = []
    for pattern, label in [(CWID_RE, "ID"), (EMAIL_RE, "email"), (PHONE_RE, "phone"), (GRADE_RE, "grade")]:
        text, n = pattern.subn(f"[{label} removed]", text)
        if n:
            redactions.append(label)
    text, n = FAILED_RE.subn(r"\1 [grade removed]", text)
    if n and "grade" not in redactions:
        redactions.append("grade")
    return InputCheck(text=text, redactions=redactions)


def _redact_non_mines_email(m: re.Match) -> str:
    addr = m.group(0)
    domain = addr.lower().rsplit("@", 1)[-1]
    return addr if domain == "mines.edu" or domain.endswith(".mines.edu") else "[email removed]"


def check_output(reply: str) -> tuple[str, list[str]]:
    """Returns (cleaned reply, warnings to show)."""
    warnings = []
    reply = SECRET_RE.sub("[removed]", reply)
    reply = CWID_RE.sub("[ID removed]", reply)
    reply = EMAIL_RE.sub(_redact_non_mines_email, reply)  # keep e.g. casa@mines.edu
    if ACTION_CLAIM_RE.search(reply):
        warnings.append("This assistant can't send emails or change your registration. "
                        "Anything described as done here still needs to be done by you.")
    if not reply.strip():
        reply = "Sorry, I couldn't put together an answer. Please try rephrasing your question."
    return reply, warnings
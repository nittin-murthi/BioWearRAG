# Simple keyword-based context filters for ECG relevance (permissive)

POWER_KEEP_KEYWORDS = [
    "ecg",
    "signal",
    "typical",
    "low power",
    "quiescent",
    "supply current",
]

POWER_REJECT_KEYWORDS = [
    "shutdown",
    "test mode",
    "buffer only",
    "internal amplifier",
]

BANDWIDTH_KEEP_KEYWORDS = [
    "ecg",
    "filter",
    "signal",
    "typical",
    "low power",
    "bandwidth",
    "high-pass",
    "low-pass",
]

BANDWIDTH_REJECT_KEYWORDS = [
    "shutdown",
    "test mode",
    "buffer only",
    "internal amplifier",
    "gain bandwidth",
    "gbw",
    "op amp",
]


def _context_status(page_text: str | None, keep_keywords: list[str], reject_keywords: list[str]) -> str:
    """
    Return one of: "keep", "reject", "unknown".
    """
    if not page_text:
        return "unknown"

    text = page_text.lower()
    if any(k in text for k in keep_keywords):
        return "keep"
    if any(k in text for k in reject_keywords):
        return "reject"
    return "unknown"


def power_context_status(page_text: str | None) -> str:
    return _context_status(page_text, POWER_KEEP_KEYWORDS, POWER_REJECT_KEYWORDS)


def bandwidth_context_status(page_text: str | None) -> str:
    return _context_status(page_text, BANDWIDTH_KEEP_KEYWORDS, BANDWIDTH_REJECT_KEYWORDS)


def is_ecg_relevant_power(page_text: str) -> bool:
    return power_context_status(page_text) == "keep"


def is_ecg_relevant_bandwidth(page_text: str) -> bool:
    return bandwidth_context_status(page_text) == "keep"

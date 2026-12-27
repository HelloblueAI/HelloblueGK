"""Documented upper bounds for Guardian explanations and prompt bundles."""

MAX_EXPLANATION_CLAIMS = 1000
MAX_ASSERTIONS_PER_CLAIM = 16
MAX_CLAIM_TEXT_CHARS = 8192
MAX_EVIDENCE_REFS_PER_CLAIM = 1000
MAX_ASSERTION_TEXT_CHARS = 2048
MAX_EXPLANATION_JSON_CHARS = 2 * 1024 * 1024
MAX_PROVIDER_NAME_CHARS = 128
MAX_PROMPT_BUNDLE_BYTES = 256 * 1024


def explanation_limits() -> dict[str, int]:
    return {
        "max_claims": MAX_EXPLANATION_CLAIMS,
        "max_assertions_per_claim": MAX_ASSERTIONS_PER_CLAIM,
        "max_claim_text_chars": MAX_CLAIM_TEXT_CHARS,
        "max_evidence_refs_per_claim": MAX_EVIDENCE_REFS_PER_CLAIM,
        "max_assertion_text_chars": MAX_ASSERTION_TEXT_CHARS,
        "max_explanation_json_chars": MAX_EXPLANATION_JSON_CHARS,
    }

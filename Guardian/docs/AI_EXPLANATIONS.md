# GK Guardian Phase 3, 3.1 and 3.2 — Evidence-Grounded Explanations

## Architecture

Guardian first runs its existing deterministic verification. Phase 3 adds an
optional, read-only explanation layer after that verification finishes.
The verifier, assessment, and policy modules remain authoritative and do not
depend on the explanation layer.

1. `explanation_models.py` extracts a deterministic catalog of `EvidenceAnchor`
   entries from the existing `GuardianReport` (also available as
   `VerificationReport` in this module). Anchors cover the overall verdict,
   the three assessment axes, provenance, data origin, every finding,
   benchmarks and metrics, and verified, failed, or missing artifacts.
   Anchor IDs are stable for an unchanged report, for example `verdict`,
   `assessment:evidence_completeness`, `finding:missing:0`, `metric:0:0`,
   and `artifact:0`.
2. `explainer.py` defines the provider-neutral `ExplanationProvider` protocol
   and the default `DeterministicOfflineExplainer`. The offline explainer
   produces an executive summary, an assessment breakdown, findings and gaps,
   recorded evidence, caveats, and human-review actions.
3. `grounding.py` independently validates the result against the original
   report, whether the candidate came from the built-in explainer or an
   external provider.
4. Only a grounded explanation is rendered to JSON or Markdown. Both formats
   include a disclaimer stating that the deterministic report is authoritative.

Every `ExplanationClaim` contains one or more `evidence_refs` identifying
anchors in that report. A claim may also contain structured `assertions`,
each with a `field` and `value`, which must match the cited evidence.
The explanation is bound to the report by a SHA-256 fingerprint.

The implementation uses only the Python 3.12+ standard library. Guardian
bundles no LLM and makes no network calls.

## CLI usage

Run from the repository root:

```bash
D=Guardian/examples/external_steel_beam
PYTHONPATH=Guardian/src python3 -m gk_guardian verify "$D/steel_beam_results.csv" \
  --metadata "$D/steel_beam_metadata.json" \
  --artifacts-dir "$D" \
  --policy "$D/steel_beam_policy.json" \
  --explain-markdown /tmp/steel-explanation.md \
  --explain-json /tmp/steel-explanation.json \
  --prompt-bundle /tmp/steel-prompt.json
```

| Flag | Behavior |
| --- | --- |
| `--explain` | Generate an offline explanation. With Markdown output, append it to the normal report. With `--format json`, keep the normal JSON report on stdout and write the explanation JSON to stderr. |
| `--explain-markdown PATH` | Write the Markdown explanation to a separate file. |
| `--explain-json PATH` | Write the JSON explanation to a separate file. |
| `--prompt-bundle PATH` | Export a provider-neutral prompt bundle as JSON. This alone does not generate an explanation. |

All flags are off by default. Without them, existing output and exit codes are
unchanged. When an explanation file is requested, `--explain` does not also
print a duplicate explanation to stdout.

The new output paths use the same overwrite protection as `--json-out` and
`--md-out`: they cannot overwrite the input report, metadata, policy, referenced
evidence, files inside the artifacts directory, or another output. Resolved
paths, symbolic links, and hard links are checked before any output is written.

Successful explanations preserve the verification exit code (`0`, `1`, or `2`).
An unsafe output path returns `1`. If an explanation is rejected, a previously
successful verification exit code becomes `1`; existing nonzero verification
exit codes are preserved.

## Grounding invariants

`validate_explanation_grounding(report, explanation)` returns a
`GroundingValidation` with `grounded` and a tuple of `GroundingViolation`
entries. It rejects an explanation when:

- A field is malformed, empty, non-printable, or of the wrong type, or the
  payload contains unknown fields or duplicate JSON keys.
- The explanation is bound to a different verification report.
- Its structured fields or recognized prose contradict the overall verdict or
  any assessment axis.
- A claim has no citations, or cites an unknown anchor.
- A claim lacks an approved template, uses a template in the wrong section or
  with incompatible evidence, or differs from the exact canonical rendering.
- A claim refers to an unknown finding code, benchmark, metric, artifact, or
  hash, including through structured assertions.
- Numeric values, labeled metric values, percentages, or units contradict the
  cited evidence. Accepted claims must also use the canonical template rendering.
- It presents simulated, hybrid, or unknown evidence as physical or
  experimental validation, or omits the required data-origin caveat.
- It claims completeness when completeness is `INCOMPLETE` or `UNVERIFIED`,
  or omits the required completeness caveat.
- It omits or dismisses the human-review requirement.
- It omits a descriptive claim for any failed or missing finding, failed metric,
  or assessment axis, or uses recognized language to dismiss or override recorded
  failures or gaps.
- It repeats a claim or exceeds the explanation limits described below.

Required caveats are listed in the prompt bundle under `required_caveats`.
Each must appear as a separate claim with the specified section, exact text,
and citations.

## Fail-closed behavior

`explain_verification_report(report, provider=None, *, allow_external_ai=False, external_ai_config=None)` returns an
`ExplanationResult`:

- `GROUNDED`: `explanation` contains the validated commentary.
- `REJECTED_UNGROUNDED`: `explanation` is `None`, and `violations` records
  the reasons for rejection.

Provider exceptions are recorded as `PROVIDER_ERROR` without exposing the
exception message. Providers receive a deep copy of the report and an immutable
evidence catalog. If a provider modifies its copy, the result is rejected with
`PROVIDER_MUTATION`. The original report is never changed. Rejected text is
not included in JSON or Markdown output, and Guardian does not silently replace
a rejected external explanation with another one.

## Connecting a local or cloud model

### Python provider

Implement `ExplanationProvider` in your own application. The adapter below
accepts a company-provided callable; Guardian does not choose a model, endpoint,
or credential.

```python
import json

from gk_guardian import verify_report_file
from gk_guardian.explainer import (
    build_grounded_prompt_bundle,
    explain_verification_report,
    render_explanation_markdown,
)


class CompanyExplainer:
    name = "company-explainer"
    is_external = True

    def __init__(self, call_model):
        self.call_model = call_model

    def generate(self, report, evidence_catalog):
        bundle = build_grounded_prompt_bundle(report)
        return json.loads(self.call_model(json.dumps(bundle)))


report = verify_report_file("Guardian/examples/cantilever_beam_phase5_ci.json")


def integrate(call_model):
    result = explain_verification_report(report, CompanyExplainer(call_model))
    print(render_explanation_markdown(result))
    return result


def integrate_with_authorization(call_model):
    # Call only after the data owner explicitly authorizes this transmission.
    return explain_verification_report(
        report, CompanyExplainer(call_model), allow_external_ai=True
    )
```

The first integration call above is blocked because it does not authorize external transmission. For a genuinely local custom model, declare `is_external = False` and pass the provider's exact class in `trusted_local_providers=(CompanyExplainer,)` to `explain_verification_report`.

A provider may return a `GroundedExplanation`, an equivalent dictionary, or a
JSON string. All go through the same validator.

### Exported prompt bundle

1. Export the bundle with `--prompt-bundle`.
2. Send the bundle's `messages` to the local or cloud model chosen by your team, outside
   Guardian. Review the bundle before sharing it: it contains the verification
   report, which may include source paths and provenance metadata. Obtain explicit
   authorization and export with `--allow-external-ai` before sending it to an external service.
3. Save the model's structured JSON response.
4. In your integration, pass the saved response through
   `explain_verification_report` using a provider that returns the saved
   response, or call `validate_explanation_grounding(report, response)`
   against the same verification report. Display the response only if
   validation succeeds.

The bundle's system message contains the grounding rules and approved template
catalog. Its fenced user message contains the evidence catalog, report metadata,
report fingerprint, required caveats, required coverage, and response schema. It does not read environment
variables or credentials. Treat report contents as untrusted data when sending
them to a model, because evidence may contain text that resembles instructions.

## Phase 3.1 — Evidence-Grounded AI Intelligence

Phase 3.1 extends the existing Phase 3 explanation layer. The deterministic
verifier, assessment, and policy modules remain authoritative.

### External AI authorization

External AI processing is disabled by default. Guardian itself makes no network
calls.

- The built-in `DeterministicOfflineExplainer` runs locally.
- Only the exact built-in provider types listed in
  `TRUSTED_LOCAL_PROVIDER_TYPES` are trusted as local by default.
- Every other provider is treated as external unless the caller explicitly lists
  its exact class in the per-call `trusted_local_providers` argument. A
  provider's own declaration, such as `is_external = False`, does not grant
  trust. Subclasses are not included automatically. The operator is responsible
  for confirming that an allowlisted provider processes data only locally.
- If either `is_external` or `requires_external_transmission` indicates external
  transmission, or either attribute is not a boolean, the provider is treated as
  external even when its class is allowlisted. Conflicting declarations
  therefore fail closed.
- Before calling an external provider, the caller must pass
  `allow_external_ai=True` or
  `external_ai_config=ExternalAIConfig(allow_external_ai=True)` to
  `explain_verification_report`.
- Without authorization, Guardian does not call the provider and returns
  `REJECTED_UNGROUNDED` with violation code `EXTERNAL_AI_NOT_AUTHORIZED`.
  The deterministic report is unchanged.
- Authorization applies only to that call. It cannot be granted by environment
  variables or by content in an engineering report. An authorized response
  still goes through the same grounding validation.

Existing integrations that use a genuinely local custom provider must now pass
that provider's class in `trusted_local_providers`.

```bash
D=Guardian/examples/external_steel_beam
PYTHONPATH=Guardian/src python3 -m gk_guardian verify "$D/steel_beam_results.csv" \
  --metadata "$D/steel_beam_metadata.json" \
  --artifacts-dir "$D" \
  --policy "$D/steel_beam_policy.json" \
  --prompt-bundle /tmp/steel-prompt.json \
  --redact-prompt-bundle
```

| Flag | Behavior |
| --- | --- |
| `--allow-external-ai` | Record explicit authorization for external AI transmission in the exported prompt bundle. Requires `--prompt-bundle`. The CLI still does not transmit anything. |
| `--redact-prompt-bundle` | Remove engineering details from the exported prompt bundle, retaining verdicts, statuses, anchor IDs, finding codes, and required caveats. Requires `--prompt-bundle`. |

The existing `--prompt-bundle PATH` command remains a local export. By default,
the bundle records `external_ai.authorized: false` and warns against sending it
to an external service. Integrations that prepare a bundle specifically for
external transmission should use `build_external_prompt_bundle`, which raises
`PermissionError` unless authorization is explicit.

### Prompt-injection defenses

The prompt bundle separates trusted instructions from untrusted report data:

- `system_instructions` and the system message tell the model to follow only
  Guardian's instructions.
- `untrusted_data` and the user message contain the report and evidence catalog
  as JSON between `<<<GUARDIAN_UNTRUSTED_DATA>>>` and
  `<<<END_GUARDIAN_UNTRUSTED_DATA>>>`. Characters that could imitate these
  delimiters are JSON-escaped.
- Recognized injection attempts are listed in `prompt_injection` by location
  and category. The corresponding text is withheld from the exported bundle.
- The offline explainer replaces individual recorded values containing recognized
  injections, approvals, unsupported engineering claims, or design recommendations
  with a neutral placeholder, preserving the rest of the statement.
- The grounding validator rejects provider claims containing recognized
  injection attempts, including attempts to quote such text from the evidence.
- Markdown rendering escapes HTML and Markdown control characters.

None of these steps changes the deterministic verification report. Integrations
should send the bundle's `messages` to the model, preserving the separate system
and user roles.

### Engineering-decision boundary

Suggested actions are limited to verification and evidence-audit steps:
supplying missing documentation or metrics, reconciling a reported value with
recomputed evidence, restoring or checking artifacts, rerunning verification,
and routing an item to qualified human engineering review.

The validator rejects claims that approve, certify, clear, or sign off on an
engineering decision (`ENGINEERING_APPROVAL_CLAIM`), even when all three
assessment axes pass. It also rejects recognized recommendations to change an
engineering design (`ENGINEERING_RECOMMENDATION`), such as increasing a beam's
thickness or switching materials. The offline explanation always states that
Guardian does not approve engineering decisions and that qualified human
engineering review is required.

### Cited audit sections

Rendered JSON explanations add:

- `claim_citations`: for each claim, the exact evidence anchor IDs and the
  corresponding finding IDs and finding codes.
- `audit_sections`: `missing_evidence`, `contradictions`, and `human_review`.
  Each entry contains the recorded description, exact citations, and a next
  evidence-audit step.

Markdown explanations show the same finding IDs and codes and include the same
three groups. These sections are derived by Guardian from the deterministic
report after validation; a provider cannot supply or override them. Optional
missing provenance, such as an optional CI URL, is labeled as optional.
Rejected explanations contain neither section.

### Civilian steel-beam examples

The committed offline outputs for the simulated civilian steel-beam demonstration
are:

- [Markdown explanation](../examples/external_steel_beam/steel_beam_ai_explanation.md)
- [JSON explanation](../examples/external_steel_beam/steel_beam_ai_explanation.json)

Run the command at the beginning of this document from the repository root to
reproduce them. CI compares both generated files with the committed files byte
for byte.

If a copy of that demonstration is changed so that a metric exceeds its
tolerance while `claimed_ok` remains `true`, or a reported error differs from
the recomputed error, the explanation's **Contradictions** section lists
`CONTRADICTORY_OK_TRUE` or `REPORTED_ERROR_MISMATCH` with the exact
`finding:failed:...` IDs. If a required metric or provenance field is removed,
**Missing Documentation and Evidence** lists the corresponding
`finding:missing:...` IDs. Both cases also appear under **Items Requiring Human
Engineering Review**.

## Phase 3.2 — Evidence Grounding Hardening

Every explanation claim must use an approved template. A valid evidence citation
alone does not make a statement grounded. For example, citing the verdict,
data origin, a metric, or a benchmark does not allow a provider to claim that
the beam was tested in a laboratory, that an independent specialist reviewed
the benchmark, or that the component can withstand its intended service conditions.

### Approved template catalog

`explanation_templates.py` defines a finite catalog, currently version `3.4.0`.
Each template specifies:

- a unique `template_id`;
- the explanation sections in which it may appear;
- the required evidence anchor kinds and number of citations;
- any condition on the recorded evidence, such as a missing artifact or a
  recorded contradiction;
- deterministic extraction of slots from the cited evidence anchors and the
  exact text rendered from those slots.

The catalog covers the verdict, assessment axes, benchmarks, metrics, artifacts,
provenance, data origin, findings, contradictions, missing evidence, and
verification or human-review actions. `DeterministicOfflineExplainer` emits
these template IDs, and accepted JSON explanations include them.

`grounding.py` rebuilds the evidence catalog from the authoritative report and
independently renders each claim. If recorded text contains a recognized
injection, approval, or design recommendation, the canonical rendering withholds
that text as in Phase 3.1. Existing citation, numeric, semantic, coverage,
prompt-injection, and engineering-decision checks remain active.

| Violation | Meaning |
| --- | --- |
| `UNGROUNDED_FREE_TEXT` | The claim has no `template_id`. |
| `UNSUPPORTED_CLAIM_TEMPLATE` | The template ID is unknown or malformed. |
| `TEMPLATE_SECTION_MISMATCH` | The template is not approved for that section. |
| `TEMPLATE_EVIDENCE_MISMATCH` | The cited anchors do not match the template's evidence requirements. |
| `TEMPLATE_NOT_APPLICABLE` | The recorded evidence does not satisfy the template's condition. |
| `TEMPLATE_TEXT_MISMATCH` | The supplied text differs in any way from the canonical rendering. |

Any such violation rejects the entire explanation as `REJECTED_UNGROUNDED`.

### Emitting structured claims from a provider

A local provider, or an explicitly authorized external provider, may select,
order, and, where a template permits multiple citations, group approved claims.
It cannot supply its own slot values or add prose.

```python
from gk_guardian.explanation_models import extract_evidence_catalog
from gk_guardian.explanation_templates import render_template_claim

catalog = extract_evidence_catalog(report)
claim = render_template_claim(
    "metric_evidence_summary", "evidence", ("metric:0:0",), catalog
)
payload = claim.to_dict()
```

The provider can also omit the rendered text:

```json
{
  "section": "evidence",
  "template_id": "metric_evidence_summary",
  "evidence_refs": ["metric:0:0"]
}
```

If the provider omits `text`, Guardian renders the approved text locally.
Alternatively, the provider may include `text` exactly as rendered. Supplied
text that is empty, paraphrased, extended, or otherwise different is rejected.
The complete response must still contain the report fingerprint, verdict,
assessment axes, data origin, and all required findings and caveats.

The system message includes the static approved template catalog. Unredacted
bundles include `available_template_claims` inside the fenced untrusted data,
mapping each template ID to the evidence anchor IDs for which it is available.
Redacted bundles omit that mapping but retain `required_coverage` and
`required_caveats`; a provider using a redacted bundle can return template
selections without text.

This is an intentional migration from Phase 3.1: providers that previously
returned claims without `template_id` must now select approved templates.
Default verification output, external AI authorization, and output overwrite
guards are unchanged.

## Recorded-Data Safety, Coverage, and Compact Prompts

### Recorded data

Recorded identifiers, including benchmark and metric names, units, solver
versions, artifact paths and roles, and provenance values, are rendered as
bounded data labels. Quotes and backslashes inside identifiers are escaped.
Identifiers longer than 256 characters are withheld. Recorded messages are
limited to 2,048 characters.

Guardian checks recorded values before and after cleaning non-printable
characters. The checks recognize instructions, engineering decisions,
unsupported claims of physical testing or independent review, service and
qualification conclusions, and common obfuscations such as invisible characters
and look-alike letters. Only the unsafe value is replaced with
`[recorded identifier withheld — see audit report]`; finding codes, severity,
and numerical details remain. Conventional labels such as `add_load`, `add_beam`,
and `approval_status` are preserved.

The same checks apply to exported prompt data, provider assertions, and provider
names. Provider assertions containing NUL, bidirectional controls, other
invisible characters, or lone surrogates are rejected; generated assertions omit
such recorded values. Provider names are limited to 128 characters.

When rounding to four decimal places would hide the difference between a
recomputed error and its tolerance, the metric description uses additional
decimal precision.

### Coverage and limits

An explanation must use a descriptive template for every failed and missing
finding, every failed metric, and each of the three assessment axes. Generic
human-review actions do not satisfy this coverage. Actions that request missing
documentation, restoration of an artifact, or reconciliation of reported and
recomputed errors are accepted only when the cited evidence records the
corresponding problem.

Duplicate claims are rejected with `DUPLICATE_CLAIM`, including claims whose
text Guardian fills in and claims that cite the same evidence in a different
order. The following limits apply; exceeding them rejects the explanation with
`EXPLANATION_LIMIT_EXCEEDED`.

| Explanation element | Limit |
| --- | --- |
| Claims per explanation | 1,000 |
| Assertions per claim | 16 |
| Characters per claim text | 8,192 |
| Evidence references per claim | 1,000 |
| Characters per assertion field or string value | 2,048 |
| Characters in a serialized explanation | 2,097,152 |

### Compact prompt bundle

Bundle version `2.0.0` stores report-derived data only in the fenced user
message, `messages[1]`. `untrusted_data.message_index` identifies that message.
The decoded JSON contains:

- `report_sha256` and `response_schema`, including the limits above;
- `required_caveats`, the caveat selections that must be included;
- `required_coverage`, the evidence that needs descriptive claims;
- `report_metadata` and `evidence_catalog`, with each evidence anchor exported once;
- `available_template_claims`, omitted from redacted bundles.

Previously, the bundle also repeated these data in top-level fields and included
fully rendered template claims. Integrations that read those top-level fields
must now decode the fenced user message. Providers should omit `text` and return
structured template selections.

The serialized bundle is limited to 262,144 bytes (256 KiB). If a report produces
a larger bundle, Guardian raises `PromptBundleSizeError` with
`PROMPT_BUNDLE_TOO_LARGE`; the CLI reports the error and does not write a partial
bundle.

## Limitations

- Guardian includes no LLM, model download, or network integration. External
  providers are responsible for their own security, privacy, and timeouts.
  Provider isolation protects the report from ordinary mutations; it is not a
  security sandbox for malicious in-process Python code.
- The grounding validator accepts only exact renderings of approved templates
  bound to the cited evidence. This restricts provider-generated wording to a
  fixed set of statements; providers can still choose which claims to emphasize
  and how to order them, subject to the existing coverage requirements.
- Approved templates reproduce information recorded in the deterministic report.
  They do not independently establish that the underlying input data is true.
  Recorded identifiers or messages can contain misleading wording that the
  existing neutralization checks do not recognize. Human review remains required.
- Anchor IDs are positional and should only be used with the report from which
  they were extracted.
- An explanation cannot establish evidence completeness that the verifier did
  not establish, and it never constitutes engineering approval.
- Provider locality is declared by the integrating application. Guardian cannot
  independently prove that a provider declared as local does not transmit data.
- A prompt bundle is a local file. Guardian records whether external transmission
  was authorized, but it cannot prevent a person or another program from copying
  that file elsewhere.
- Redaction reduces the detail in a prompt bundle; it is not a guarantee of
  anonymization. Redacted bundles still reveal verdicts, finding codes, and a
  report fingerprint.
- Prompt-injection, approval, and design-recommendation checks recognize known
  English patterns. Novel wording, other languages, or obfuscation may evade
  them, and benign wording may occasionally be withheld or rejected.
- Guardian scans only the data retained in the deterministic verification report.
  Some input fields, such as free-text metadata descriptions, are discarded by
  the existing verifier and are not included in explanations or prompt bundles.

## Recorded identifiers and explanation scope

Guardian withholds recognized approval, readiness, certification, and physical
validation claims found in recorded identifiers, including common English
paraphrases and a limited set of non-English phrases. Neutral labels such as
`add_load` and standalone `approval_status` remain visible. This filtering is
pattern-based: arbitrary paraphrases, coded language, and unrecognized languages
can still appear in recorded data. The deterministic report remains authoritative,
and a qualified human reviewer must inspect recorded identifiers before relying
on an explanation.

A benchmark is described as passing independent verification only when the
overall report is `VERIFIED_REQUIRES_HUMAN_REVIEW` and that benchmark has auditor
acceptance criteria with no failed or missing checks. Otherwise the explanation
describes the benchmark's numerical checks and states the overall verdict.
Typed metrics show the bound, margin of safety, or direct-error criterion used
for their comparison.

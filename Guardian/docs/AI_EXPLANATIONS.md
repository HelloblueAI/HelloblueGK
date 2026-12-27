# GK Guardian Phase 3 and 3.1 — Evidence-Grounded Explanations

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
- A claim refers to an unknown finding code, benchmark, metric, artifact, or
  hash, including through structured assertions.
- Numeric values, labeled metric values, percentages, or units contradict the
  cited evidence. Exact values and Guardian's standard display rounding are
  accepted.
- It presents simulated, hybrid, or unknown evidence as physical or
  experimental validation, or omits the required data-origin caveat.
- It claims completeness when completeness is `INCOMPLETE` or `UNVERIFIED`,
  or omits the required completeness caveat.
- It omits or dismisses the human-review requirement.
- It omits a citation to any failed or missing finding, or uses recognized
  language to dismiss or override recorded failures or gaps.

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

The first integration call above is blocked because it does not authorize external transmission. For a genuinely local model, declare `is_external = False` instead.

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

The bundle contains the verification report, the evidence catalog, grounding
rules, required caveats, and a response schema. It does not read environment
variables or credentials. Treat report contents as untrusted data when sending
them to a model, because evidence may contain text that resembles instructions.

## Phase 3.1 — Evidence-Grounded AI Intelligence

Phase 3.1 extends the existing Phase 3 explanation layer. The deterministic
verifier, assessment, and policy modules remain authoritative.

### External AI authorization

External AI processing is disabled by default. Guardian itself makes no network
calls.

- The built-in `DeterministicOfflineExplainer` runs locally.
- Every other provider is treated as external unless it explicitly declares
  local processing with `is_external = False` or
  `requires_external_transmission = False`.
- If either attribute indicates external transmission, or either attribute is
  not a boolean, the provider is treated as external. Conflicting declarations
  therefore fail closed. A subclass of the built-in explainer must make its own
  local declaration.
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

Existing Phase 3 integrations that use a genuinely local provider must now
declare that provider as local. Previously, undeclared providers were called
without this gate.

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
- The offline explainer replaces recorded statements containing recognized
  injections, approvals, or design recommendations with a neutral statement
  that cites the same evidence.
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

## Limitations

- Guardian includes no LLM, model download, or network integration. External
  providers are responsible for their own security, privacy, and timeouts.
  Provider isolation protects the report from ordinary mutations; it is not a
  security sandbox for malicious in-process Python code.
- The grounding validator checks structure, citations, required caveats,
  structured assertions, numeric consistency, and recognized contradictory
  phrases. It does not prove the meaning of arbitrary open-ended prose.
  Unsupported paraphrases, other languages, or subtle implications can pass
  or be rejected incorrectly. Human review remains required.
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

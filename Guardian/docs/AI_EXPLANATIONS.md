# GK Guardian Phase 3 — Evidence-Grounded Explanations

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

`explain_verification_report(report, provider=None)` returns an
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
```

A provider may return a `GroundedExplanation`, an equivalent dictionary, or a
JSON string. All go through the same validator.

### Exported prompt bundle

1. Export the bundle with `--prompt-bundle`.
2. Send that JSON to the local or cloud model chosen by your team, outside
   Guardian. Review the bundle before sharing it: it contains the verification
   report, which may include source paths and provenance metadata.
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

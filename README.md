# bento-otel-probe

A 90-minute probe of BentoLabs AI's OTel schema contract: a strict validator that checks OTLP traces against the exact `gen_ai.*` / `openinference.*` / `input.value` / `output.value` attribute mapping Bento documents for its dashboard columns, tested against 3 anti-pattern traces plus a healthy control.

- **Property under test:** conformance of OTLP traces to Bento's *documented* schema contract. Every issue carries a scope label — `bento` (grounded in a specific Bento doc: `docs.bentolabs.ai/otel-export`, `/concepts/attributes`, `/python/otel-transport`, `/cli/resources/runs`) and `otel` (standard OpenTelemetry/OTLP transport conformance, which Bento's docs confirm the endpoint uses but do not define). No generic OTel check is relabelled as Bento-specific.
- **Test cases (traces/):** `conformant_ok` (control, must pass), `anti_wrong_keys` (bare `model`/`provider`/`session_id` keys), `anti_bad_encoding` (protobuf-flavoured JSON: int64s as numbers, short IDs), `anti_missing_semantics` (empty `span.name`, unmarked tool spans, no provider).
- **Method:** `generate_traces.py` builds the four payloads; `send_to_bento.py` is the validator CLI (rules T1-T3 transport, C1-C6 column mapping, R1 run-status readout); `verify_classification.py` asserts the control passes and every anti-pattern fails.
- **Results:** see `verify_classification.py` matrix — validator distinguishes the healthy control from all three anti-patterns.
- **Run:**
  1. `python generate_traces.py`
  2. `python send_to_bento.py`
  3. `python verify_classification.py`
- **Optional live send:** Phase 0 verified from Bento's public documentation that the documented endpoint is `POST https://api.bentolabs.ai/v1/traces` and uses `Authorization: Bearer bl_pk_...` (OTLP/HTTP JSON only — not protobuf). Live sending was not performed because no API key was available. `python send_to_bento.py --send` posts the traces with `BENTOLABS_API_KEY` set.
- **Limitations:** validates against Bento's *documented* mapping, not its hidden implementation; a non-conforming trace is flagged, not asserted as rejected; no Bento API is invented.
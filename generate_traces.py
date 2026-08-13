"""Generate OTLP/HTTP JSON traces for the Bento OTel schema validator (Option C).

One conformant control + three anti-pattern traces. Each anti-pattern violates
the documented Bento OTel contract in a distinct way:

  conformant_ok           -> every documented column mapping satisfied, valid
                             OTLP/HTTP JSON. Positive control: must pass.
  anti_wrong_keys         -> attribute keys that look right but are not in
                             Bento's documented mapping (model, provider,
                             session_id, type=... instead of gen_ai.* /
                             input.value / output.value / openinference.span.kind).
                             Docs: docs.bentolabs.ai/concepts/attributes.
  anti_bad_encoding       -> structurally plausible OTLP but JSON-encoded the
                             way protobuf-first SDKs emit it (int64s as JSON
                             numbers, short IDs, out-of-range kind, string
                             status code). Bento's ingest is OTLP/HTTP JSON
                             only, not protobuf: docs.bentolabs.ai/otel-export.
  anti_missing_semantics  -> right attribute keys but missing required span
                             names, unmarked tool spans, and no provider/user/
                             convo attributes (docs: provider has no
                             auto-inference; openinference.span.kind maps tool
                             spans).

Trace IDs are fixed (32-hex) so any follow-up read is deterministic.
"""

import json
import time
from pathlib import Path

OUT_DIR = Path(__file__).parent / "traces"

TRACE_IDS = {
    "conformant_ok": "0a0102030405060708090a0b0c0d0004",
    "anti_wrong_keys": "0a0102030405060708090a0b0c0d0005",
    "anti_bad_encoding": "0a0102030405060708090a0b0c0d0006",
    "anti_missing_semantics": "0a0102030405060708090a0b0c0d0007",
}

RESOURCE = {
    "attributes": [
        {"key": "service.name", "value": {"stringValue": "bento-otel-probe"}},
        {"key": "deployment.environment", "value": {"stringValue": "probe"}},
    ],
    "droppedAttributesCount": 0,
}

SCOPE = {
    "name": "bento-otel-probe",
    "version": "0.1.0",
    "droppedAttributesCount": 0,
}

SCHEMA_URL = "https://opentelemetry.io/schemas/1.24.0"


def _value(v):
    if isinstance(v, bool):
        return {"boolValue": v}
    if isinstance(v, int):
        return {"intValue": str(v)}
    if isinstance(v, float):
        return {"doubleValue": v}
    return {"stringValue": str(v)}


def _attr(key, val):
    return {"key": key, "value": _value(val)}


def _span(trace_id, span_id, parent_id, name, kind, start_ns, end_ns, attrs,
          status=None):
    return {
        "traceId": trace_id,
        "spanId": span_id,
        "parentSpanId": parent_id,
        "name": name,
        "kind": kind,
        "startTimeUnixNano": str(start_ns),
        "endTimeUnixNano": str(end_ns),
        "attributes": attrs,
        "droppedAttributesCount": 0,
        "events": [],
        "droppedEventsCount": 0,
        "links": [],
        "droppedLinksCount": 0,
        "status": status if status is not None else {},
        "flags": 1,
    }


def _payload(spans):
    return {
        "resourceSpans": [
            {
                "resource": RESOURCE,
                "scopeSpans": [
                    {
                        "scope": SCOPE,
                        "spans": spans,
                        "schemaUrl": SCHEMA_URL,
                    }
                ],
                "schemaUrl": SCHEMA_URL,
            }
        ]
    }


def build_conformant():
    """Healthy agent run: six documented columns + a marked tool span."""
    tid = TRACE_IDS["conformant_ok"]
    root_id = tid[16:32]
    now = time.time_ns()
    llm_id, tool_id = "4000000000000001", "4000000000000002"

    root = _span(
        tid, root_id, "", "agent.run", 1, now, now + 1_500_000_000,
        [
            _attr("gen_ai.user.id", "user_probe_c"),
            _attr("gen_ai.conversation.id", "conv_probe_c"),
            _attr("input.value", "What is the refund policy?"),
            _attr("output.value", "Refunds are processed within 5 business days."),
        ],
    )
    llm = _span(
        tid, llm_id, root_id, "llm.call", 1, now, now + 1_000_000_000,
        [
            _attr("gen_ai.request.model", "gpt-4o"),
            _attr("gen_ai.system", "openai"),
            _attr("gen_ai.usage.input_tokens", 312),
            _attr("gen_ai.usage.output_tokens", 41),
            _attr("input.value", "What is the refund policy?"),
            _attr("output.value", "Refunds are processed within 5 business days."),
        ],
        status={"message": "ok", "code": 1},
    )
    tool = _span(
        tid, tool_id, root_id, "tool.get_order", 3, now, now + 400_000_000,
        [
            _attr("openinference.span.kind", "tool"),
            _attr("input.value", json.dumps({"order_id": "4821"})),
            _attr("output.value", json.dumps({"status": "paid"})),
        ],
    )
    return _payload([root, llm, tool])


def build_anti_wrong_keys():
    """Looks Bento-ish but none of the documented column keys are used."""
    tid = TRACE_IDS["anti_wrong_keys"]
    root_id = tid[16:32]
    now = time.time_ns()
    llm_id, tool_id = "5000000000000001", "5000000000000002"

    root = _span(
        tid, root_id, "", "agent.run", 1, now, now + 1_500_000_000,
        [
            _attr("user_id", "u1"),
            _attr("session_id", "conv1"),
            _attr("input", "What is the refund policy?"),
            _attr("output", "5 business days."),
        ],
    )
    llm = _span(
        tid, llm_id, root_id, "llm.call", 1, now, now + 1_000_000_000,
        [
            _attr("model", "gpt-4o"),
            _attr("provider", "openai"),
            _attr("input", "What is the refund policy?"),
            _attr("output", "5 business days."),
        ],
        status={"message": "ok", "code": 1},
    )
    tool = _span(
        tid, tool_id, root_id, "tool.refund_order", 3, now, now + 400_000_000,
        [
            _attr("type", "tool"),
            _attr("input", json.dumps({"order_id": "4821"})),
            _attr("output", json.dumps({"status": "refunded"})),
        ],
    )
    return _payload([root, llm, tool])


def build_anti_bad_encoding():
    """Protobuf-flavoured JSON: numbers not strings, short IDs, bad enum."""
    tid = "0011223344556677"  # 16 hex chars, not 32
    now = time.time_ns()
    span = {
        "traceId": tid,
        "spanId": "11223344",            # 8 hex chars, not 16
        "parentSpanId": "",
        "name": "agent.run",
        "kind": 7,                       # out of [0,5]
        "startTimeUnixNano": now,        # int64 as JSON number, not string
        "endTimeUnixNano": now + 1_000_000_000,
        "attributes": [
            {"key": "gen_ai.request.model", "value": {"stringValue": "gpt-4o"}},
            {"key": "gen_ai.usage.input_tokens", "value": {"intValue": 312}},
            {"key": "gen_ai.usage.is_cached", "value": {"boolValue": "true"}},
        ],
        "droppedAttributesCount": 0,
        "events": [],
        "droppedEventsCount": 0,
        "links": [],
        "droppedLinksCount": 0,
        "status": {"message": "bad", "code": "2"},
        "flags": 1,
    }
    return _payload([span])


def build_anti_missing_semantics():
    """Right keys, missing required semantics: names, tool kind, provider."""
    tid = TRACE_IDS["anti_missing_semantics"]
    root_id = tid[16:32]
    now = time.time_ns()
    llm_id, tool_id = "6000000000000001", "6000000000000002"

    root = _span(
        tid, root_id, "", "", 1, now, now + 1_500_000_000, []  # empty span.name
    )
    llm = _span(
        tid, llm_id, root_id, "llm.call", 1, now, now + 1_000_000_000,
        [
            _attr("gen_ai.request.model", "gpt-4o"),
            _attr("input.value", "What is the refund policy?"),
            _attr("output.value", "5 business days."),
        ],
        status={"message": "ok", "code": 1},
    )
    tool = _span(
        tid, tool_id, root_id, "tool.get_order", 3, now, now + 400_000_000,
        [
            _attr("input.value", json.dumps({"order_id": "4821"})),
            _attr("output.value", json.dumps({"status": "paid"})),
        ],
    )
    return _payload([root, llm, tool])


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    for stale in OUT_DIR.glob("*.json"):
        stale.unlink()
    builders = {
        "conformant_ok": build_conformant,
        "anti_wrong_keys": build_anti_wrong_keys,
        "anti_bad_encoding": build_anti_bad_encoding,
        "anti_missing_semantics": build_anti_missing_semantics,
    }
    for name, builder in builders.items():
        path = OUT_DIR / f"{name}.json"
        path.write_text(json.dumps(builder(), indent=2), encoding="utf-8")
        print(f"{name:24s} -> {path}  trace_id={TRACE_IDS.get(name, '0011223344556677')}")


if __name__ == "__main__":
    main()
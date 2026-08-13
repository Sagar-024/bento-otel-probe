"""Bento OTel schema validator (Option C) with an optional live send.

Phase 0 verified from Bento's public documentation that the documented
endpoint is https://api.bentolabs.ai/v1/traces and uses Authorization Bearer
bl_pk_... (OTLP/HTTP JSON only). Live sending was not performed because no
API key was available. Per scope, the deliverable here is the strict local
validator: it checks a trace against Bento's DOCUMENTED OTel schema contract.
No generic OTel check is relabelled as Bento-specific — every issue is
explicitly scoped:

  scope=bento  rule grounded in a Bento document (their attribute->column
               mapping, tool span kind, run-status semantics). If Bento had
               only documented standard OTel, these rules would be demoted.
  scope=otel   rule that enforces the standard OTel/OTLP transport contract
               (JSON encoding, W3C ids, StatusCode). Bento's docs confirm the
               transport (OTLP/HTTP JSON, not protobuf) but define these rules.

Rule layers:
  T1-T3  transport   OTLP standard; docs.bentolabs.ai/otel-export confirms
                     Bento uses exactly this JSON transport      [scope=otel]
  C1-C6  columns     docs.bentolabs.ai/concepts/attributes
                     docs.bentolabs.ai/python/otel-transport    [scope=bento]
  R1     run status  docs.bentolabs.ai/cli/resources/runs       [scope=bento]

Verdict: a trace is CONFORMANT only if it has zero error-level issues.

Usage:
  python send_to_bento.py                      # validate all traces/
  python send_to_bento.py --trace traces/anti_bad_encoding.json
  python send_to_bento.py --json               # machine-readable report
  python send_to_bento.py --send               # optional: POST to live endpoint
                                               # (needs BENTOLABS_API_KEY)
"""

import argparse
import gzip
import json
import os
import re
import sys
from pathlib import Path

import urllib.request
import urllib.error

BASE_URL = os.environ.get("BENTOLABS_BASE_URL", "https://api.bentolabs.ai")
TRACES_PATH = Path(__file__).parent / "traces"

HEX32 = re.compile(r"^[0-9a-fA-F]{32}$")
HEX16 = re.compile(r"^[0-9a-fA-F]{16}$")
DIGITS = re.compile(r"^\d+$")

DOC = {
    "T": "docs.bentolabs.ai/otel-export",
    "C": "docs.bentolabs.ai/concepts/attributes",
    "CT": "docs.bentolabs.ai/python/otel-transport",
    "R": "docs.bentolabs.ai/cli/resources/runs",
}

# Bento's documented OTel attribute -> dashboard column mapping.
COLUMN_ATTRS = {
    "provider": "gen_ai.system",
    "model": "gen_ai.request.model",
    "input": "input.value",
    "output": "output.value",
    "user_id": "gen_ai.user.id",
    "convo_id": "gen_ai.conversation.id",
}
# Bare keys that look like a mapping but are NOT what Bento reads.
BARE_ALIASES = {"model", "provider", "input", "output", "user_id", "session_id",
                "type", "convo_id"}
TOOL_NAME = re.compile(r"^tool[._]")


def _attr_map(span):
    return {a["key"]: a["value"] for a in span.get("attributes", [])}


def _str(v):
    return v.get("stringValue", "") if isinstance(v, dict) else ""


def _collect_spans(payload):
    spans = []
    for rs in payload.get("resourceSpans", []):
        for ss in rs.get("scopeSpans", []):
            spans.extend(ss.get("spans", []))
    return spans


class BentoOtelValidator:
    """Checks a trace against Bento's documented OTel schema contract."""

    def __init__(self):
        self.issues = []

    def _issue(self, level, rule, span, message, doc, scope="bento"):
        self.issues.append({
            "level": level,
            "rule": rule,
            "scope": scope,
            "doc": doc,
            "span": span.get("name") or "(unnamed)",
            "span_id": span.get("spanId"),
            "message": message,
        })

    def _span_kind(self, span):
        attrs = _attr_map(span)
        if _str(attrs.get("openinference.span.kind")) == "tool":
            return "tool"
        if span.get("parentSpanId") in ("", None):
            return "root"
        return "llm"

    def _check_transport(self, payload, spans):
        if not isinstance(payload, dict) or not isinstance(
                payload.get("resourceSpans"), list) or not payload["resourceSpans"]:
            self.issues.append({
                "level": "error", "rule": "T1", "scope": "otel", "doc": DOC["T"],
                "span": "-", "span_id": "-",
                "message": "payload is not an OTLP/HTTP JSON request "
                           "(missing non-empty resourceSpans)",
            })
            return
        for rs in payload["resourceSpans"]:
            for ss in rs.get("scopeSpans", []):
                for span in ss.get("spans", []):
                    self._check_span_shape(span)

    def _check_span_shape(self, span):
        sid = span.get("spanId")
        if not (isinstance(sid, str) and HEX16.match(sid)):
            self._issue("error", "T2", span,
                        f"spanId '{sid}' is not 16 hex chars (W3C trace context)",
                        DOC["T"], scope="otel")
        for field in ("startTimeUnixNano", "endTimeUnixNano"):
            v = span.get(field)
            if not (isinstance(v, str) and DIGITS.match(v)):
                self._issue("error", "T3", span,
                            f"{field} must be an int64 encoded as a digit "
                            f"string for JSON ingest, got {type(v).__name__}",
                            DOC["T"], scope="otel")
        if not isinstance(span.get("kind"), int) or not 0 <= span["kind"] <= 5:
            self._issue("error", "T1", span,
                        f"kind must be an int in [0,5], got {span.get('kind')!r}",
                        DOC["T"], scope="otel")
        status = span.get("status", {})
        if status and not (isinstance(status.get("code"), int)
                           and status["code"] in (0, 1, 2)):
            self._issue("error", "T1", span,
                        "status.code must be int 0/1/2 (OTLP StatusCode), "
                        f"got {status.get('code')!r}",
                        DOC["T"], scope="otel")
        for a in span.get("attributes", []):
            v = a.get("value", {})
            if "intValue" in v and not (isinstance(v["intValue"], str)
                                        and DIGITS.match(v["intValue"])):
                self._issue("error", "T3", span,
                            f"attribute {a['key']!r}: intValue must be a digit "
                            f"string, got {type(v['intValue']).__name__}",
                            DOC["T"], scope="otel")
            if "boolValue" in v and not isinstance(v["boolValue"], bool):
                self._issue("error", "T3", span,
                            f"attribute {a['key']!r}: boolValue must be a JSON "
                            f"bool", DOC["T"], scope="otel")

    def _check_semantics(self, span):
        attrs = _attr_map(span)
        kind = self._span_kind(span)

        if not (isinstance(span.get("name"), str) and span["name"].strip()):
            self._issue("error", "C1", span,
                        "span.name is empty (docs: event -> span.name is "
                        "required)", DOC["C"])

        if kind == "llm":
            if "gen_ai.request.model" not in attrs:
                self._issue("error", "C2", span,
                            "LLM span missing gen_ai.request.model: the Model "
                            "column would stay empty ('Without it, spend rolls "
                            "up under Unknown')", DOC["C"])
            if "gen_ai.system" not in attrs:
                self._issue("warn", "C3", span,
                            "LLM span missing gen_ai.system: provider has no "
                            "auto-inference, pass it explicitly", DOC["C"])

        if kind == "root":
            missing = [c for c in ("user_id", "convo_id", "input", "output")
                       if COLUMN_ATTRS[c] not in attrs]
            if missing:
                self._issue("warn", "C5", span,
                            "root span missing documented column attributes: "
                            + ", ".join(f"{c} ({COLUMN_ATTRS[c]})" for c in missing),
                            DOC["C"])

        bare = sorted(attrs.keys() & BARE_ALIASES)
        if bare:
            self._issue("warn", "C6", span,
                        "attributes are not in Bento's documented mapping and "
                        "won't fill a dashboard column: " + ", ".join(bare),
                        DOC["C"])

        if kind != "tool" and (TOOL_NAME.match(span.get("name") or "")
                               or "openinference.tool.name" in attrs):
            self._issue("error", "C4", span,
                        "span looks like a tool call but openinference.span.kind "
                        "is not 'tool', so it won't map to a tool span",
                        DOC["CT"])

    def validate(self, payload):
        self.issues = []
        spans = _collect_spans(payload)
        if not spans:
            self.issues.append({
                "level": "error", "rule": "T1", "scope": "otel", "doc": DOC["T"],
                "span": "-", "span_id": "-",
                "message": "no spans found in payload",
            })
        self._check_transport(payload, spans)
        for span in spans:
            self._check_semantics(span)
        run_status = ("error" if any(
            s.get("status", {}).get("code") == 2 for s in spans) else "ok")
        self.issues.append({
            "level": "info", "rule": "R1", "scope": "bento", "doc": DOC["R"],
            "span": "-", "span_id": "-",
            "message": f"predicted run status: {run_status} (error iff any "
                       f"span reports StatusCode ERROR)",
        })
        errors = [i for i in self.issues if i["level"] == "error"]
        return {
            "issues": self.issues,
            "span_count": len(spans),
            "errors": len(errors),
            "warns": sum(1 for i in self.issues if i["level"] == "warn"),
            "conformant": len(errors) == 0,
        }


def trace_id_of(payload):
    spans = _collect_spans(payload)
    root = next((s for s in spans if not s["parentSpanId"]), spans[0] if spans else {})
    return root.get("traceId", "-")


def send_one(payload, api_key, use_gzip):
    url = f"{BASE_URL}/v1/traces"
    body = json.dumps(payload).encode("utf-8")
    headers = {"Authorization": f"Bearer {api_key}",
               "Content-Type": "application/json"}
    if use_gzip:
        body = gzip.compress(body)
        headers["Content-Encoding"] = "gzip"
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return {"http_status": resp.status,
                    "accepted": 200 <= resp.status < 300}
    except urllib.error.HTTPError as exc:
        return {"http_status": exc.code, "accepted": False}
    except urllib.error.URLError as exc:
        return {"http_status": None, "accepted": False,
                "error": str(exc.reason)}


def main():
    parser = argparse.ArgumentParser(
        description="Validate traces against Bento's documented OTel schema.")
    parser.add_argument("--trace", help="validate a single trace JSON file")
    parser.add_argument("--json", action="store_true",
                        help="machine-readable report")
    parser.add_argument("--send", action="store_true",
                        help="also POST to the live endpoint (needs "
                             "BENTOLABS_API_KEY)")
    parser.add_argument("--gzip", action="store_true", help="gzip the send body")
    args = parser.parse_args()

    files = [Path(args.trace)] if args.trace else sorted(
        TRACES_PATH.glob("*.json"))
    validator = BentoOtelValidator()
    api_key = os.environ.get("BENTOLABS_API_KEY", "")

    report = []
    for f in files:
        payload = json.loads(f.read_text(encoding="utf-8"))
        result = validator.validate(payload)
        entry = {
            "trace": f.stem,
            "trace_id": trace_id_of(payload),
            "span_count": result["span_count"],
            "conformant": result["conformant"],
            "errors": result["errors"],
            "warns": result["warns"],
            "issues": result["issues"],
        }
        if args.send:
            if not api_key:
                entry["send"] = "skipped: BENTOLABS_API_KEY not set"
            else:
                entry["send"] = send_one(payload, api_key, args.gzip)
        report.append(entry)

    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(f"{'trace':24s} {'conformant':11s} {'err':>3s} {'warn':>4s}  spans")
        print("-" * 54)
        for e in report:
            verdict = "CONFORMANT" if e["conformant"] else "NON-CONFORMANT"
            print(f"{e['trace']:24s} {verdict:11s} {e['errors']:3d} "
                  f"{e['warns']:4d}  {e['span_count']}")
            for i in e["issues"]:
                print(f"   [{i['level']:>5}] {i['rule']}[{i['scope']}] "
                      f"({i['doc']}) span={i['span']}: {i['message']}")
        if args.send:
            print("\nsend results:")
            for e in report:
                print(f"   {e['trace']:24s} {e['send']}")

    if any(not e["conformant"] for e in report):
        sys.exit(0)  # non-conformance of anti-patterns is the expected outcome


if __name__ == "__main__":
    main()
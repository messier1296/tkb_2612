#!/usr/bin/env python3
"""Cross-layer contract, packaging, security, and OpenAPI invariant checks."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parent.parent
ALLOWED_MARKDOWN_FILES = {"README.md"}
MAX_README_BYTES = 4096

SCHEMA3_BIN_FILES = (
    "graph.bin",
    "restrictions.bin",
    "topology.bin",
    "odindex.bin",
    "accident_attrs.bin",
    "assignment.bin",
    "risk.bin",
    "alt.bin",
)


def fail(errors: list[str], msg: str) -> None:
    errors.append(msg)


def tracked_files() -> list[str]:
    paths = subprocess.check_output(["git", "ls-files", "-z"], cwd=ROOT)
    return [os.fsdecode(path) for path in paths.split(b"\0") if path]


def check_markdown_policy(
    errors: list[str], tracked: list[str], readme_bytes: int | None, gitignore: str
) -> None:
    guidance = "Encode rules in types/lints/tests and put plans or rationale in PR descriptions or gitignored .scratch/."
    for file in tracked:
        path = Path(file.lower())
        if (
            path.name in {"agents.md", "claude.md", ".cursorrules"}
            or any(parts == (".cursor", "rules") for parts in zip(path.parts, path.parts[1:]))
            or (path.name.endswith((".md", ".mdc")) and file not in ALLOWED_MARKDOWN_FILES)
        ):
            fail(errors, f"Remove {file!r} from Git's tracked files. {guidance}")

    if readme_bytes is None:
        fail(errors, "README.md is missing from the working tree. Restore it so its byte size can be checked.")
    elif readme_bytes > MAX_README_BYTES:
        fail(errors, f"README.md is {readme_bytes} bytes. Shorten it to at most {MAX_README_BYTES} bytes. {guidance}")

    if ".scratch/" not in gitignore.splitlines():
        fail(errors, "Add '.scratch/' to the root .gitignore for local plans and rationale.")


def parse_rust_num(text: str, name: str) -> float:
    m = re.search(rf"\bpub const {re.escape(name)}\s*:\s*\w+\s*=\s*([0-9_]+(?:\.[0-9_]+)?)\s*;", text)
    if not m:
        raise ValueError(f"Rust constant {name} not found")
    return float(m.group(1).replace("_", ""))


def parse_ts_const(text: str, name: str) -> float:
    m = re.search(rf"\bconst {re.escape(name)}\s*=\s*([0-9_]+(?:\.[0-9_]+)?)\s*;", text)
    if not m:
        raise ValueError(f"TS constant {name} not found")
    return float(m.group(1).replace("_", ""))


def check_openapi(errors: list[str]) -> dict[str, Any]:
    oa_path = ROOT / "docs/api/openapi.yaml"
    spec = yaml.safe_load(oa_path.read_text(encoding="utf-8"))
    version = str(spec.get("openapi", ""))
    if not version.startswith("3.1."):
        fail(errors, f"openapi.yaml version must be 3.1.x, got {version!r}")

    # Verify every local $ref resolves.
    def resolve_pointer(ptr: str) -> bool:
        if not ptr.startswith("#/"):
            return True
        cur: Any = spec
        for raw_part in ptr[2:].split("/"):
            part = raw_part.replace("~1", "/").replace("~0", "~")
            if isinstance(cur, dict) and part in cur:
                cur = cur[part]
            else:
                return False
        return True

    def walk(node: Any, loc: str) -> None:
        if isinstance(node, dict):
            ref = node.get("$ref")
            if isinstance(ref, str) and not resolve_pointer(ref):
                fail(errors, f"Broken OpenAPI $ref at {loc}: {ref}")
            for k, v in node.items():
                walk(v, f"{loc}.{k}")
        elif isinstance(node, list):
            for i, v in enumerate(node):
                walk(v, f"{loc}[{i}]")

    walk(spec, "root")

    # Verify ErrorResponse code enum matches backend ApiError::code variants.
    err_enum = set(
        spec["components"]["schemas"]["ErrorResponse"]["properties"]["error"]["properties"]["code"]["enum"]
    )
    err_rs = (ROOT / "backend/src/api/error.rs").read_text(encoding="utf-8")
    m = re.search(r"pub fn code\(&self\)\s*->\s*&'static str\s*\{(.*?)\n    \}", err_rs, re.S)
    if not m:
        fail(errors, "Could not locate ApiError::code() in backend/src/api/error.rs")
    else:
        rust_codes = set(re.findall(r'"([a-z0-9_]+)"', m.group(1)))
        if err_enum != rust_codes:
            fail(
                errors,
                f"OpenAPI ErrorResponse.code enum {sorted(err_enum)} != ApiError::code() {sorted(rust_codes)}",
            )

    return spec


def check_openapi_route_examples(spec: dict[str, Any], errors: list[str]) -> None:
    """Verify internal arithmetic consistency across all POST /api/route 200 OpenAPI examples."""
    examples = (
        spec["paths"]["/api/route"]["post"]["responses"]["200"]["content"]["application/json"]["examples"]
    )
    for ex_name, ex_obj in examples.items():
        val = ex_obj.get("value")
        if not isinstance(val, dict):
            continue
        cands = val.get("candidates") or []
        fastest_id = val.get("fastest_id")
        detour_limit = float(val.get("detour_limit_min", 0.0))
        fastest = next((c for c in cands if c.get("id") == fastest_id), None)
        if fastest is None:
            fail(errors, f"OpenAPI example {ex_name}: fastest_id {fastest_id!r} not in candidates")
            continue
        f_dur = float(fastest["duration"])
        for c in cands:
            cid = c.get("id")
            dur = float(c["duration"])
            dist = float(c["distance"])
            extra = float(c["extra_minutes"])
            expected_extra = round((dur - f_dur) / 60.0, 3)
            if abs(extra - expected_extra) > 0.0011:
                fail(errors, f"OpenAPI example {ex_name}/{cid}: extra_minutes={extra} != {expected_extra}")
            expected_rpk = round(float(c["weighted_risk"]) / max(dist / 1000.0, 0.001), 3)
            if abs(float(c["risk_per_km"]) - expected_rpk) > 0.0011:
                fail(errors, f"OpenAPI example {ex_name}/{cid}: risk_per_km={c['risk_per_km']} != {expected_rpk}")
            expected_within = dur <= f_dur + detour_limit * 60.0 + 1e-6
            if bool(c["within_detour"]) != expected_within:
                fail(errors, f"OpenAPI example {ex_name}/{cid}: within_detour={c['within_detour']} != {expected_within}")
            pts_len = len((c.get("accident_points") or {}).get("features") or [])
            if int(c["points_shown"]) != pts_len:
                fail(errors, f"OpenAPI example {ex_name}/{cid}: points_shown={c['points_shown']} != {pts_len}")
            hr_len = len((c.get("high_risk_sections") or {}).get("features") or [])
            if hr_len != min(int(c["high_risk_total"]), 100):
                fail(errors, f"OpenAPI example {ex_name}/{cid}: high_risk_sections len={hr_len} != min({c['high_risk_total']}, 100)")


def check_cross_layer_limits(spec: dict[str, Any], errors: list[str]) -> None:
    rr_rs = (ROOT / "backend/src/api/route_response.rs").read_text(encoding="utf-8")
    val_ts = (ROOT / "frontend/src/api/validate.ts").read_text(encoding="utf-8")
    pre_ts = (ROOT / "frontend/src/navigation/preflight.ts").read_text(encoding="utf-8")

    schemas = spec["components"]["schemas"]
    nav = schemas["NavigationData"]["properties"]
    nav_sec = schemas["NavigationSection"]["properties"]
    cand = schemas["RouteCandidate"]["properties"]
    guidance = schemas["GuidanceStep"]["properties"]
    ls = schemas["LineString"]["properties"]

    expected = {
        "MAX_NAVIGATION_BYTES": 11_400_000,
        "NAV_MAX_LENGTH_M": int(nav["length_m"]["maximum"]),
        "NAV_MAX_VERTICES": int(ls["coordinates"]["maxItems"]),
        "NAV_MAX_SECTIONS": int(nav["sections"]["maxItems"]),
        "NAV_MAX_GUIDANCE_STEPS": int(nav["guidance"]["maxItems"]),
        "NAV_MAX_SEGMENT_INDEX": int(nav_sec["end_segment_index"]["maximum"]),
        "ROUTE_MAX_DISTANCE_M": int(cand["distance"]["maximum"]),
    }

    # Internal OpenAPI consistency
    if int(nav["vertex_distances_m"]["maxItems"]) != expected["NAV_MAX_VERTICES"]:
        fail(errors, "OpenAPI vertex_distances_m.maxItems != LineString.coordinates.maxItems")
    if int(nav["vertex_distances_m"]["items"]["maximum"]) != expected["NAV_MAX_LENGTH_M"]:
        fail(errors, "OpenAPI vertex_distances_m.items.maximum != NavigationData.length_m.maximum")
    if int(guidance["at_m"]["maximum"]) != expected["NAV_MAX_LENGTH_M"]:
        fail(errors, "OpenAPI GuidanceStep.at_m.maximum != NavigationData.length_m.maximum")
    if str(expected["MAX_NAVIGATION_BYTES"]) not in schemas["NavigationData"].get("description", ""):
        fail(errors, "OpenAPI NavigationData description does not document MAX_NAVIGATION_BYTES")

    # Rust route_response.rs consistency
    for name, val in expected.items():
        got = int(parse_rust_num(rr_rs, name))
        if got != val:
            fail(errors, f"route_response.rs {name}={got} != OpenAPI {val}")

    # Frontend validate.ts MAX_NAVIGATION_BYTES
    ts_bytes = int(parse_ts_const(val_ts, "MAX_NAVIGATION_BYTES"))
    if ts_bytes != expected["MAX_NAVIGATION_BYTES"]:
        fail(errors, f"validate.ts MAX_NAVIGATION_BYTES={ts_bytes} != {expected['MAX_NAVIGATION_BYTES']}")

    # Frontend preflight.ts literal checks
    for label, pattern in [
        ("NAV_MAX_VERTICES", rf"c\.length > {expected['NAV_MAX_VERTICES']}\b"),
        ("NAV_MAX_LENGTH_M", rf"n\.length_m > {expected['NAV_MAX_LENGTH_M']}\b"),
        ("NAV_MAX_SECTIONS", rf"n\.sections\.length > {expected['NAV_MAX_SECTIONS']}\b"),
    ]:
        if not re.search(pattern, pre_ts):
            fail(errors, f"frontend/src/navigation/preflight.ts does not match {label}={expected[label]}")


def check_timeout_budget(errors: list[str]) -> None:
    api_mod = (ROOT / "backend/src/api/mod.rs").read_text(encoding="utf-8")
    client_ts = (ROOT / "frontend/src/api/client.ts").read_text(encoding="utf-8")

    m_req = re.search(r"request_timeout:\s*Duration::from_millis\(([0-9_]+)\)", api_mod)
    m_tx = re.search(r"route_transfer_timeout:\s*Duration::from_millis\(([0-9_]+)\)", api_mod)
    if not m_req or not m_tx:
        fail(errors, "Could not parse default timeouts from backend/src/api/mod.rs")
        return
    req_ms = int(m_req.group(1).replace("_", ""))
    tx_ms = int(m_tx.group(1).replace("_", ""))
    fe_ms = int(parse_ts_const(client_ts, "ROUTE_TIMEOUT_MS"))
    if req_ms + tx_ms > fe_ms:
        fail(
            errors,
            f"Backend timeout sum ({req_ms}+{tx_ms}={req_ms + tx_ms}ms) exceeds frontend ROUTE_TIMEOUT_MS ({fe_ms}ms)",
        )


def check_toolchain_sync(errors: list[str]) -> None:
    cargo = (ROOT / "backend/Cargo.toml").read_text(encoding="utf-8")
    ci = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    pkg = json.loads((ROOT / "frontend/package.json").read_text(encoding="utf-8"))

    # Rust MSRV
    m_msrv = re.search(r'rust-version\s*=\s*"([0-9]+\.[0-9]+)"', cargo)
    if not m_msrv:
        fail(errors, "backend/Cargo.toml missing rust-version")
    else:
        msrv = m_msrv.group(1)
        ci_toolchains = [str(t) for t in ci["jobs"]["backend"]["strategy"]["matrix"]["toolchain"]]
        if msrv not in ci_toolchains:
            fail(errors, f"CI backend matrix {ci_toolchains} does not include Cargo.toml rust-version {msrv}")
        if f"FROM rust:{msrv}-" not in dockerfile:
            fail(errors, f"Dockerfile Rust builder image does not match rust-version {msrv}")

    # Node version
    node_engine = pkg.get("engines", {}).get("node", "")
    m_eng = re.search(r"([0-9]+)", node_engine)
    ci_node = str(
        next(
            s["with"]["node-version"]
            for s in ci["jobs"]["frontend"]["steps"]
            if s.get("uses", "").startswith("actions/setup-node")
        )
    )
    m_df_node = re.search(r"FROM node:([0-9]+)-", dockerfile)
    if not m_eng:
        fail(errors, "frontend/package.json missing engines.node")
    else:
        if m_eng.group(1) != ci_node:
            fail(errors, f"frontend/package.json engines.node ({node_engine}) major != CI node-version ({ci_node})")
        if not m_df_node or m_df_node.group(1) != ci_node:
            fail(errors, f"Dockerfile node major != CI node-version ({ci_node})")


def check_security_and_packaging(errors: list[str], tracked: list[str], gitignore: str) -> None:
    # No tracked secret files
    for f in tracked:
        name = Path(f).name
        if name.endswith(".key") or (name == ".env" or (name.startswith(".env.") and not name.endswith(".example"))):
            fail(errors, f"Secret/env file must not be tracked in git: {f}")

    # .gitignore covers *.key and .env
    for pat in ("*.key", ".env"):
        if pat not in gitignore.splitlines():
            fail(errors, f"Root .gitignore missing {pat!r}")

    # .dockerignore excludes secrets and never allows accident/ or staging
    di_lines = [ln.strip() for ln in (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()]
    if "**" not in di_lines:
        fail(errors, ".dockerignore should use default-deny '**' allowlist")
    for required in ("**/.env*", "**/*.key"):
        if required not in di_lines:
            fail(errors, f".dockerignore missing {required!r}")
    for forbidden_allow in ("!accident/", "!accident", "!backend/data/staging/", "!backend/data/staging"):
        if forbidden_allow in di_lines:
            fail(errors, f".dockerignore must not allow {forbidden_allow!r}")

    # Dockerfile invariants
    df = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    if "USER nonroot:nonroot" not in df:
        fail(errors, "Dockerfile must run as USER nonroot:nonroot")
    if "ARG VITE_ENABLE_SIMULATION=true" not in df:
        fail(errors, "Dockerfile must default ARG VITE_ENABLE_SIMULATION=true")
    for bf in SCHEMA3_BIN_FILES:
        if bf not in df:
            fail(errors, f"Dockerfile release stage does not verify schema-3 file {bf}")

    # Firestore rules deny-all check
    fs_path = ROOT / "deploy/firestore.rules"
    if not fs_path.is_file():
        fail(errors, "deploy/firestore.rules is missing")
    else:
        rules = fs_path.read_text(encoding="utf-8")
        # Strip // comments
        no_comments = "\n".join(ln.split("//", 1)[0] for ln in rules.splitlines())
        allows = re.findall(r"\ballow\b[^;]+;", no_comments)
        if not allows:
            fail(errors, "deploy/firestore.rules has no allow statements")
        for stmt in allows:
            if not re.search(r"if\s+false\s*;$", stmt.strip()):
                fail(errors, f"deploy/firestore.rules contains non-deny rule: {stmt.strip()}")


def main() -> int:
    errors: list[str] = []
    spec = check_openapi(errors)
    check_openapi_route_examples(spec, errors)
    check_cross_layer_limits(spec, errors)
    check_timeout_budget(errors)
    check_toolchain_sync(errors)
    tracked = tracked_files()
    gitignore = (ROOT / ".gitignore").read_text(encoding="utf-8")
    readme = ROOT / "README.md"
    check_markdown_policy(errors, tracked, readme.stat().st_size if readme.is_file() else None, gitignore)
    check_security_and_packaging(errors, tracked, gitignore)

    if errors:
        for e in errors:
            print(f"ERROR: {e}", file=sys.stderr)
        return 1
    print("All cross-layer, OpenAPI, toolchain, Markdown, packaging, and security invariants passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

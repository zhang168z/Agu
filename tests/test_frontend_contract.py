"""Static contract test verifying every frontend /api/v1 call matches a FastAPI route."""

from __future__ import annotations

import re
from pathlib import Path

from agu.config import Settings
from agu.main import create_app

_REPO_ROOT = Path(__file__).resolve().parents[1]
_FRONTEND_SRC = _REPO_ROOT / "frontend" / "src"

_HELPER_METHOD = {
    "getJson": "GET",
    "postJson": "POST",
    "patchJson": "PATCH",
    "putJson": "PUT",
    "deleteJson": "DELETE",
}

_HELPER_CALL_RE = re.compile(
    r"\b(getJson|postJson|patchJson|putJson|deleteJson)\s*(?:<[^>]*>)?\s*\(\s*([`'\"])(/api/v1/[^`'\"]*)\2",
    re.DOTALL,
)
_FETCH_CALL_RE = re.compile(
    r"\bfetch\s*\(\s*([`'\"])(/api/v1/[^`'\"]*)\1(?:\s*,\s*\{([^}]*)\})?",
    re.DOTALL,
)
_FETCH_METHOD_RE = re.compile(
    r"\bmethod\s*:\s*['\"](GET|POST|PUT|PATCH|DELETE)['\"]",
    re.IGNORECASE,
)
_TEMPLATE_EXPR_RE = re.compile(r"\$\{[^}]+\}")

_REQUIRED_PR2_PATHS = {
    "/api/v1/workbench/watchlists",
    "/api/v1/workbench/playbooks",
    "/api/v1/paper-trading/position-size",
    "/api/v1/workbench/journal/attribution",
    "/api/v1/workbench/health",
    "/api/v1/workbench/sync/jobs",
}


def _normalize_path(raw: str) -> str:
    without_query = raw.split("?", 1)[0]
    normalized = _TEMPLATE_EXPR_RE.sub("{param}", without_query)
    # Strip trailing slash if not root
    if len(normalized) > 1 and normalized.endswith("/"):
        normalized = normalized[:-1]
    return normalized


def _extract_frontend_calls() -> list[tuple[str, int, str, str]]:
    calls: list[tuple[str, int, str, str]] = []
    for path in sorted(_FRONTEND_SRC.rglob("*")):
        if path.suffix not in {".ts", ".tsx"} or path.name.endswith(".test.ts"):
            continue
        text = path.read_text(encoding="utf-8")
        rel = path.relative_to(_REPO_ROOT).as_posix()

        for match in _HELPER_CALL_RE.finditer(text):
            helper, _quote, raw_url = match.groups()
            line_no = text.count("\n", 0, match.start()) + 1
            calls.append((rel, line_no, _HELPER_METHOD[helper], _normalize_path(raw_url)))

        for match in _FETCH_CALL_RE.finditer(text):
            _quote, raw_url, opts = match.groups()
            method_match = _FETCH_METHOD_RE.search(opts or "")
            method = method_match.group(1).upper() if method_match else "GET"
            line_no = text.count("\n", 0, match.start()) + 1
            calls.append((rel, line_no, method, _normalize_path(raw_url)))
    return calls


def _compile_openapi_route(path_template: str) -> re.Pattern[str]:
    escaped = re.escape(path_template)
    pattern = re.sub(r"\\\{[^}]+\\\}", r"[^/]+", escaped)
    return re.compile(rf"^{pattern}$")


def test_frontend_api_calls_match_backend_routes(tmp_path: Path) -> None:
    app = create_app(Settings(tmp_path / "data", "INFO", 1, "512MB", 1, 1))
    openapi_paths = app.openapi()["paths"]
    routes = [
        (_compile_openapi_route(path_tmpl), {m.upper() for m in ops.keys()})
        for path_tmpl, ops in openapi_paths.items()
    ]

    discovered = _extract_frontend_calls()
    assert len(discovered) >= 20, f"Expected >=20 frontend API calls, got {len(discovered)}"

    unmatched: list[str] = []
    for rel, line_no, method, norm_path in discovered:
        concrete = norm_path.replace("{param}", "sample_param")
        matched = any(
            regex.match(concrete) and method in methods
            for regex, methods in routes
        )
        if not matched:
            unmatched.append(f"{rel}:{line_no} -> {method} {norm_path}")

    assert not unmatched, "Unmatched frontend API calls:\n" + "\n".join(unmatched)

    seen_paths = {norm_path for _rel, _line, _method, norm_path in discovered}
    missing_pr2 = sorted(_REQUIRED_PR2_PATHS - seen_paths)
    assert not missing_pr2, f"Missing expected PR-2 wired endpoints: {missing_pr2}"

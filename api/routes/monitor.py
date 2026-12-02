import hashlib
import json
import os
import re
import time
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable, Optional, Dict
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

from api.monitoring import system_monitor, EventType
from api.platform_health import collect_platform_health

router = APIRouter()

MAX_CSP_REPORT_BYTES = 16 * 1024
MAX_MONITOR_EVENTS_LIMIT = 100
PUBLIC_MONITOR_CACHE_HEADERS = {
    "Cache-Control": "public, max-age=0, s-maxage=30, stale-while-revalidate=120",
    "CDN-Cache-Control": "public, s-maxage=30, stale-while-revalidate=120",
    "Vercel-CDN-Cache-Control": "public, s-maxage=30, stale-while-revalidate=120",
}
PUBLIC_MONITOR_MEMORY_TTL_SECONDS = 30
_public_monitor_memory_cache: Dict[str, tuple[float, Dict[str, Any]]] = {}


def _public_monitor_response(payload: Dict) -> JSONResponse:
    return JSONResponse(payload, headers=PUBLIC_MONITOR_CACHE_HEADERS)


async def _cached_public_monitor_response(
    key: str,
    loader: Callable[[], Awaitable[Dict[str, Any]]],
    ttl_seconds: int = PUBLIC_MONITOR_MEMORY_TTL_SECONDS,
) -> JSONResponse:
    now = time.monotonic()
    cached = _public_monitor_memory_cache.get(key)
    if cached and now - cached[0] < ttl_seconds:
        return _public_monitor_response(cached[1])

    payload = await loader()
    _public_monitor_memory_cache[key] = (now, payload)
    return _public_monitor_response(payload)


def _is_production_runtime() -> bool:
    return os.getenv("VERCEL_ENV") == "production"


def _mask_monitor_identifier(value: str) -> str:
    """Return a stable, non-reversible label for public monitor output."""
    digest = hashlib.sha256(value.encode("utf-8")).hexdigest()[:12]
    return f"client:{digest}"


def _redact_ips_in_text(text: str) -> str:
    """Mask IPv4/IPv6 literals that may appear in public monitor message strings."""
    if not text:
        return text
    redacted = re.sub(
        r"\b(?:(?:25[0-5]|2[0-4]\d|[01]?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|[01]?\d?\d)\b",
        "[redacted-ip]",
        text,
    )

    def _replace_ipv6(match: re.Match[str]) -> str:
        value = match.group(0)
        # Decimal HH:MM(:SS) wall-clock times are not IPs.
        if re.fullmatch(r"\d{1,2}:\d{2}(?::\d{2})?", value):
            return value
        # Require hex letters or :: so pure decimal colon groups are left alone.
        if "::" not in value and not re.search(r"[A-Fa-f]", value):
            return value
        return "[redacted-ip]"

    redacted = re.sub(
        r"\b(?:[0-9a-fA-F]{0,4}:){2,7}[0-9a-fA-F]{0,4}\b",
        _replace_ipv6,
        redacted,
    )
    return redacted


def _redact_monitor_event(event: Dict) -> Dict:
    if not isinstance(event, dict):
        return event
    redacted = dict(event)
    for key in ("ip", "client_ip"):
        if redacted.get(key):
            redacted[key] = _mask_monitor_identifier(str(redacted[key]))
    details = dict(redacted.get("details") or {})
    for key in ("ip", "client_ip"):
        if details.get(key):
            details[key] = _mask_monitor_identifier(str(details[key]))
    if details:
        redacted["details"] = details
    if isinstance(redacted.get("message"), str):
        redacted["message"] = _redact_ips_in_text(redacted["message"])
    return redacted


def _tokens_match(provided: str, expected: str) -> bool:
    """Constant-time compare; unequal lengths are a mismatch (never raise)."""
    if not provided or not expected or len(provided) != len(expected):
        return False
    from api.config import secure_compare

    return secure_compare(provided, expected)


def _monitor_admin_token_ok(request: Request) -> bool:
    admin_token = os.getenv("MONITOR_ADMIN_TOKEN", "").strip()
    if not admin_token:
        return False
    provided = request.headers.get("x-monitor-admin-token", "").strip()
    return _tokens_match(provided, admin_token)


def _require_monitor_admin(request: Request) -> None:
    admin_token = os.getenv("MONITOR_ADMIN_TOKEN", "").strip()
    if admin_token:
        provided = request.headers.get("x-monitor-admin-token", "").strip()
        if _tokens_match(provided, admin_token):
            return
        raise HTTPException(status_code=403, detail="Monitor admin token required")

    if _is_production_runtime():
        raise HTTPException(status_code=403, detail="Monitor admin actions are disabled")


@router.post("/api/csp-report", tags=["system-monitor"], summary="CSP violation report")
async def receive_csp_report(request: Request):
    """
    Accept browser CSP violation reports without storing sensitive request bodies.
    """
    try:
        content_length = int(request.headers.get("content-length") or "0")
    except ValueError:
        content_length = 0
    if content_length > MAX_CSP_REPORT_BYTES:
        raise HTTPException(status_code=413, detail="CSP report is too large")

    raw_body = await request.body()
    if len(raw_body) > MAX_CSP_REPORT_BYTES:
        raise HTTPException(status_code=413, detail="CSP report is too large")

    try:
        payload = json.loads(raw_body.decode("utf-8")) if raw_body else {}
    except Exception:
        payload = {}

    report = payload.get("csp-report") if isinstance(payload, dict) else None
    details = (
        report
        if isinstance(report, dict)
        else {"report_keys": list(payload.keys())[:8] if isinstance(payload, dict) else []}
    )

    if system_monitor is not None:
        system_monitor.log_event(
            "CSP violation report received",
            EventType.INFO,
            details,
            "security_monitor",
        )

    return {
        "success": True,
        "accepted": True,
        "timestamp": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
    }


@router.get("/monitor/health", tags=["system-monitor"], summary="Detailed monitor health")
@router.get(
    "/api/monitor/health", tags=["system-monitor"], summary="Detailed monitor health"
)
async def get_monitor_health():
    """
    Comprehensive health check with all service statuses
    """
    if system_monitor is None:
        return {
            "status": "degraded",
            "checks": [],
            "timestamp": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            "note": "System monitor not initialized - using fallback",
        }
    return await _cached_public_monitor_response(
        "monitor_health",
        system_monitor.check_health,
        ttl_seconds=15,
    )


@router.get("/monitor/metrics", tags=["system-monitor"], summary="Monitor metrics")
@router.get("/api/monitor/metrics", tags=["system-monitor"], summary="Monitor metrics")
async def get_monitor_metrics():
    """
    Get system metrics including endpoint performance
    """
    if system_monitor is None:
        return {
            "status": "degraded",
            "uptime_seconds": 0,
            "uptime_human": "unknown",
            "summary": {"healthy": 0, "degraded": 0, "unhealthy": 0, "total": 0},
            "timestamp": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            "note": "System monitor not initialized - using fallback",
        }
    metrics = system_monitor.get_metrics()
    return metrics


@router.get("/monitor/docs", tags=["system-monitor"], summary="Monitor API reference")
@router.get("/api/monitor/docs", tags=["system-monitor"], summary="Monitor API reference")
async def get_monitor_docs():
    """
    Structured monitor reference data for the System Monitor frontend and API docs shortcuts.
    """
    return {
        "title": "System Monitor API",
        "description": "Reference metadata for monitor endpoints, status meanings, and documentation links.",
        "generated_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "docs_links": {
            "openapi": "/api/docs",
            "redoc": "/api/redoc",
            "health_json": "/api/monitor/health",
            "status_json": "/api/monitor/status",
            "hosting_surfaces": "/api/monitor/hosting-surfaces",
            "external_services": "/api/monitor/external-services",
        },
        "status_legend": [
            {
                "status": "healthy",
                "label": "Healthy",
                "description": "Service is responding normally and within expected thresholds.",
            },
            {
                "status": "degraded",
                "label": "Degraded",
                "description": "Service is responding but has configuration, latency, or quota pressure.",
            },
            {
                "status": "unhealthy",
                "label": "Unhealthy",
                "description": "Service is unavailable or returning failed checks.",
            },
            {
                "status": "unknown",
                "label": "Unknown",
                "description": "No reliable signal is currently available for that check.",
            },
        ],
        "event_types": [
            {
                "type": "critical",
                "description": "Immediate action required. User-facing failure or major outage.",
            },
            {
                "type": "error",
                "description": "A request or integration failed and should be investigated.",
            },
            {
                "type": "warning",
                "description": "Non-fatal degradation, quota pressure, or performance anomaly.",
            },
            {
                "type": "info",
                "description": "Operational informational event or monitoring update.",
            },
            {
                "type": "success",
                "description": "Successful remediation or recovery event.",
            },
        ],
        "endpoint_groups": [
            {
                "title": "Overview & Health",
                "description": "Use these endpoints for top-level status and health diagnostics.",
                "endpoints": [
                    {
                        "method": "GET",
                        "path": "/api/monitor/status",
                        "summary": "Quick status payload for lightweight checks and summaries.",
                    },
                    {
                        "method": "GET",
                        "path": "/api/monitor/health",
                        "summary": "Detailed health report with component checks and overall status.",
                    },
                    {
                        "method": "GET",
                        "path": "/api/monitor/metrics",
                        "summary": "Aggregated request metrics, endpoint performance, and event counts.",
                    },
                ],
            },
            {
                "title": "Events & Incidents",
                "description": "Inspect warnings, errors, and resolution history from the monitor.",
                "endpoints": [
                    {
                        "method": "GET",
                        "path": "/api/monitor/events",
                        "summary": "Fetch recent monitor events with optional filtering.",
                    },
                    {
                        "method": "POST",
                        "path": "/api/monitor/events/{event_id}/resolve",
                        "summary": "Mark an event as resolved from the dashboard.",
                    },
                ],
            },
            {
                "title": "Platform & Surfaces",
                "description": "Reference live platform health, surface deployments, and core integrations.",
                "endpoints": [
                    {
                        "method": "GET",
                        "path": "/api/monitor/external-services",
                        "summary": "Live health for external services such as OpenRouter, GitHub, Vercel, Last.fm, and analytics.",
                    },
                    {
                        "method": "GET",
                        "path": "/api/monitor/platform-health",
                        "summary": "Cross-check core APIs, integration readiness, and safe integration env presence.",
                    },
                    {
                        "method": "GET",
                        "path": "/api/integrations/status",
                        "summary": "Safe readiness status for Supabase, WHOOP, Withings, and Google Calendar integrations.",
                    },
                    {
                        "method": "GET",
                        "path": "/api/monitor/hosting-surfaces",
                        "summary": "Status for custom-domain, Vercel deployment, GitHub Pages, and safe runtime env presence.",
                    },
                ],
            },
            {
                "title": "Media & Content APIs",
                "description": "Access recent media activity, TMDB movie posters, and Google Books covers.",
                "endpoints": [
                    {
                        "method": "GET",
                        "path": "/api/music/recent",
                        "summary": "Fetch recent Last.fm listening history with 25s cache.",
                    },
                    {
                        "method": "GET",
                        "path": "/api/posters/movie",
                        "summary": "Fetch movie and TV show poster URLs from TMDB API.",
                    },
                    {
                        "method": "GET",
                        "path": "/api/posters/book",
                        "summary": "Fetch book covers from Google Books or Open Library.",
                    },
                ],
            },
            {
                "title": "Analytics & Health Vitals",
                "description": "Authoritative reach metrics and sanitized biometric health vitals.",
                "endpoints": [
                    {
                        "method": "GET",
                        "path": "/api/analytics/reach",
                        "summary": "Authoritative reach and total views count from Firestore.",
                    },
                    {
                        "method": "GET",
                        "path": "/api/health-vitals/summary",
                        "summary": "Public sanitized health vitals summary backed by Supabase when configured.",
                    },
                    {
                        "method": "POST",
                        "path": "/api/health-vitals/sync",
                        "summary": "Protected health summary upsert or polling sync for WHOOP/Withings.",
                    },
                ],
            },
            {
                "title": "OAuth & Provider Sync",
                "description": "Calendar availability, OAuth linking, and background provider synchronization.",
                "endpoints": [
                    {
                        "method": "POST",
                        "path": "/api/integrations/sync-all",
                        "summary": "Protected sync for all connected health and calendar providers.",
                    },
                    {
                        "method": "POST",
                        "path": "/api/integrations/{provider}/disconnect",
                        "summary": "Protected disconnect for whoop, withings, or google_calendar.",
                    },
                    {
                        "method": "GET",
                        "path": "/api/calendar/availability",
                        "summary": "Google Calendar free/busy availability when OAuth is connected.",
                    },
                    {
                        "method": "GET",
                        "path": "/api/integrations/google-calendar/connect",
                        "summary": "Start Google Calendar OAuth for free/busy availability.",
                    },
                    {
                        "method": "GET",
                        "path": "/api/integrations/whoop/connect",
                        "summary": "Start WHOOP OAuth for sanitized recovery, sleep, and strain summaries.",
                    },
                    {
                        "method": "GET",
                        "path": "/api/integrations/withings/connect",
                        "summary": "Start Withings OAuth for weight and body metric summaries.",
                    },
                ],
            },
        ],
    }


@router.get(
    "/monitor/external-services",
    tags=["system-monitor"],
    summary="External service status",
)
@router.get(
    "/api/monitor/external-services",
    tags=["system-monitor"],
    summary="External service status",
)
async def get_monitor_external_services():
    """
    Live status for external and integration services surfaced in the monitor UI
    """
    if system_monitor is None:
        return {
            "services": [],
            "timestamp": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            "note": "System monitor not initialized - using fallback",
        }
    return await _cached_public_monitor_response(
        "monitor_external_services",
        system_monitor.get_external_services_status,
    )


@router.get(
    "/monitor/hosting-surfaces",
    tags=["system-monitor"],
    summary="Deployment surface status",
)
@router.get(
    "/api/monitor/hosting-surfaces",
    tags=["system-monitor"],
    summary="Deployment surface status",
)
async def get_monitor_hosting_surfaces():
    """
    Live status for public hosting surfaces and safe runtime env presence.
    """
    if system_monitor is None:
        return {
            "surfaces": [],
            "timestamp": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            "note": "System monitor not initialized - using fallback",
        }
    return await _cached_public_monitor_response(
        "monitor_hosting_surfaces",
        system_monitor.get_hosting_surfaces_status,
    )


@router.get("/monitor/events", tags=["system-monitor"], summary="Monitor event stream")
@router.get("/api/monitor/events", tags=["system-monitor"], summary="Monitor event stream")
async def get_monitor_events(
    request: Request,
    limit: int = 100,
    event_type: Optional[str] = None,
    resolved_only: Optional[bool] = None,
):
    """
    Get system events with optional filtering
    """
    event_type_enum = None
    if event_type:
        try:
            event_type_enum = EventType(event_type)
        except ValueError:
            raise HTTPException(
                status_code=400, detail=f"Invalid event type: {event_type}"
            )

    if system_monitor is None:
        return {
            "events": [],
            "count": 0,
            "timestamp": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            "note": "System monitor not initialized - using fallback",
        }
    safe_limit = max(1, min(limit, MAX_MONITOR_EVENTS_LIMIT))
    events = system_monitor.get_events(
        limit=safe_limit, event_type=event_type_enum, resolved_only=resolved_only
    )
    if not _monitor_admin_token_ok(request):
        events = [_redact_monitor_event(event) for event in events]
    return {
        "events": events,
        "count": len(events),
        "timestamp": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
    }


@router.post(
    "/api/monitor/events/{event_id}/resolve",
    tags=["system-monitor"],
    summary="Resolve a monitor event",
)
async def resolve_monitor_event(event_id: str, request: Request):
    """
    Mark a system event as resolved
    """
    # This route mutates monitor state; production requires an explicit admin token.
    _require_monitor_admin(request)
    if system_monitor is None:
        raise HTTPException(status_code=503, detail="Monitor service temporarily unavailable")
    success = system_monitor.resolve_event(event_id)
    if not success:
        raise HTTPException(status_code=404, detail=f"Event not found: {event_id}")

    return {
        "success": True,
        "message": "Event resolved",
        "event_id": event_id,
        "timestamp": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
    }


@router.get("/monitor/status", tags=["system-monitor"], summary="Quick monitor status")
@router.get("/api/monitor/status", tags=["system-monitor"], summary="Quick monitor status")
async def get_monitor_status():
    """
    Quick status check for load balancers
    """
    if system_monitor is None:
        return {
            "status": "degraded",
            "timestamp": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            "version": "3.0.0",
            "environment": os.getenv("VERCEL_ENV", "local"),
            "uptime_seconds": 0,
            "uptime_human": "unknown",
            "summary": {"healthy": 0, "degraded": 0, "unhealthy": 0, "total": 0},
            "runtime": {"environment": os.getenv("VERCEL_ENV", "local"), "platform": "vercel"},
            "docs": {
                "openapi": "/api/docs",
                "redoc": "/api/redoc",
            },
            "note": "System monitor not initialized - using fallback",
        }

    metrics = system_monitor.get_metrics()
    return _public_monitor_response({
        "status": "ok",
        "timestamp": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "version": "3.0.0",
        "environment": os.getenv("VERCEL_ENV", "local"),
        "uptime_seconds": metrics["uptime_seconds"],
        "uptime_human": metrics["uptime_human"],
        "summary": metrics["summary"],
        "runtime": system_monitor.get_runtime_environment(),
        "docs": {
            "openapi": "/api/docs",
            "redoc": "/api/redoc",
            "monitor_reference": "/api/monitor/docs",
            "hosting_surfaces": "/api/monitor/hosting-surfaces",
            "platform_health": "/api/monitor/platform-health",
        },
    })


@router.get(
    "/api/monitor/platform-health",
    tags=["system-monitor"],
    summary="Platform API and integration health matrix",
)
async def get_monitor_platform_health():
    """Safe cross-check of core APIs, OAuth readiness, and integration env presence."""
    return await _cached_public_monitor_response(
        "monitor_platform_health",
        collect_platform_health,
    )


@router.get(
    "/monitor/portfolio-catalog",
    tags=["system-monitor"],
    summary="Portfolio pages and API route health catalog",
)
@router.get(
    "/api/monitor/portfolio-catalog",
    tags=["system-monitor"],
    summary="Portfolio pages and API route health catalog",
)
async def get_monitor_portfolio_catalog():
    """Live probe matrix for every public page and primary API used by the portfolio."""
    from api.platform_health import probe_portfolio_catalog

    return await _cached_public_monitor_response(
        "monitor_portfolio_catalog",
        probe_portfolio_catalog,
        ttl_seconds=45,
    )


@router.get("/api/monitor/real-time")
async def get_real_time_metrics():
    """Get real-time system metrics for live dashboard"""
    if system_monitor is None:
        return {
            "active_connections": 0,
            "requests_per_second": 0.0,
            "error_rate_per_minute": 0.0,
            "memory_trend": [],
            "cpu_trend": [],
            "response_time_trend": [],
            "uptime_seconds": 0.0,
            "last_deployment": None,
        }
    metrics = dict(system_monitor.real_time_metrics)
    metrics["memory_trend"] = list(system_monitor.real_time_metrics["memory_trend"])
    metrics["cpu_trend"] = list(system_monitor.real_time_metrics["cpu_trend"])
    metrics["response_time_trend"] = list(system_monitor.real_time_metrics["response_time_trend"])
    return metrics


@router.get("/monitor/engineering", tags=["system-monitor"], summary="Engineering notebook telemetry")
@router.get("/api/monitor/engineering", tags=["system-monitor"], summary="Engineering notebook telemetry")
async def get_engineering_snapshot():
    """Bundled live telemetry for the Engineering Notebook page."""
    generated_at = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")

    if system_monitor is None:
        return {
            "generated_at": generated_at,
            "status": "degraded",
            "uptime_human": "unknown",
            "uptime_seconds": 0,
            "summary": {"healthy": 0, "degraded": 0, "unhealthy": 0, "total": 0},
            "total_requests": 0,
            "error_rate": 0,
            "avg_latency_ms": None,
            "requests_per_second": 0,
            "response_time_trend": [],
            "cpu_trend": [],
            "note": "System monitor not initialized",
        }

    metrics = system_monitor.get_metrics()
    realtime = dict(system_monitor.real_time_metrics)
    health = await system_monitor.check_health()
    endpoints = metrics.get("endpoints") or []
    latencies = [
        float(ep.get("avg_response_time_ms") or ep.get("avg_response_ms") or 0)
        for ep in endpoints
        if float(ep.get("avg_response_time_ms") or ep.get("avg_response_ms") or 0) > 0
    ]
    avg_latency = round(sum(latencies) / len(latencies)) if latencies else None

    summary = metrics.get("summary") or {}
    checks = health.get("checks") or []
    healthy = sum(1 for c in checks if c.get("status") == "healthy")
    degraded = sum(1 for c in checks if c.get("status") == "degraded")
    unhealthy = sum(1 for c in checks if c.get("status") == "unhealthy")
    service_summary = {
        "healthy": healthy,
        "degraded": degraded,
        "unhealthy": unhealthy,
        "total": len(checks) or summary.get("monitored_endpoints", 0),
    }

    return {
        "generated_at": generated_at,
        "status": health.get("status", "ok"),
        "uptime_human": metrics.get("uptime_human"),
        "uptime_seconds": metrics.get("uptime_seconds"),
        "summary": service_summary,
        "total_requests": metrics.get("total_requests", 0),
        "error_rate": metrics.get("error_rate", 0),
        "avg_latency_ms": avg_latency,
        "requests_per_second": realtime.get("requests_per_second", 0),
        "response_time_trend": list(realtime.get("response_time_trend") or []),
        "cpu_trend": list(realtime.get("cpu_trend") or []),
        "endpoints": endpoints,
    }


@router.get("/api/monitor/deployments")
async def get_deployment_history():
    """Get deployment history and change tracking"""
    if system_monitor is None:
        return {
            "current_deployment": None,
            "deployment_history": [],
            "recent_changes": [],
        }
    return {
        "current_deployment": system_monitor.current_deployment,
        "deployment_history": list(system_monitor.deployment_history),
        "recent_changes": list(system_monitor.deployment_changes)[-10:],  # Last 10 changes
    }


@router.post("/api/monitor/web-vitals")
async def track_web_vitals(request: Request, vitals: Dict[str, float]):
    """Track Core Web Vitals from frontend"""
    from api.config import check_rate_limit, get_client_ip

    client_ip = get_client_ip(request)
    if not check_rate_limit(f"vitals:{client_ip}"):
        raise HTTPException(status_code=429, detail="Too many web vitals reports")
    if system_monitor is not None:
        system_monitor.track_web_vitals(vitals)
    return {"status": "recorded"}


@router.get("/api/monitor/security")
async def get_security_status(request: Request):
    """Get security monitoring data"""
    if system_monitor is None:
        return {
            "security_events": [],
            "suspicious_ips": [],
            "rate_limits": {},
        }
    
    # Rate-limit diagnostics — use snapshot() so Upstash backends do not 500
    from api.config import RATE_LIMIT_REQUESTS, RATE_LIMIT_WINDOW, get_rate_limit_store
    import time
    
    active_rate_limits = {}
    now = time.time()
    for ip, timestamps in get_rate_limit_store().snapshot().items():
        # Filter timestamps to the current window
        recent = [t for t in timestamps if now - t < RATE_LIMIT_WINDOW]
        if recent:
            active_rate_limits[_mask_monitor_identifier(str(ip))] = {
                "count": len(recent),
                "limit": RATE_LIMIT_REQUESTS,
                "remaining": max(0, RATE_LIMIT_REQUESTS - len(recent)),
                "reset_seconds": max(0, round(RATE_LIMIT_WINDOW - (now - recent[0]))),
            }

    suspicious_clients = [
        _mask_monitor_identifier(str(value))
        for value in list(system_monitor.suspicious_ips)
    ]
    security_events = [
        _redact_monitor_event(event) if not _monitor_admin_token_ok(request) else event
        for event in list(system_monitor.security_events)[-20:]
    ]
    return {
        "security_events": security_events,
        "suspicious_clients": suspicious_clients,
        "suspicious_ips": suspicious_clients,
        "rate_limits": active_rate_limits,
    }


@router.get("/api/monitor/ai-metrics")
async def get_ai_metrics():
    """Get AI usage and performance metrics"""
    if system_monitor is None:
        return {
            "openrouter_requests": 0,
            "openrouter_errors": 0,
            "ai_response_times": [],
            "model_usage": {},
            "token_usage": {"input": 0, "output": 0},
        }
    metrics = dict(system_monitor.ai_metrics)
    metrics["ai_response_times"] = list(system_monitor.ai_metrics["ai_response_times"])
    return metrics


@router.get("/api/docs/reference")
async def get_api_documentation():
    """Enhanced API documentation with 2026-era features"""
    base_url = os.getenv("VERCEL_URL", "http://localhost:8001")

    return {
        "title": "AssistMe API - 2026 Edition",
        "version": "3.0.0",
        "description": "AI-powered portfolio backend with advanced monitoring and analytics",
        "base_url": f"https://{base_url}"
        if base_url != "localhost:8001"
        else f"http://{base_url}",
        "endpoints": {
            "music": {
                "recent": {
                    "url": "/api/music/recent",
                    "method": "GET",
                    "description": "Get recent Last.fm listening history",
                    "parameters": {
                        "user": "Last.fm username (default: mbr63)",
                        "limit": "Number of tracks to return (default: 10)",
                    },
                }
            },
            "chat": {
                "conversation": {
                    "url": "/api/chat",
                    "method": "POST",
                    "description": "AI-powered conversation with context awareness",
                    "features": [
                        "Streaming responses",
                        "Memory management",
                        "Multi-model support",
                    ],
                }
            },
            "monitoring": {
                "health": {
                    "url": "/api/monitor/health",
                    "method": "GET",
                    "description": "Comprehensive system health check",
                },
                "metrics": {
                    "url": "/api/monitor/metrics",
                    "method": "GET",
                    "description": "Real-time performance metrics",
                },
                "real_time": {
                    "url": "/api/monitor/real-time",
                    "method": "GET",
                    "description": "Live system metrics for dashboard",
                },
                "deployments": {
                    "url": "/api/monitor/deployments",
                    "method": "GET",
                    "description": "Deployment history and change tracking",
                },
                "security": {
                    "url": "/api/monitor/security",
                    "method": "GET",
                    "description": "Security monitoring and threat detection",
                },
                "ai_metrics": {
                    "url": "/api/monitor/ai-metrics",
                    "method": "GET",
                    "description": "AI model usage and performance analytics",
                },
                "events": {
                    "url": "/api/monitor/events",
                    "method": "GET",
                    "description": "System events and audit log",
                },
            },
            "github": {
                "repos": {
                    "url": "/api/github/repos/public",
                    "method": "GET",
                    "description": "Fetch public GitHub repositories with metrics",
                },
                "proxy": {
                    "url": "/api/github/proxy",
                    "method": "GET",
                    "description": "GitHub API proxy for additional endpoints",
                },
            },
            "posters": {
                "movie": {
                    "url": "/api/posters/movie",
                    "method": "GET",
                    "description": "Get movie or TV show poster from TMDB",
                    "parameters": {
                        "title": "Movie or show title",
                        "media_type": "movie or tv (default: movie)"
                    }
                },
                "book": {
                    "url": "/api/posters/book",
                    "method": "GET",
                    "description": "Get book cover from Google Books or Open Library",
                    "parameters": {
                        "title": "Book title",
                        "author": "Book author (optional)"
                    }
                },
                "batch": {
                    "url": "/api/posters/batch",
                    "method": "GET",
                    "description": "Fetch posters/covers for a list of items in batch",
                    "parameters": {
                        "items": "JSON array of items with type, title, author, id"
                    }
                }
            },
            "analytics": {
                "views": {
                    "url": "/api/analytics/views",
                    "method": "GET",
                    "description": "Get views metrics including total and daily counts",
                },
                "track": {
                    "url": "/api/analytics/track",
                    "method": "POST",
                    "description": "Track user interactions and events",
                },
                "reach": {
                    "url": "/api/analytics/reach",
                    "method": "GET",
                    "description": "Get single authoritative Reach/impressions views count from Firestore",
                }
            },
        },
        "features": {
            "ai_integration": "Multi-model AI with OpenRouter and Anthropic",
            "real_time_monitoring": "Live system metrics and health checks",
            "deployment_tracking": "Automated deployment change auditing",
            "security_monitoring": "Threat detection and rate limiting",
            "performance_analytics": "Core Web Vitals and response time tracking",
            "external_integrations": "GitHub, Last.fm, and analytics services",
        },
        "monitoring": {
            "health_checks": "Automated health verification for all services",
            "real_time_metrics": "Live dashboard with system performance",
            "deployment_auditing": "Complete change tracking during deployments",
            "security_alerts": "Real-time threat detection and notifications",
            "ai_performance": "Model usage analytics and optimization",
        },
        "deployment": {
            "platform": "Vercel with automated CI/CD",
            "monitoring": "Comprehensive system monitoring and alerting",
            "scaling": "Auto-scaling based on load and performance metrics",
            "backup": "Automated data backup and recovery systems",
        },
        "security": {
            "api_keys": "Environment-based key management",
            "rate_limiting": "Intelligent rate limiting per IP",
            "threat_detection": "Automated suspicious activity monitoring",
            "audit_logging": "Complete audit trail for all system changes",
        },
    }

import asyncio
import copy
import json
import logging
import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List

import httpx

logger = logging.getLogger(__name__)


class PortfolioAnalyticsStore:
    def __init__(self):
        self._lock = asyncio.Lock()
        self._session_ttl_seconds = 30 * 60
        # Use /tmp for Vercel serverless compatibility (read-only filesystem except /tmp)
        # Fallback to module directory for local development
        vercel_env = os.getenv("VERCEL_ENV") or os.getenv("VERCEL")
        if os.getenv("PORTFOLIO_LOCAL_ONLY") == "1":
            self._file_path = Path(__file__).resolve().parent.parent / ".cache/local-runtime/analytics.json"
        elif vercel_env:
            self._file_path = Path("/tmp") / "portfolio_analytics_data.json"
        else:
            self._file_path = Path(__file__).with_name("analytics_data.json")
        self._redis_url = (
            os.getenv("UPSTASH_REDIS_REST_URL", "").strip()
            or os.getenv("REDIS_REST_URL", "").strip()
            or os.getenv("KV_REST_API_URL", "").strip()
        ).rstrip("/")
        self._redis_token = (
            os.getenv("UPSTASH_REDIS_REST_TOKEN", "").strip()
            or os.getenv("REDIS_REST_TOKEN", "").strip()
            or os.getenv("KV_REST_API_TOKEN", "").strip()
        )
        self._firebase_api_key = (
            os.getenv("GEMINI_FIREBASE_API_KEY")
            or os.getenv("FIREBASE_API_KEY")
            or ""
        ).strip()
        self._memory_data = self._initial_data()
        self._file_sync_disabled = False

    @property
    def firestore_enabled(self) -> bool:
        return bool(self._firebase_api_key)

    @property
    def backend_name(self) -> str:
        if self.firestore_enabled:
            return "firestore"
        if self.redis_enabled:
            return "redis"
        if self._file_sync_disabled:
            return "memory"
        return "file"

    @property
    def redis_enabled(self) -> bool:
        return bool(self._redis_url and self._redis_token)

    def _today_key(self) -> str:
        return datetime.now(timezone.utc).strftime("%Y-%m-%d")

    def _week_key(self) -> str:
        now = datetime.now(timezone.utc)
        iso_year, iso_week, _ = now.isocalendar()
        return f"{iso_year}-W{iso_week:02d}"

    def _month_key(self) -> str:
        return datetime.now(timezone.utc).strftime("%Y-%m")

    def _daily_trend(self, daily_views: Dict[str, Any], days: int = 7) -> List[Dict[str, Any]]:
        today = datetime.now(timezone.utc).date()
        trend = []
        for offset in range(days - 1, -1, -1):
            date_key = (today - timedelta(days=offset)).isoformat()
            trend.append(
                {
                    "date": date_key,
                    "views": int(daily_views.get(date_key, 0) or 0),
                    "visitors": 0,
                    "sessions": 0,
                }
            )
        return trend

    def _week_views_from_daily(self, daily_views: Dict[str, Any]) -> int:
        today = datetime.now(timezone.utc).date()
        return sum(
            int(daily_views.get((today - timedelta(days=offset)).isoformat(), 0) or 0)
            for offset in range(7)
        )

    def _resolve_first_seen(self, data: Dict[str, Any], daily_views: Dict[str, Any]) -> int:
        first_seen = int(data.get("first_seen") or int(time.time()))
        if not daily_views:
            return first_seen

        try:
            oldest_key = min(daily_views.keys())
            oldest_ts = int(
                datetime.fromisoformat(oldest_key)
                .replace(tzinfo=timezone.utc)
                .timestamp()
            )
            return min(first_seen, oldest_ts)
        except ValueError:
            return first_seen

    def _metrics_from_data(self, data: Dict[str, Any], *, persistent: bool) -> Dict[str, Any]:
        today_key = self._today_key()
        week_key = self._week_key()
        month_key = self._month_key()
        daily_views = data.get("daily_views", {})
        total_views = int(data.get("total_views", 0))
        first_seen = self._resolve_first_seen(data, daily_views)
        this_week_stored = int(data.get("weekly_views", {}).get(week_key, 0))
        this_week = this_week_stored if this_week_stored > 0 else self._week_views_from_daily(daily_views)
        age_days = max(1, int((time.time() - first_seen) // 86400) + 1)
        return {
            "success": True,
            "views": {
                "total": total_views,
                "homepage_total": int(data.get("homepage_views", 0)),
                "unique_visitors": int(data.get("unique_visitors", 0)),
                "today": int(daily_views.get(today_key, 0)),
                "this_week": this_week,
                "this_month": int(data.get("monthly_views", {}).get(month_key, 0)),
            },
            "daily_trend": self._daily_trend(daily_views),
            "portfolio_age_days": age_days,
            "avg_views_per_day": round(total_views / max(age_days, 1), 1),
            "storage": {"backend": self.backend_name, "persistent": persistent},
            "timestamp": data.get("last_updated")
            or datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        }

    async def _redis_pipeline(self, commands: List[List[str]]) -> List[Any]:
        async with httpx.AsyncClient(timeout=5.0) as client:
            response = await client.post(
                f"{self._redis_url}/pipeline",
                headers={"Authorization": f"Bearer {self._redis_token}"},
                json=commands,
            )
            response.raise_for_status()
            payload = response.json()
            return [item.get("result") for item in payload]

    def _initial_data(self) -> Dict[str, Any]:
        return {
            "total_views": 0,
            "homepage_views": 0,
            "unique_visitors": 0,
            "daily_views": {},
            "weekly_views": {},
            "monthly_views": {},
            "recent_sessions": {},
            "first_seen": None,
            "last_updated": None,
        }

    async def _load_file_data(self) -> Dict[str, Any]:
        if self._file_sync_disabled:
            return copy.deepcopy(self._memory_data)

        if not self._file_path.exists():
            return copy.deepcopy(self._memory_data)

        try:
            data = json.loads(self._file_path.read_text())
            self._memory_data = data
            return copy.deepcopy(data)
        except (json.JSONDecodeError, OSError):
            return copy.deepcopy(self._memory_data)

    async def _save_file_data(self, data: Dict[str, Any]) -> None:
        self._memory_data = copy.deepcopy(data)

        if self._file_sync_disabled:
            return

        try:
            self._file_path.write_text(json.dumps(data))
        except OSError:
            self._file_sync_disabled = True

    def _prune_sessions(self, sessions: Dict[str, float]) -> Dict[str, float]:
        cutoff = time.time() - self._session_ttl_seconds
        return {
            session_id: last_seen
            for session_id, last_seen in sessions.items()
            if last_seen >= cutoff
        }

    def _prune_map(self, values: Dict[str, Any], max_entries: int) -> Dict[str, Any]:
        if len(values) <= max_entries:
            return values
        keep_keys = sorted(values.keys(), reverse=True)[:max_entries]
        return {key: values[key] for key in keep_keys}

    def _prune_period_maps(self, data: Dict[str, Any]) -> None:
        today = datetime.now(timezone.utc).date()
        daily_cutoff = (today - timedelta(days=120)).isoformat()
        daily_views = data.get("daily_views", {})
        data["daily_views"] = {
            key: value for key, value in daily_views.items() if key >= daily_cutoff
        }
        data["daily_views"] = self._prune_map(data["daily_views"], 120)
        data["weekly_views"] = self._prune_map(data.get("weekly_views", {}), 104)
        data["monthly_views"] = self._prune_map(data.get("monthly_views", {}), 36)

    async def track_visit(
        self,
        session_id: str,
        path: str,
        is_homepage: bool,
        referrer: str = "",
        user_agent: str = "",
    ) -> Dict[str, Any]:
        if self.firestore_enabled:
            return await self._track_visit_firestore(session_id, path, is_homepage, referrer, user_agent)
        if self.redis_enabled:
            return await self._track_visit_redis(session_id, path, is_homepage)
        return await self._track_visit_file(session_id, path, is_homepage, referrer, user_agent)

    async def _track_visit_redis(
        self,
        session_id: str,
        path: str,
        is_homepage: bool,
    ) -> Dict[str, Any]:
        today_key = self._today_key()
        week_key = self._week_key()
        month_key = self._month_key()
        session_key = f"portfolio:reach:session:{session_id}"
        updated_at = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        first_seen_exists = await self._redis_pipeline([["EXISTS", "portfolio:reach:first_seen"]])

        exists_result = await self._redis_pipeline([["EXISTS", session_key]])
        is_new_session = int(exists_result[0] or 0) == 0

        commands: List[List[str]] = [
            ["INCR", "portfolio:reach:views:total"],
            ["INCR", f"portfolio:reach:views:daily:{today_key}"],
            ["INCR", f"portfolio:reach:views:weekly:{week_key}"],
            ["INCR", f"portfolio:reach:views:monthly:{month_key}"],
            ["SET", "portfolio:reach:last_updated", updated_at],
            ["SET", "portfolio:reach:last_path", path or "/"],
        ]

        if int(first_seen_exists[0] or 0) == 0:
            commands.append(["SET", "portfolio:reach:first_seen", str(int(time.time()))])

        if is_homepage:
            commands.append(["INCR", "portfolio:reach:homepage:total"])

        # Refresh the session TTL on every hit (a sliding window, like the file backend), so an
        # active visitor is not counted as a new unique visitor 30 minutes after their first view.
        commands.insert(0, ["SETEX", session_key, str(self._session_ttl_seconds), "1"])
        if is_new_session:
            commands.append(["INCR", "portfolio:reach:visitors:unique"])

        await self._redis_pipeline(commands)
        return await self.get_metrics()

    async def _track_visit_file(
        self,
        session_id: str,
        path: str,
        is_homepage: bool,
        referrer: str,
        user_agent: str,
    ) -> Dict[str, Any]:
        async with self._lock:
            data = await self._load_file_data()
            data["recent_sessions"] = self._prune_sessions(data.get("recent_sessions", {}))

            is_new_session = session_id not in data["recent_sessions"]
            data["recent_sessions"][session_id] = time.time()
            data["total_views"] = int(data.get("total_views", 0)) + 1

            if is_homepage:
                data["homepage_views"] = int(data.get("homepage_views", 0)) + 1

            if is_new_session:
                data["unique_visitors"] = int(data.get("unique_visitors", 0)) + 1

            if not data.get("first_seen"):
                data["first_seen"] = int(time.time())

            today_key = self._today_key()
            week_key = self._week_key()
            month_key = self._month_key()
            data.setdefault("daily_views", {})
            data.setdefault("weekly_views", {})
            data.setdefault("monthly_views", {})
            data["daily_views"][today_key] = int(data["daily_views"].get(today_key, 0)) + 1
            data["weekly_views"][week_key] = int(data["weekly_views"].get(week_key, 0)) + 1
            data["monthly_views"][month_key] = int(data["monthly_views"].get(month_key, 0)) + 1
            data["last_updated"] = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
            data["last_path"] = path or "/"
            data["last_referrer"] = referrer or ""
            data["last_user_agent"] = user_agent[:200]
            self._prune_period_maps(data)

            await self._save_file_data(data)

        return await self.get_metrics()

    async def get_metrics(self) -> Dict[str, Any]:
        if self.firestore_enabled:
            return await self._get_metrics_firestore()
        if self.redis_enabled:
            return await self._get_metrics_redis()
        return await self._get_metrics_file()

    async def _get_metrics_redis(self) -> Dict[str, Any]:
        today_key = self._today_key()
        week_key = self._week_key()
        month_key = self._month_key()
        today = datetime.now(timezone.utc).date()
        trend_keys = [(today - timedelta(days=offset)).isoformat() for offset in range(6, -1, -1)]
        results = await self._redis_pipeline(
            [
                [
                    "MGET",
                    "portfolio:reach:views:total",
                    "portfolio:reach:homepage:total",
                    "portfolio:reach:visitors:unique",
                    "portfolio:reach:last_updated",
                    "portfolio:reach:first_seen",
                ],
                ["GET", f"portfolio:reach:views:daily:{today_key}"],
                ["GET", f"portfolio:reach:views:weekly:{week_key}"],
                ["GET", f"portfolio:reach:views:monthly:{month_key}"],
                ["MGET", *[f"portfolio:reach:views:daily:{key}" for key in trend_keys]],
            ]
        )

        totals = results[0] or [0, 0, 0, None, None]
        total_views = int(totals[0] or 0)
        first_seen = int(totals[4] or int(time.time()))
        age_days = max(1, int((time.time() - first_seen) // 86400) + 1)
        trend_values = results[4] or []
        return {
            "success": True,
            "views": {
                "total": total_views,
                "homepage_total": int(totals[1] or 0),
                "unique_visitors": int(totals[2] or 0),
                "today": int(results[1] or 0),
                "this_week": int(results[2] or 0),
                "this_month": int(results[3] or 0),
            },
            "daily_trend": [
                {
                    "date": key,
                    "views": int((trend_values[index] if index < len(trend_values) else 0) or 0),
                    "visitors": 0,
                    "sessions": 0,
                }
                for index, key in enumerate(trend_keys)
            ],
            "portfolio_age_days": age_days,
            "avg_views_per_day": round(total_views / max(age_days, 1), 1),
            "storage": {"backend": self.backend_name, "persistent": True},
            "timestamp": totals[3]
            or datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        }

    async def _get_metrics_file(self) -> Dict[str, Any]:
        data = await self._load_file_data()
        return self._metrics_from_data(data, persistent=False)

    async def _track_visit_firestore(
        self,
        session_id: str,
        path: str,
        is_homepage: bool,
        referrer: str = "",
        user_agent: str = "",
    ) -> Dict[str, Any]:
        base_url = "https://firestore.googleapis.com/v1/projects/mangeshrautarchive/databases/(default)/documents/analytics/metrics"
        url = f"{base_url}?key={self._firebase_api_key}"
        async with httpx.AsyncClient(timeout=5.0) as client:
            data = await self._load_firestore_data(client, url)
            data["recent_sessions"] = self._prune_sessions(data.get("recent_sessions", {}))
            is_new_session = session_id not in data["recent_sessions"]
            data["recent_sessions"][session_id] = time.time()
            data["total_views"] = int(data.get("total_views", 0)) + 1

            if is_homepage:
                data["homepage_views"] = int(data.get("homepage_views", 0)) + 1

            if is_new_session:
                data["unique_visitors"] = int(data.get("unique_visitors", 0)) + 1

            if not data.get("first_seen"):
                data["first_seen"] = int(time.time())

            today_key = self._today_key()
            week_key = self._week_key()
            month_key = self._month_key()
            data.setdefault("daily_views", {})
            data.setdefault("weekly_views", {})
            data.setdefault("monthly_views", {})
            data["daily_views"][today_key] = int(data["daily_views"].get(today_key, 0)) + 1
            data["weekly_views"][week_key] = int(data["weekly_views"].get(week_key, 0)) + 1
            data["monthly_views"][month_key] = int(data["monthly_views"].get(month_key, 0)) + 1
            data["last_updated"] = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
            data["last_path"] = path or "/"
            data["last_referrer"] = referrer or ""
            data["last_user_agent"] = user_agent[:200]
            self._prune_period_maps(data)

            try:
                await client.patch(url, json={"fields": self._to_firestore_fields(data)})
            except Exception as e:
                logger.error(f"Failed to save analytics to Firestore: {e}")

        return self._metrics_from_data(data, persistent=True)

    async def _get_metrics_firestore(self) -> Dict[str, Any]:
        base_url = "https://firestore.googleapis.com/v1/projects/mangeshrautarchive/databases/(default)/documents/analytics/metrics"
        url = f"{base_url}?key={self._firebase_api_key}"
        async with httpx.AsyncClient(timeout=5.0) as client:
            data = await self._load_firestore_data(client, url)

        return self._metrics_from_data(data, persistent=True)

    async def _load_firestore_data(self, client: httpx.AsyncClient, url: str) -> Dict[str, Any]:
        try:
            res = await client.get(url)
            if res.status_code != 200:
                return self._initial_data()
            return self._from_firestore_fields(res.json().get("fields", {}))
        except Exception:
            return self._initial_data()

    def _from_firestore_fields(self, fields: Dict[str, Any]) -> Dict[str, Any]:
        data = self._initial_data()
        data["total_views"] = self._field_int(fields, "total_views")
        data["homepage_views"] = self._field_int(fields, "homepage_views", 0)
        data["unique_visitors"] = self._field_int(fields, "unique_visitors", 0)
        data["first_seen"] = self._field_int(fields, "first_seen") or None
        data["last_updated"] = self._field_str(fields, "last_updated")
        data["last_path"] = self._field_str(fields, "last_path")
        data["last_referrer"] = self._field_str(fields, "last_referrer")
        data["last_user_agent"] = self._field_str(fields, "last_user_agent")
        data["daily_views"] = self._field_int_map(fields, "daily_views")
        data["weekly_views"] = self._field_int_map(fields, "weekly_views")
        data["monthly_views"] = self._field_int_map(fields, "monthly_views")
        data["recent_sessions"] = self._field_float_map(fields, "recent_sessions")
        return data

    def _to_firestore_fields(self, data: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "total_views": self._firestore_int(data.get("total_views", 0)),
            "homepage_views": self._firestore_int(data.get("homepage_views", 0)),
            "unique_visitors": self._firestore_int(data.get("unique_visitors", 0)),
            "first_seen": self._firestore_int(data.get("first_seen") or int(time.time())),
            "last_updated": self._firestore_str(data.get("last_updated", "")),
            "last_path": self._firestore_str(data.get("last_path", "")),
            "last_referrer": self._firestore_str(data.get("last_referrer", "")),
            "last_user_agent": self._firestore_str(data.get("last_user_agent", "")),
            "daily_views": self._firestore_int_map(data.get("daily_views", {})),
            "weekly_views": self._firestore_int_map(data.get("weekly_views", {})),
            "monthly_views": self._firestore_int_map(data.get("monthly_views", {})),
            "recent_sessions": self._firestore_float_map(data.get("recent_sessions", {})),
        }

    def _field_int(self, fields: Dict[str, Any], key: str, default: int = 0) -> int:
        try:
            return int(fields.get(key, {}).get("integerValue", default))
        except (TypeError, ValueError):
            return default

    def _field_str(self, fields: Dict[str, Any], key: str) -> str:
        return str(fields.get(key, {}).get("stringValue", "") or "")

    def _field_int_map(self, fields: Dict[str, Any], key: str) -> Dict[str, int]:
        map_fields = fields.get(key, {}).get("mapValue", {}).get("fields", {})
        return {name: self._field_int(map_fields, name) for name in map_fields}

    def _field_float_map(self, fields: Dict[str, Any], key: str) -> Dict[str, float]:
        map_fields = fields.get(key, {}).get("mapValue", {}).get("fields", {})
        result = {}
        for name, value in map_fields.items():
            try:
                result[name] = float(value.get("doubleValue", value.get("integerValue", 0)))
            except (TypeError, ValueError):
                result[name] = 0.0
        return result

    def _firestore_int(self, value: Any) -> Dict[str, str]:
        return {"integerValue": str(int(value or 0))}

    def _firestore_str(self, value: Any) -> Dict[str, str]:
        return {"stringValue": str(value or "")}

    def _firestore_int_map(self, values: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "mapValue": {
                "fields": {
                    str(key): self._firestore_int(value)
                    for key, value in values.items()
                }
            }
        }

    def _firestore_float_map(self, values: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "mapValue": {
                "fields": {
                    str(key): {"doubleValue": float(value or 0)}
                    for key, value in values.items()
                }
            }
        }


# Global instance with error handling for serverless environments
try:
    portfolio_analytics_store = PortfolioAnalyticsStore()
except Exception as e:
    logger.error(f"Failed to initialize PortfolioAnalyticsStore: {e}")
    # Create a minimal fallback that won't crash the API
    portfolio_analytics_store = None

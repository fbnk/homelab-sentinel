"""Optional read-only metric providers. Missing data is never zero-filled."""
import datetime
import json
import math
import os
import shutil
import subprocess
import time
import urllib.parse
import urllib.request
from pathlib import Path

STEP = 1800
WINDOW = 86400
MAX_RESPONSE = 1024 * 1024


def percentage(value):
    if type(value) not in (str, int, float):
        return None
    try:
        value = float(value)
        return round(value, 2) if math.isfinite(value) and 0 <= value <= 100 else None
    except (ValueError, OverflowError):
        return None


def history_grid(now):
    end = int(now) // STEP * STEP
    return range(end - WINDOW, end + 1, STEP)


def aligned_history(points, now):
    if not any(value is not None for value in points.values()):
        return []
    return [[stamp, points.get(stamp)] for stamp in history_grid(now)]


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class Prometheus:
    def __init__(self, base_url):
        self.base_url = base_url.rstrip("/")
        self.opener = urllib.request.build_opener(NoRedirect(), urllib.request.ProxyHandler({}))

    def query(self, endpoint, params, result_type, *, multiple=False):
        url = self.base_url + "/api/v1/" + endpoint + "?" + urllib.parse.urlencode(params)
        try:
            request = urllib.request.Request(url, headers={"Accept": "application/json"})
            with self.opener.open(request, timeout=5) as response:
                raw = response.read(MAX_RESPONSE + 1)
            if len(raw) > MAX_RESPONSE:
                return None
            payload = json.loads(raw)
            data = payload["data"]
            if payload["status"] != "success" or data["resultType"] != result_type:
                return None
            result = data["result"]
            if not isinstance(result, list) or not all(isinstance(row, dict) for row in result):
                return None
            if multiple:
                return result
            return result[0] if len(result) == 1 else None
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return None

    def current(self, expression, now):
        result = self.query("query", {"query": expression, "time": int(now)}, "vector")
        try:
            stamp, value = result["value"]
            stamp = float(stamp)
            if not math.isfinite(stamp) or not 0 <= now - stamp <= 120:
                return None
            return percentage(value)
        except (TypeError, KeyError, ValueError, OverflowError):
            return None

    def history(self, expression, now):
        grid = history_grid(now)
        result = self.query("query_range", {"query": expression, "start": grid.start,
                                            "end": grid[-1], "step": STEP}, "matrix")
        if result is None or not isinstance(result.get("values"), list):
            return []
        points = {}
        for pair in result["values"]:
            if not isinstance(pair, list) or len(pair) != 2:
                continue
            stamp, value = pair
            if type(stamp) not in (int, float) or not math.isfinite(stamp):
                continue
            if stamp == int(stamp) and int(stamp) in grid:
                points[int(stamp)] = percentage(value)
        return aligned_history(points, now)


def parse_sysstat(text, now):
    """Parse sadf -d -U CPU aggregate rows; timestamps are Unix seconds."""
    columns = None
    samples = {}
    for line in text.splitlines():
        if line.startswith("#"):
            columns = line.lstrip("# ").strip().split(";")
            continue
        if not columns:
            continue
        values = line.split(";")
        if len(values) != len(columns):
            continue
        row = dict(zip(columns, values))
        try:
            if row["CPU"] not in ("all", "-1"):
                continue
            stamp = int(row["timestamp"].split()[0])
            idle = percentage(row["%idle"])
            if idle is not None and now - WINDOW <= stamp <= now:
                samples[stamp] = round(100 - idle, 2)
        except (ValueError, KeyError, IndexError):
            continue
    return samples


def sysstat_history(directory, now=None):
    now = time.time() if now is None else now
    sadf = shutil.which("sadf")
    if not sadf:
        return []
    today = datetime.datetime.fromtimestamp(now).date()
    samples = {}
    for day in (today - datetime.timedelta(days=1), today):
        for suffix in ("%Y%m%d", "%d"):
            path = Path(directory) / day.strftime("sa" + suffix)
            if not path.is_file():
                continue
            try:
                result = subprocess.run([sadf, "-d", "-U", str(path), "--", "-u"],
                                        capture_output=True, text=True, timeout=10,
                                        env={**os.environ, "LC_ALL": "C"}, check=False)
                if result.returncode == 0:
                    samples.update(parse_sysstat(result.stdout, now))
            except (OSError, ValueError, subprocess.TimeoutExpired):
                continue
    buckets = {}
    for stamp, value in samples.items():
        buckets.setdefault(stamp // STEP * STEP, []).append(value)
    points = {stamp: round(sum(values) / len(values), 2) for stamp, values in buckets.items()}
    return aligned_history(points, now)

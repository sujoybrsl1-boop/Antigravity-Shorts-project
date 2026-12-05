"""Local HTTP Review Dashboard with HTML5 9:16 video player, approval gate, and upload status."""

from __future__ import annotations

import json
import logging
import re
import threading
import urllib.parse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from config.settings import Settings, load_settings
from shorts_automation.db import AutomationDB
from shorts_automation.scheduler import next_publish_slot
from shorts_automation.youtube_uploader import DuplicateUploadError, SafetyGateError, YouTubeUploader

logger = logging.getLogger("shorts_automation.dashboard")

SAFE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{3,140}$")


DASHBOARD_HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>US History &amp; Mysteries Shorts — Review Dashboard</title>
  <style>
    :root {
      --bg: #0b0f17;
      --card: #131a26;
      --border: #243044;
      --text: #e8eef8;
      --muted: #93a4bf;
      --gold: #e8b349;
      --green: #22c55e;
      --amber: #f59e0b;
      --red: #ef4444;
      --blue: #3b82f6;
    }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      background: var(--bg);
      color: var(--text);
      line-height: 1.45;
    }
    header {
      padding: 18px 24px;
      border-bottom: 1px solid var(--border);
      background: #0f1520;
      display: flex;
      flex-wrap: wrap;
      justify-content: space-between;
      align-items: center;
      gap: 12px;
    }
    h1 { margin: 0; font-size: 1.25rem; letter-spacing: 0.2px; }
    .sub { color: var(--muted); font-size: 0.86rem; }
    main { max-width: 1280px; margin: 0 auto; padding: 20px; display: grid; gap: 18px; }
    .grid-3 { display: grid; grid-template-columns: repeat(auto-fit, minmax(260px, 1fr)); gap: 14px; }
    .card {
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: 12px;
      padding: 16px;
    }
    .card h2 { margin: 0 0 10px; font-size: 1rem; color: var(--gold); }
    .badge {
      display: inline-block;
      padding: 3px 9px;
      border-radius: 999px;
      font-size: 0.76rem;
      font-weight: 600;
      text-transform: uppercase;
    }
    .b-ok { background: rgba(34,197,94,0.18); color: #86efac; border: 1px solid rgba(34,197,94,0.4); }
    .b-warn { background: rgba(245,158,11,0.18); color: #fcd34d; border: 1px solid rgba(245,158,11,0.4); }
    .b-bad { background: rgba(239,68,68,0.18); color: #fca5a5; border: 1px solid rgba(239,68,68,0.4); }
    .b-info { background: rgba(59,130,246,0.18); color: #93c5fd; border: 1px solid rgba(59,130,246,0.4); }
    button {
      background: #1f2b3f;
      color: var(--text);
      border: 1px solid var(--border);
      padding: 8px 13px;
      border-radius: 8px;
      cursor: pointer;
      font-size: 0.85rem;
      font-weight: 600;
    }
    button:hover { border-color: var(--gold); }
    button.primary { background: #b47b19; border-color: var(--gold); color: #fff; }
    button.good { background: #15803d; border-color: #22c55e; color: #fff; }
    button.danger { background: #991b1b; border-color: #ef4444; color: #fff; }
    button:disabled { opacity: 0.45; cursor: not-allowed; }
    .row { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
    .workspace { display: grid; grid-template-columns: 1.1fr 1.2fr; gap: 18px; }
    @media (max-width: 920px) { .workspace { grid-template-columns: 1fr; } }
    table { width: 100%; border-collapse: collapse; font-size: 0.87rem; }
    th, td { text-align: left; padding: 9px 8px; border-bottom: 1px solid var(--border); }
    th { color: var(--muted); font-weight: 600; }
    tr.selected { background: rgba(232,179,73,0.1); }
    tr.clickable { cursor: pointer; }
    tr.clickable:hover { background: rgba(255,255,255,0.03); }
    .player-wrap {
      display: flex;
      gap: 16px;
      flex-wrap: wrap;
      align-items: flex-start;
    }
    video {
      width: 270px;
      height: 480px;
      background: #000;
      border-radius: 10px;
      border: 1px solid var(--border);
    }
    .meta-col { flex: 1; min-width: 240px; }
    pre {
      background: #090d14;
      border: 1px solid var(--border);
      padding: 10px;
      border-radius: 8px;
      overflow-x: auto;
      font-size: 0.8rem;
      white-space: pre-wrap;
      max-height: 220px;
    }
    .scenes-strip {
      display: grid;
      grid-template-columns: repeat(6, 1fr);
      gap: 6px;
      margin-top: 10px;
    }
    .scenes-strip img {
      width: 100%;
      aspect-ratio: 9 / 16;
      object-fit: cover;
      border-radius: 6px;
      border: 1px solid var(--border);
    }
    #toast {
      position: fixed;
      bottom: 18px;
      right: 18px;
      background: #172030;
      border: 1px solid var(--gold);
      padding: 11px 16px;
      border-radius: 10px;
      display: none;
      max-width: 420px;
      z-index: 50;
    }
  </style>
</head>
<body>
  <header>
    <div>
      <h1>US History &amp; Mysteries — Shorts Automation Dashboard</h1>
      <div class="sub">Review rendered 9:16 Shorts, verify SEO, approve first test video, and monitor YouTube scheduling.</div>
    </div>
    <div class="row">
      <button class="primary" onclick="triggerGenerate()">+ Generate New Short</button>
      <button onclick="refreshState()">Refresh</button>
    </div>
  </header>

  <main>
    <div class="grid-3">
      <div class="card">
        <h2>1. Safety Gate (First Test Video)</h2>
        <div id="gateBadge"></div>
        <p class="sub" id="gateReason"></p>
        <div class="row">
          <button onclick="setAutoPublish('on')" id="btnEnableAuto">Enable Auto-Publish</button>
          <button onclick="setAutoPublish('off')" id="btnDisableAuto">Pause Auto-Publish</button>
        </div>
      </div>

      <div class="card">
        <h2>2. Daily 9:00 PM America/New_York Slot</h2>
        <div id="slotLocal" style="font-weight:700;font-size:1.05rem;">Loading...</div>
        <div class="sub" id="slotDetails"></div>
      </div>

      <div class="card">
        <h2>3. YouTube Data API v3 OAuth</h2>
        <div id="oauthStatus"></div>
        <p class="sub">Client secrets &amp; refresh tokens remain strictly outside Git in <code>secrets/</code> or env secrets.</p>
      </div>
    </div>

    <div class="workspace">
      <div class="card">
        <h2>Rendered &amp; Scheduled Shorts</h2>
        <table>
          <thead>
            <tr>
              <th>Topic / Title</th>
              <th>Duration</th>
              <th>Status</th>
              <th>Schedule (ET)</th>
            </tr>
          </thead>
          <tbody id="videosBody"></tbody>
        </table>
      </div>

      <div class="card" id="detailCard">
        <h2>Video Review &amp; Actions</h2>
        <div id="detailEmpty" class="sub">Select a video on the left (or generate your first Short) to review it here.</div>
        <div id="detailContent" style="display:none;">
          <div class="player-wrap">
            <video id="videoPlayer" controls playsinline></video>
            <div class="meta-col">
              <div style="font-weight:700;font-size:1.02rem;" id="dTitle"></div>
              <div class="sub" id="dTopic" style="margin:4px 0 8px;"></div>
              <div id="dBadges" class="row" style="margin-bottom:10px;"></div>
              <div class="row" style="margin-bottom:12px;">
                <button class="good" onclick="approveSelected()">Approve Video</button>
                <button class="danger" onclick="rejectSelected()">Reject</button>
              </div>
              <div class="row">
                <button onclick="uploadSelected('private_test', false)">Upload Private Test</button>
                <button onclick="uploadSelected('scheduled', true)">Dry-Run Schedule</button>
                <button class="primary" onclick="uploadSelected('scheduled', false)">Schedule Public (9 PM ET)</button>
              </div>
            </div>
          </div>
          <div class="scenes-strip" id="scenesStrip"></div>
          <h3 style="font-size:0.9rem;margin:14px 0 6px;color:var(--muted);">SEO Description &amp; Hashtags</h3>
          <pre id="dDescription"></pre>
          <h3 style="font-size:0.9rem;margin:12px 0 6px;color:var(--muted);">Narration Script (6 Beats)</h3>
          <pre id="dScript"></pre>
        </div>
      </div>
    </div>

    <div class="card">
      <h2>Audit &amp; Upload Logs</h2>
      <table>
        <thead>
          <tr><th>Time (UTC)</th><th>Video ID</th><th>Action</th><th>Status</th><th>Details</th></tr>
        </thead>
        <tbody id="logsBody"></tbody>
      </table>
    </div>
  </main>

  <div id="toast"></div>

  <script>
    let appState = null;
    let selectedId = null;

    function toast(msg) {
      const el = document.getElementById("toast");
      el.textContent = msg;
      el.style.display = "block";
      setTimeout(() => { el.style.display = "none"; }, 4500);
    }

    async function api(path, method = "GET", body = null) {
      const opts = { method, headers: {} };
      if (body !== null) {
        opts.headers["Content-Type"] = "application/json";
        opts.body = JSON.stringify(body);
      }
      const res = await fetch(path, opts);
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || "Request failed");
      return data;
    }

    function statusBadge(v) {
      if (v.status === "uploaded" || v.status === "scheduled") return `<span class="badge b-ok">${v.status}</span>`;
      if (v.status === "approved") return `<span class="badge b-info">approved</span>`;
      if (v.status === "failed" || v.status === "rejected") return `<span class="badge b-bad">${v.status}</span>`;
      return `<span class="badge b-warn">pending review</span>`;
    }

    async function refreshState() {
      appState = await api("/api/state");
      const g = appState.gate;
      document.getElementById("gateBadge").innerHTML = g.auto_publish_allowed
        ? `<span class="badge b-ok">Auto-Publish Enabled</span>`
        : `<span class="badge b-warn">Auto-Publish Disabled</span>`;
      document.getElementById("gateReason").textContent =
        `First test video approved: ${g.first_video_approved ? "YES" : "NO"} — ${g.gate_reason}`;
      document.getElementById("btnEnableAuto").disabled = !g.first_video_approved;

      const s = appState.next_slot;
      document.getElementById("slotLocal").textContent = `${s.local} (${s.tz_abbr})`;
      document.getElementById("slotDetails").textContent =
        `UTC publishAt: ${s.utc} • Daylight Saving Active: ${s.is_dst ? "Yes (EDT)" : "No (EST)"}`;

      const o = appState.oauth;
      document.getElementById("oauthStatus").innerHTML =
        `Client Config: <span class="badge ${o.client_configured ? "b-ok" : "b-warn"}">${o.client_configured ? "Ready" : "Missing"}</span> ` +
        `Token: <span class="badge ${o.token_ready ? "b-ok" : "b-warn"}">${o.token_ready ? "Ready" : "Not Authorized"}</span>`;

      const vb = document.getElementById("videosBody");
      vb.innerHTML = appState.videos.map(v => `
        <tr class="clickable ${v.id === selectedId ? "selected" : ""}" onclick="selectVideo('${v.id}')">
          <td><strong>${escapeHtml(v.seo_title)}</strong><div class="sub">${escapeHtml(v.topic_slug)}</div></td>
          <td>${Number(v.duration_seconds || 0).toFixed(1)}s</td>
          <td>${statusBadge(v)}</td>
          <td>${escapeHtml(v.scheduled_for_ny || "-")}</td>
        </tr>
      `).join("") || `<tr><td colspan="4" class="sub">No rendered Shorts yet.</td></tr>`;

      if (!selectedId && appState.videos.length > 0) {
        selectVideo(appState.videos[0].id);
      } else if (selectedId) {
        renderDetail();
      }

      const lb = document.getElementById("logsBody");
      lb.innerHTML = appState.logs.map(l => `
        <tr>
          <td>${escapeHtml(l.created_at)}</td>
          <td>${escapeHtml(l.video_id || "-")}</td>
          <td>${escapeHtml(l.action)}</td>
          <td><span class="badge ${l.status === "ok" ? "b-ok" : "b-bad"}">${escapeHtml(l.status)}</span></td>
          <td>${escapeHtml(l.details)}</td>
        </tr>
      `).join("");
    }

    function selectVideo(id) {
      selectedId = id;
      renderDetail();
      if (appState) {
        document.querySelectorAll("#videosBody tr").forEach((tr, idx) => {
          const v = appState.videos[idx];
          if (v) tr.classList.toggle("selected", v.id === selectedId);
        });
      }
    }

    function renderDetail() {
      const v = (appState?.videos || []).find(x => x.id === selectedId);
      if (!v) {
        document.getElementById("detailEmpty").style.display = "block";
        document.getElementById("detailContent").style.display = "none";
        return;
      }
      document.getElementById("detailEmpty").style.display = "none";
      document.getElementById("detailContent").style.display = "block";

      const player = document.getElementById("videoPlayer");
      const targetSrc = `/media/${encodeURIComponent(v.id)}/video.mp4`;
      if (!player.src.endsWith(targetSrc)) {
        player.src = targetSrc;
      }
      document.getElementById("dTitle").textContent = v.seo_title;
      document.getElementById("dTopic").textContent = `${v.topic_title} • ${Number(v.duration_seconds || 0).toFixed(2)}s`;
      document.getElementById("dBadges").innerHTML = `
        ${statusBadge(v)}
        ${v.approved ? '<span class="badge b-ok">Approved</span>' : '<span class="badge b-warn">Unapproved</span>'}
        ${v.youtube_url ? `<a href="${escapeHtml(v.youtube_url)}" target="_blank" style="color:var(--gold)">Watch on YouTube</a>` : ""}
      `;
      document.getElementById("dDescription").textContent = v.seo_description;

      const scenes = v.script_payload?.scenes || [];
      document.getElementById("dScript").textContent = scenes.map(
        s => `[Scene ${s.scene_number} · ${s.era_tag}]\n${s.narration}`
      ).join("\n\n");

      document.getElementById("scenesStrip").innerHTML = [1,2,3,4,5,6].map(
        n => `<img src="/media/${encodeURIComponent(v.id)}/scene_${String(n).padStart(2,"0")}.jpg" alt="Scene ${n}" />`
      ).join("");
    }

    async function approveSelected() {
      if (!selectedId) return;
      try {
        await api(`/api/videos/${encodeURIComponent(selectedId)}/approve`, "POST", {});
        toast("Video approved! First-video gate unlocked.");
        await refreshState();
      } catch (e) { toast(e.message); }
    }

    async function rejectSelected() {
      if (!selectedId) return;
      try {
        await api(`/api/videos/${encodeURIComponent(selectedId)}/reject`, "POST", { reason: "Rejected in dashboard" });
        toast("Video marked rejected.");
        await refreshState();
      } catch (e) { toast(e.message); }
    }

    async function uploadSelected(mode, dryRun) {
      if (!selectedId) return;
      try {
        const res = await api(`/api/videos/${encodeURIComponent(selectedId)}/upload`, "POST", { mode, dry_run: dryRun });
        toast(dryRun ? `Dry-run OK (${res.metadata?.status?.publishAt || res.metadata?.status?.privacyStatus})` : `Uploaded: ${res.youtube_url}`);
        await refreshState();
      } catch (e) { toast("Blocked / Error: " + e.message); }
    }

    async function setAutoPublish(state) {
      try {
        const res = await api("/api/autopublish", "POST", { state });
        toast(res.reason);
        await refreshState();
      } catch (e) { toast(e.message); }
    }

    async function triggerGenerate() {
      try {
        await api("/api/generate", "POST", {});
        toast("Started pipeline generation in background; click Refresh in ~30s.");
      } catch (e) { toast(e.message); }
    }

    function escapeHtml(str) {
      return String(str).replace(/[&<>"']/g, c => ({
        "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
      }[c]));
    }

    refreshState();
  </script>
</body>
</html>
"""


class DashboardService:
    """Backend service backing the Review Dashboard."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.db = AutomationDB(settings.database_path)
        self.uploader = YouTubeUploader(settings, self.db)
        self._gen_lock = threading.Lock()
        self._generating = False

    def get_state_payload(self) -> dict[str, Any]:
        slot = next_publish_slot(
            hour=self.settings.schedule_hour,
            minute=self.settings.schedule_minute,
            tz_name=self.settings.schedule_timezone,
            taken_local_dates=self.db.get_taken_schedule_dates(),
        )
        auto_ok, gate_reason = self.db.can_auto_publish(self.settings)
        return {
            "gate": {
                "first_video_approved": self.db.is_first_video_approved(),
                "auto_publish_allowed": auto_ok,
                "gate_reason": gate_reason,
            },
            "next_slot": {
                "local": slot.local_dt.isoformat(),
                "utc": slot.publish_at_iso,
                "tz_abbr": slot.tz_abbr,
                "is_dst": slot.is_dst,
            },
            "oauth": {
                "client_configured": self.uploader.has_oauth_client_config(),
                "token_ready": self.uploader.has_refresh_token(),
            },
            "generating": self._generating,
            "videos": self.db.list_videos(limit=50),
            "logs": self.db.list_logs(limit=60),
        }

    def start_background_generation(self, topic_query: str | None = None) -> bool:
        if not self._gen_lock.acquire(blocking=False):
            return False
        if self._generating:
            self._gen_lock.release()
            return False
        self._generating = True

        def _worker() -> None:
            try:
                from shorts_automation.pipeline import ShortsPipeline

                ShortsPipeline(self.settings).produce_short(topic_query=topic_query)
            except Exception as exc:
                logger.exception("Dashboard background generation failed: %s", exc)
                self.db.log_event(None, "dashboard_generate", "error", str(exc))
            finally:
                self._generating = False
                self._gen_lock.release()

        threading.Thread(target=_worker, daemon=True).start()
        return True


def make_handler(service: DashboardService) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path

            if path == "/":
                self._send_html(DASHBOARD_HTML)
                return

            if path == "/api/state":
                self._send_json(HTTPStatus.OK, service.get_state_payload())
                return

            if path.startswith("/media/"):
                self._handle_media(path)
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})

        def do_POST(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            body = self._read_json_body()

            if path == "/api/autopublish":
                state = str(body.get("state", "off")).lower()
                if state == "on" and service.settings.require_first_video_approval and not service.db.is_first_video_approved():
                    self._send_json(
                        HTTPStatus.FORBIDDEN,
                        {"error": "Cannot enable auto-publish before approving your first test video."},
                    )
                    return
                override = None if state == "inherit" else (state == "on")
                service.db.set_auto_publish_override(override)
                ok, reason = service.db.can_auto_publish(service.settings)
                self._send_json(HTTPStatus.OK, {"auto_publish_allowed": ok, "reason": reason})
                return

            if path == "/api/generate":
                started = service.start_background_generation(body.get("topic"))
                if not started:
                    self._send_json(HTTPStatus.CONFLICT, {"error": "A generation job is already running."})
                    return
                self._send_json(HTTPStatus.ACCEPTED, {"started": True})
                return

            parts = [p for p in path.split("/") if p]
            if len(parts) == 4 and parts[0] == "api" and parts[1] == "videos":
                video_id = urllib.parse.unquote(parts[2])
                action = parts[3]
                if not SAFE_ID_RE.match(video_id):
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid video ID"})
                    return

                if action == "approve":
                    try:
                        updated = service.db.approve_video(video_id, unlock_first_video=True)
                        self._send_json(HTTPStatus.OK, {"video": updated})
                    except KeyError as exc:
                        self._send_json(HTTPStatus.NOT_FOUND, {"error": str(exc)})
                    return

                if action == "reject":
                    try:
                        updated = service.db.reject_video(video_id, reason=str(body.get("reason", "")))
                        self._send_json(HTTPStatus.OK, {"video": updated})
                    except KeyError as exc:
                        self._send_json(HTTPStatus.NOT_FOUND, {"error": str(exc)})
                    return

                if action == "upload":
                    mode = str(body.get("mode", "private_test"))
                    dry_run = bool(body.get("dry_run", False))
                    try:
                        res = service.uploader.upload_video(video_id, mode=mode, dry_run=dry_run)
                        self._send_json(HTTPStatus.OK, res)
                    except (SafetyGateError, DuplicateUploadError) as exc:
                        self._send_json(HTTPStatus.FORBIDDEN, {"error": str(exc)})
                    except KeyError as exc:
                        self._send_json(HTTPStatus.NOT_FOUND, {"error": str(exc)})
                    except Exception as exc:
                        self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                    return

            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})

        def _handle_media(self, path: str) -> None:
            parts = [p for p in path.split("/") if p]
            if len(parts) != 3:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Invalid media path"})
                return
            video_id = urllib.parse.unquote(parts[1])
            asset = parts[2]
            if not SAFE_ID_RE.match(video_id):
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid video ID"})
                return
            video = service.db.get_video(video_id)
            if not video:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Video not found"})
                return

            if asset == "video.mp4":
                target = Path(video["video_path"])
                ctype = "video/mp4"
            elif asset == "thumbnail.jpg" and video.get("thumbnail_path"):
                target = Path(video["thumbnail_path"])
                ctype = "image/jpeg"
            elif re.match(r"^scene_0[1-6]\.jpg$", asset):
                target = Path(video["output_dir"]) / "images" / asset
                ctype = "image/jpeg"
            else:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Asset not found"})
                return

            if not target.exists():
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "File missing on disk"})
                return

            self._serve_file_with_range(target, ctype)

        def _serve_file_with_range(self, file_path: Path, content_type: str) -> None:
            size = file_path.stat().st_size
            range_hdr = self.headers.get("Range")
            start = 0
            end = size - 1
            status = HTTPStatus.OK

            if range_hdr and range_hdr.startswith("bytes="):
                spec = range_hdr.replace("bytes=", "", 1).split(",")[0].strip()
                s_str, _, e_str = spec.partition("-")
                if s_str:
                    start = int(s_str)
                if e_str:
                    end = min(size - 1, int(e_str))
                if start >= size or start > end:
                    self.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                    self.send_header("Content-Range", f"bytes */{size}")
                    self.end_headers()
                    return
                status = HTTPStatus.PARTIAL_CONTENT

            length = end - start + 1
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(length))
            if status == HTTPStatus.PARTIAL_CONTENT:
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            self.end_headers()

            with open(file_path, "rb") as f:
                f.seek(start)
                remaining = length
                while remaining > 0:
                    chunk = f.read(min(65536, remaining))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)

        def _read_json_body(self) -> dict[str, Any]:
            raw_len = self.headers.get("Content-Length")
            if not raw_len:
                return {}
            try:
                data = self.rfile.read(int(raw_len))
                return json.loads(data.decode("utf-8")) if data else {}
            except Exception:
                return {}

        def _send_html(self, html: str) -> None:
            encoded = html.encode("utf-8")
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)

        def _send_json(self, status: HTTPStatus, payload: dict[str, Any]) -> None:
            encoded = json.dumps(payload, default=str).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)

        def log_message(self, format: str, *args: Any) -> None:
            return

    return Handler


def create_server(
    settings: Settings | None = None,
    host: str | None = None,
    port: int | None = None,
) -> tuple[ThreadingHTTPServer, DashboardService]:
    cfg = settings or load_settings()
    service = DashboardService(cfg)
    server = ThreadingHTTPServer(
        (host or cfg.dashboard_host, port if port is not None else cfg.dashboard_port),
        make_handler(service),
    )
    return server, service


def run_dashboard(
    settings: Settings | None = None,
    host: str = "127.0.0.1",
    port: int = 8787,
) -> None:
    server, _ = create_server(settings=settings, host=host, port=port)
    print(f"US History & Mysteries Review Dashboard running at http://{host}:{port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()

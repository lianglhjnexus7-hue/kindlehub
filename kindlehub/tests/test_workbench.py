"""工作台摘要数据源（workbench）的回归测试。"""
from __future__ import annotations

import io
import json
from copy import deepcopy

import pytest
from PIL import Image

from kindle_mcp_dashboard import sources, workbench
from kindle_mcp_dashboard.defaults import DEFAULT_DASHBOARD
from kindle_mcp_dashboard.renderer import render_png
from kindle_mcp_dashboard.schema import validate_dashboard


def _reset():
    workbench._cache.update({"data": None, "at": -1e9, "error": ""})


def _stub(monkeypatch, payload, seen=None):
    class Resp(io.BytesIO):
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    body = json.dumps(payload).encode("utf-8")

    def open_url(req, timeout=None):
        if seen is not None:
            seen.append((req.full_url, timeout))
        return Resp(body)

    monkeypatch.setattr(workbench.urllib.request, "urlopen", open_url)


SAMPLE = {
    "schema_version": 1,
    "state": "partial",
    "updated_at": "2026-11-22 18:42:17",
    "pending_decisions": 3,
    "job_alerts": 2,
    "next_slot": "19:30",
    # 即使上游意外返回额外字段，也不得把任意内容带到设备画面。
    "errors": ["do not display"],
    "name": "do not display",
}


def test_cache_empty_says_not_collected():
    _reset()
    assert workbench.summary(fetch=False) == (
        "尚未采集\n待确认：未知 · 异常任务：未知\n更新时间：未知"
    )
    assert workbench.status()["has"] is False
    assert workbench._cache["at"] == -1e9


def test_render_path_never_goes_online(monkeypatch):
    _reset()

    def boom(*a, **k):
        raise AssertionError("fetch=False 时不该联网")

    monkeypatch.setattr(workbench.urllib.request, "urlopen", boom)
    assert workbench.summary(fetch=False).startswith("尚未采集")


def test_uses_kindle_summary_and_displays_only_approved_fields(monkeypatch):
    _reset()
    seen = []
    _stub(monkeypatch, SAMPLE, seen)
    text = workbench.summary(fetch=True, force=True)

    assert seen == [("http://127.0.0.1:8799/api/kindle-summary?v=2", workbench.TIMEOUT)]
    assert text.splitlines() == [
        "数据不完整",
        "待确认：3 · 异常任务：2",
        "下次排程：19:30",
        "更新时间：2026-11-22 18:42:17",
    ]
    assert "do not display" not in text


def test_ok_state_does_not_repeat_widget_heading(monkeypatch):
    _reset()
    _stub(monkeypatch, dict(SAMPLE, state="ok"))

    assert workbench.summary(fetch=True, force=True).splitlines() == [
        "待确认：3 · 异常任务：2",
        "下次排程：19:30",
        "更新时间：2026-11-22 18:42:17",
    ]


def test_unknown_counts_and_slot_are_not_reported_as_zero_or_none(monkeypatch):
    _reset()
    _stub(monkeypatch, {
        "schema_version": 1,
        "state": "stale",
        "updated_at": None,
        "pending_decisions": None,
        "job_alerts": None,
        "next_slot": None,
    })
    text = workbench.summary(fetch=True, force=True)

    assert text.splitlines() == [
        "数据已过期",
        "更新时间：未知",
    ]
    assert "下次排程" not in text


@pytest.mark.parametrize("state", ["stale", "unavailable"])
def test_stale_or_unavailable_source_suppresses_counts_and_slot(monkeypatch, state):
    _reset()
    payload = dict(SAMPLE, state=state)
    _stub(monkeypatch, payload)

    text = workbench.summary(fetch=True, force=True)
    assert text.splitlines() == [
        workbench._STATE_WARNINGS[state],
        "更新时间：2026-11-22 18:42:17",
    ]
    assert "待确认" not in text
    assert "异常任务" not in text
    assert "下次排程" not in text


def test_invalid_contract_is_unavailable_without_echoing_response(monkeypatch):
    _reset()
    _stub(monkeypatch, {"state": "ok\nprivate", "error": "private message"})
    text = workbench.summary(fetch=True, force=True)

    assert text.startswith("暂不可用")
    assert "private" not in text
    assert "错误" not in text
    assert workbench.status()["error"] == "ValueError"


@pytest.mark.parametrize("field,value", [
    ("pending_decisions", True),
    ("job_alerts", -1),
    ("updated_at", "2026-02-30 12:00:00"),
    ("next_slot", "99:99"),
])
def test_invalid_values_make_summary_unavailable(monkeypatch, field, value):
    _reset()
    payload = {
        "schema_version": 1,
        "state": "ok",
        "updated_at": "2026-11-22 18:42:17",
        "pending_decisions": 0,
        "job_alerts": 0,
        "next_slot": "19:30",
    }
    payload[field] = value
    _stub(monkeypatch, payload)

    assert workbench.summary(fetch=True, force=True).startswith("暂不可用")


def test_request_failure_says_unavailable(monkeypatch):
    _reset()

    def fail(*a, **k):
        raise OSError("private network detail")

    monkeypatch.setattr(workbench.urllib.request, "urlopen", fail)
    text = workbench.summary(fetch=True, force=True)
    assert text.startswith("暂不可用")
    assert "private network detail" not in text
    assert workbench.status()["error"] == "OSError"


def test_cached_value_survives_within_ttl(monkeypatch):
    _reset()
    _stub(monkeypatch, SAMPLE)
    workbench.summary(fetch=True, force=True)
    calls = {"n": 0}

    def counting(*a, **k):
        calls["n"] += 1
        raise OSError("should not be called")

    monkeypatch.setattr(workbench.urllib.request, "urlopen", counting)
    text = workbench.summary(fetch=True)
    assert "待确认：3 · 异常任务：2" in text
    assert calls["n"] == 0


def test_stale_in_memory_cache_is_marked_without_fetching(monkeypatch):
    _reset()
    workbench._cache.update({
        "data": workbench._decode(SAMPLE),
        "at": 100.0,
        "error": "",
    })
    monkeypatch.setattr(workbench.time, "monotonic",
                        lambda: 100.0 + workbench.CACHE_STALE_AFTER + 1)

    def boom(*a, **k):
        raise AssertionError("fetch=False 时不该联网")

    monkeypatch.setattr(workbench.urllib.request, "urlopen", boom)
    text = workbench.summary(fetch=False)
    assert text.splitlines() == [
        "本机缓存已过期",
        "更新时间：2026-11-22 18:42:17",
    ]
    assert "待确认" not in text
    assert "异常任务" not in text
    assert "下次排程" not in text


def test_compact_summary_fits_kt2_canvas_without_network():
    dashboard = deepcopy(DEFAULT_DASHBOARD)
    dashboard["screens"][0]["regions"].append({
        "id": "workbench",
        "kind": "text",
        "x": 20,
        "y": 1040,
        "w": 960,
        "h": 210,
        "label": "WORKBENCH",
        "source": "workbench.status",
        "size": 17,
    })
    checked = validate_dashboard(dashboard)
    values = {"workbench.status": "\n".join([
        "数据不完整",
        "待确认：3 · 异常任务：2",
        "下次排程：19:30",
        "更新时间：2026-11-22 18:42:17",
    ])}

    png = render_png(checked, values=values, fetch=False)
    with Image.open(io.BytesIO(png)) as image:
        assert image.size == (600, 800)


def test_snapshot_exposes_workbench_status_without_fetching(monkeypatch):
    _reset()
    monkeypatch.setattr(sources.agents, "collect", lambda *a, **k: [])
    values = sources.snapshot(fetch=False)
    assert "workbench.status" in values
    assert "workbench.k3b" in values
    assert isinstance(values["workbench.status"], str)


SAMPLE_V2 = {
    "schema_version": 2,
    "state": "ok",
    "updated_at": "2026-11-26 14:45:00",
    "pending_decisions": 2,
    "job_alerts": 2,
    "next_slot": "14:55",
    "attention": {
        "pending_decisions": 2,
        "pending_handoffs": 5,
        "services_ok": 7,
        "services_total": 7,
        "services_down": [],
        "job_alerts": 2,
        "alerts": [],
    },
    "agents": [
        {"agent": "Antigravity", "status": "running", "confidence": "low", "project": "本机工作台", "ago_seconds": 8},
        {"agent": "Codex", "status": "waiting", "confidence": "high", "project": "墨水屏看板", "ago_seconds": 180},
        {"agent": "OpenCode", "status": "idle", "confidence": "low", "project": "知识库", "ago_seconds": 840},
        {"agent": "ZCode", "status": "idle", "confidence": "medium", "project": "量化交易系统", "ago_seconds": 2520},
    ],
    "projects": {"total": 14, "active": 6, "verify": 5, "done": 3},
    "channels": [
        {"name": "小浣熊", "online": True, "status_text": "2 账号在线"},
        {"name": "Loomy", "online": True, "status_text": "在线正常"},
        {"name": "Trae", "online": True, "status_text": "令牌剩 9.4 天"},
    ],
    "quota": {
        "available": True,
        "calls": 540,
        "total_tokens_human": "5934.4万",
        "top_models": [
            {"model": "kimi-k3.1-pro", "calls": 57, "tokens_human": "2195.5万", "share_pct": 37},
            {"model": "deepseek-v4.1-flash", "calls": 117, "tokens_human": "1450.6万", "share_pct": 24},
            {"model": "glm-5.3-flash", "calls": 123, "tokens_human": "1238.3万", "share_pct": 21},
        ],
        "accounts_ready": 7,
        "accounts_total": 9,
        "remote_usage": {
            "available": True,
            "stale": False,
            "date": "2026-12-18",
            "calls": 3669,
            "total_tokens_human": "6.88 亿",
            "cache_pct": 94,
            "updated_hhmm": "22:51",
            "top_models": [
                {"model": "deepseek-v4.1-flash", "calls": 1877, "tokens_human": "2.86 亿", "share_pct": 42},
                {"model": "raccoon/sn-deepseek-v4-1-flash-1214", "calls": 822, "tokens_human": "2.56 亿", "share_pct": 37},
            ],
        },
        "combined_usage": {
            "available": True,
            "calls": 3894,
            "total_tokens_human": "7.53 亿",
            "cache_pct": 94,
            "local_tokens_human": "6494.4 万",
            "wb_tokens_human": "6.88 亿",
            "wb_stale": False,
            "top_models": [
                {"model": "deepseek-v4.1-flash", "calls": 1877, "tokens_human": "2.86 亿", "share_pct": 38},
                {"model": "raccoon/sn-deepseek-v4-1-flash-1214", "calls": 822, "tokens_human": "2.56 亿", "share_pct": 34},
            ],
        },
        "checkin_done": 12,
        "checkin_total": 12,
        "free_tokens_unclaimed_count": 15,
        "free_tokens_unclaimed_rmb": 1130,
    },
}


def test_v2_decode_and_path_rejection(monkeypatch):
    _reset()
    _stub(monkeypatch, SAMPLE_V2)
    snap = workbench.snapshot_data(fetch=True, force=True)
    assert snap["collected"] is True
    assert snap["cache_stale"] is False
    assert snap["data"]["projects"] == {"total": 14, "active": 6, "verify": 5, "done": 3}
    assert snap["data"]["quota"]["free_tokens_unclaimed_rmb"] == 1130
    assert snap["data"]["quota"]["remote_usage"]["calls"] == 3669
    assert snap["data"]["quota"]["remote_usage"]["top_models"][0]["share_pct"] == 42
    assert snap["data"]["quota"]["combined_usage"]["calls"] == 3894
    assert snap["data"]["quota"]["combined_usage"]["local_tokens_human"] == "6494.4 万"

    bad = deepcopy(SAMPLE_V2)
    bad["agents"][0]["project"] = "/" + "Users/alice/secret"
    _stub(monkeypatch, bad)
    snap_bad = workbench.snapshot_data(fetch=True, force=True)
    assert snap_bad["data"]["state"] == "unavailable"
    assert snap_bad["data"]["agents"] is None


def test_k3b_render_eink_constraints_and_credits_branches():
    from kindle_mcp_dashboard.defaults import build_k3b_dashboard
    from kindle_mcp_dashboard.renderer import render_dashboard

    cfg = validate_dashboard(build_k3b_dashboard(DEFAULT_DASHBOARD))
    base_values = {
        "system.time": "14:08",
        "weather.current": "27℃ 多云",
        "system.battery": 88,
        "system.charging": True,
        "system.client_version": "1.13.1",
    }

    # 1) 带国内积分池分支
    values_with_credits = dict(base_values)
    values_with_credits["workbench.k3b"] = {
        "summary": {"collected": True, "cache_stale": False, "data": workbench._decode(SAMPLE_V2)},
        "credits": {"realms": {"cn": {"remain": 16890.0, "size": 22637.0, "accounts": 9}}},
        "weather_city": "湛江",
        "relay_status": "中继正常",
    }
    im = render_dashboard(cfg, values=values_with_credits, fetch=False)
    assert im.size == (600, 800)
    assert im.mode == "L"
    assert len(set(im.get_flattened_data())) <= 16

    # 右上角 210px 系统栏避让区（y < 38）必须 100% 纯白 255；同时验证顶部电量图保留绘制
    reserved = im.crop((390, 0, 600, 38))
    assert set(reserved.get_flattened_data()) == {255}
    assert 0 in set(im.crop((14, 6, 385, 34)).get_flattened_data())

    # 抗吞色核验：方案 C 首张待办待验反白卡为纯黑 0；AI running 焦点卡为纯黑 0；
    # 次卡与常驻服务内部留白为纯白 255；待领福利与页脚黑条为纯黑 0
    assert im.getpixel((24, 180)) == 0
    assert im.getpixel((30, 286)) == 0
    assert im.getpixel((300, 778)) == 0
    assert im.getpixel((570, 752)) == 0
    assert im.getpixel((380, 180)) == 255
    assert im.getpixel((100, 392)) == 255
    assert im.getpixel((565, 510)) == 255

    # 验证 EY21 (758x1024) 默认配置与自适应大字等比缩放及灰度约束
    ey21_cfg = validate_dashboard(build_k3b_dashboard({
        "device": dict(
            __import__("kindle_mcp_dashboard.defaults", fromlist=["DEVICE_PROFILES"]).DEVICE_PROFILES["ey21"]
        ),
        "settings": DEFAULT_DASHBOARD["settings"],
    }))
    assert ey21_cfg["device"]["top_inset"] == 40
    im_ey = render_dashboard(ey21_cfg, values=values_with_credits, fetch=False)
    assert im_ey.size == (758, 1024)
    assert len(set(im_ey.get_flattened_data())) <= 16
    ey_reserved_x0 = 758 - round(758 * 210 / 600)
    assert set(im_ey.crop((ey_reserved_x0, 0, 758, 38)).get_flattened_data()) == {255}

    # 2) 无积分池密码时优雅回退 WB 账号池（7/9 就绪）
    values_fallback = dict(base_values)
    values_fallback["workbench.k3b"] = {
        "summary": {"collected": True, "cache_stale": False, "data": workbench._decode(SAMPLE_V2)},
        "credits": None,
        "weather_city": "湛江",
        "relay_status": "本机直连",
    }
    im2 = render_dashboard(cfg, values=values_fallback, fetch=False)
    assert im2.size == (600, 800)

    # 3) stale / unavailable 状态压制明细且不崩溃
    for bad_state in ("stale", "unavailable"):
        bad_payload = dict(SAMPLE_V2, state=bad_state, attention=None, agents=None,
                           projects=None, channels=None, quota=None)
        values_bad = dict(base_values)
        values_bad["workbench.k3b"] = {
            "summary": {"collected": True, "cache_stale": False, "data": workbench._decode(bad_payload)},
            "credits": None,
            "weather_city": "湛江",
            "relay_status": "本机直连",
        }
        im_bad = render_dashboard(cfg, values=values_bad, fetch=False)
        assert im_bad.size == (600, 800)


def test_k3b_preset_skips_duplicate_agents_and_analytics_collection(tmp_path, monkeypatch):
    """启用 K3-B 副屏预设时，预热与渲染链路不得再重复触发 agents.collect 与 140KB analytics。"""
    from kindle_mcp_dashboard import web, workbuddy
    from kindle_mcp_dashboard.defaults import build_k3b_dashboard
    from kindle_mcp_dashboard.store import DashboardStore

    _reset()
    cfg = build_k3b_dashboard(DEFAULT_DASHBOARD)
    cfg["settings"]["workbuddy"] = {"url": "http://127.0.0.1:8788", "enabled": True}
    store = DashboardStore(tmp_path / "kt2.json")
    store.write(cfg)

    def boom_agents(*a, **k):
        raise AssertionError("K3-B 预设下不应调用本地 agents.collect")

    def boom_analytics(*a, **k):
        raise AssertionError("K3-B 预设下不应拉取 140KB workbuddy._load")

    monkeypatch.setattr(sources.agents, "collect", boom_agents)
    monkeypatch.setattr(web.agents, "collect", boom_agents)
    monkeypatch.setattr(workbuddy, "_load", boom_analytics)
    monkeypatch.setattr(web.weather, "current", lambda *a, **k: "27℃ 晴")
    monkeypatch.setattr(workbuddy, "credits", lambda *a, **k: None)
    _stub(monkeypatch, SAMPLE_V2)

    web._warm_once(store)
    png = render_png(store.read(), fetch=False)
    assert png.startswith(b"\x89PNG")


def test_v2_decode_quota_remote_fields_and_render_fallback(monkeypatch):
    from kindle_mcp_dashboard.defaults import build_k3b_dashboard
    from kindle_mcp_dashboard.renderer import render_dashboard

    rich = deepcopy(SAMPLE_V2)
    rich["quota"].update({
        "cache_pct": 87,
        "engines_count": 4,
        "remote_balance": 11629.21,
        "remote_accounts": 9,
        "remote_updated_hhmm": "00:14",
        "remote_realm": "cn",
        "checkin_available": False,
    })
    decoded = workbench._decode(rich)
    assert decoded["quota"]["cache_pct"] == 87
    assert decoded["quota"]["engines_count"] == 4
    assert decoded["quota"]["remote_balance"] == 11629
    assert decoded["quota"]["remote_updated_hhmm"] == "00:14"
    assert decoded["quota"]["checkin_available"] is False

    for bad_key, bad_val in (
        ("cache_pct", 101),
        ("remote_updated_hhmm", "25:99"),
        ("checkin_available", "no"),
        ("remote_realm", "evil"),
        ("remote_realm", "/tmp/x"),
        ("remote_realm", r"C:\x"),
        ("remote_realm", r"=C:\x"),
        ("remote_realm", r'"D:\x"'),
        ("remote_usage", "bad"),
        ("remote_usage", {"available": "yes"}),
        ("remote_usage", {"stale": 1}),
        ("remote_usage", {"date": "2026/12/18"}),
        ("remote_usage", {"updated_hhmm": "25:99"}),
        ("remote_usage", {"cache_pct": 101}),
        ("remote_usage", {"top_models": [{"model": "/" + "Users/alice/secret", "calls": 1}]}),
        ("combined_usage", {"wb_stale": "no"}),
        ("combined_usage", {"top_models": [{"model": "m", "share_pct": -1}]}),
    ):
        bad_p = deepcopy(rich)
        bad_p["quota"][bad_key] = bad_val
        with pytest.raises(ValueError):
            workbench._decode(bad_p)

    assert workbench._text("https://example.test", 32) == "https://example.test"
    for bad_path in ("/tmp/secret", r"C:\Users\alice\secret", r"prefix=C:\Users\alice\secret", r'"D:\secret"', r"[E:/tmp]"):
        bad_agent = deepcopy(rich)
        bad_agent["agents"][0]["project"] = bad_path
        _reset()
        _stub(monkeypatch, bad_agent)
        assert workbench.snapshot_data(fetch=True, force=True)["data"]["state"] == "unavailable"

    partial = deepcopy(rich)
    partial["state"] = "partial"
    partial["job_alerts"] = None
    partial["attention"].update({
        "services_ok": None,
        "services_total": None,
        "services_down": [],
        "job_alerts": None,
    })
    partial["projects"] = None
    drawn_texts: list[str] = []
    from PIL import ImageDraw
    orig_draw_text = ImageDraw.ImageDraw.text
    def _spy_text(self, xy, text, *args, **kwargs):
        drawn_texts.append(str(text))
        return orig_draw_text(self, xy, text, *args, **kwargs)
    monkeypatch.setattr(ImageDraw.ImageDraw, "text", _spy_text)
    im_partial = render_dashboard(validate_dashboard(build_k3b_dashboard(DEFAULT_DASHBOARD)), values={
        "system.time": "01:00",
        "weather.current": "24℃ 晴",
        "system.battery": 88,
        "system.charging": False,
        "system.client_version": "1.13.1",
        "workbench.k3b": {"summary": {"collected": True, "cache_stale": False, "data": workbench._decode(partial)}, "credits": None, "weather_city": "湛江", "relay_status": "中继正常"},
    }, fetch=False)
    assert im_partial.size == (600, 800)
    assert "全部运行中" not in drawn_texts
    assert "14 项目" not in drawn_texts
    assert "状态未知" in drawn_texts
    assert "项目脉搏" in drawn_texts
    monkeypatch.undo()

    cfg = validate_dashboard(build_k3b_dashboard(DEFAULT_DASHBOARD))
    im = render_dashboard(cfg, values={
        "system.time": "00:45",
        "weather.current": "24℃ 晴",
        "system.battery": 90,
        "system.charging": False,
        "system.client_version": "1.13.1",
        "workbench.k3b": {
            "summary": {"collected": True, "cache_stale": False, "data": decoded},
            "credits": None,
            "weather_city": "湛江",
            "relay_status": "中继正常",
        },
    }, fetch=False)
    assert im.size == (600, 800)
    assert im.mode == "L"
    assert len(set(im.get_flattened_data())) <= 16
    assert set(im.crop((390, 0, 600, 38)).get_flattened_data()) == {255}


def test_transient_timeout_preserves_fresh_cache_until_expiry_while_contract_error_fails_closed(monkeypatch):
    assert workbench.TIMEOUT >= 4.0
    _reset()
    clock = [100.0]
    monkeypatch.setattr(workbench.time, "monotonic", lambda: clock[0])

    _stub(monkeypatch, SAMPLE_V2)
    snap1 = workbench.snapshot_data(fetch=True, force=True)
    assert snap1["data"]["state"] == "ok"

    def raise_timeout(*a, **k):
        raise TimeoutError("timed out")

    monkeypatch.setattr(workbench.urllib.request, "urlopen", raise_timeout)
    clock[0] = 160.0
    snap2 = workbench.snapshot_data(fetch=True, force=True)
    assert snap2["data"]["state"] == "ok"
    assert snap2["cache_stale"] is False
    assert snap2["data"]["projects"] == {"total": 14, "active": 6, "verify": 5, "done": 3}
    assert workbench.status()["error"] == "TimeoutError"
    assert workbench.status()["state"] == "stale"

    clock[0] = 100.0 + workbench.CACHE_STALE_AFTER + 1.0
    snap3 = workbench.snapshot_data(fetch=True, force=True)
    assert snap3["data"]["state"] == "unavailable"
    assert workbench.status()["error"] == "TimeoutError"

    clock[0] = 500.0
    _stub(monkeypatch, SAMPLE_V2)
    assert workbench.snapshot_data(fetch=True, force=True)["data"]["state"] == "ok"

    bad = deepcopy(SAMPLE_V2)
    bad["agents"][0]["project"] = "/" + "Users/alice/secret"
    clock[0] = 520.0
    _stub(monkeypatch, bad)
    snap_bad = workbench.snapshot_data(fetch=True, force=True)
    assert snap_bad["data"]["state"] == "unavailable"
    assert workbench.status()["error"] == "ValueError"

def test_k3b_renders_combined_total_with_breakdown_and_falls_back(monkeypatch):
    from PIL import ImageDraw
    from kindle_mcp_dashboard.defaults import build_k3b_dashboard
    from kindle_mcp_dashboard.renderer import render_dashboard

    cfg = validate_dashboard(build_k3b_dashboard(DEFAULT_DASHBOARD))
    values = {
        "system.time": "22:55",
        "weather.current": "24℃ 晴",
        "system.battery": 90,
        "system.charging": False,
        "system.client_version": "1.13.1",
        "workbench.k3b": {
            "summary": {"collected": True, "cache_stale": False, "data": workbench._decode(SAMPLE_V2)},
            "credits": None,
            "weather_city": "湛江",
            "relay_status": "中继正常",
        },
    }
    texts: list[str] = []
    orig = ImageDraw.ImageDraw.text
    def spy(self, xy, text, *args, **kwargs):
        texts.append(str(text))
        return orig(self, xy, text, *args, **kwargs)
    monkeypatch.setattr(ImageDraw.ImageDraw, "text", spy)
    im = render_dashboard(cfg, values=values, fetch=False)
    assert im.size == (600, 800) and im.mode == "L"
    assert len(set(im.get_flattened_data())) <= 16
    assert "7.53 亿" in texts
    assert any("本机 6494.4 万" in t and "WB 6.88 亿" in t for t in texts)
    assert any("3894" in t and "缓 94%" in t for t in texts)
    assert any("2.86 亿" in t for t in texts)

    legacy = deepcopy(SAMPLE_V2)
    legacy["quota"].pop("combined_usage")
    legacy["quota"].pop("remote_usage")
    texts.clear()
    values["workbench.k3b"]["summary"]["data"] = workbench._decode(legacy)
    im_legacy = render_dashboard(cfg, values=values, fetch=False)
    assert im_legacy.size == (600, 800)
    assert "5934.4万" in texts
    assert any("540" in t for t in texts)
    assert not any("本机" in t and "WB" in t for t in texts)

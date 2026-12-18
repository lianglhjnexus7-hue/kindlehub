"""默认仪表盘与设备配置。

派生自 codecube/kindle-mcp-dashboard（MIT，见 NOTICE）。
相对上游的改动：
- 抽出 DEVICE_PROFILES，新增 KT2（Kindle 第 7 代，600x800 / 16 级灰）为默认设备
- 默认布局按 KT2 的 1000x1333 归一化画布重排（上游为 EY21 758x1024 设计）
- 文案改为中文，Agent 状态默认显示"未连接"而非伪造运行状态

默认布局刻意只放"任何人都有"的模块：时间、Agent 监控、数据健康。
天气与模型用量需要外部依赖（Open-Meteo / 自建网关），
做成可选模块放在 OPTIONAL_REGIONS，用户在后台一键添加。
这样别人 clone 下来第一眼看到的是完整可用的画面，而不是半屏"未设置"。
"""
from __future__ import annotations

from copy import deepcopy
from typing import Any

CANVAS_WIDTH = 1000

DEVICE_PROFILES = {
    "kt2": {
        "model": "Amazon Kindle 7th Gen (KT2)",
        "width": 600,
        "height": 800,
        "grayscale": 16,
        # Kindle 系统状态栏会覆盖顶部约 40px 且无法用 lipc 关闭。
        # 服务端把状态栏画进图片（天气摘要 + 10 格电量）、eips 全屏接管，
        # 所以这里的 inset 是"自绘状态栏的高度"，不是让出去的区域。
        "top_inset": 40,
    },
    "ey21": {
        "model": "Amazon Kindle Paperwhite EY21",
        "width": 758,
        "height": 1024,
        "grayscale": 16,
        "top_inset": 40,
    },
}

DEFAULT_DEVICE = "kt2"

# 可选模块：依赖外部服务，按需在后台添加。
# key 是数据源 id，value 是可直接粘进布局的 region 定义。
OPTIONAL_REGIONS = {
    "weather.current": {
        "id": "weather", "kind": "metric", "x": 20, "y": 20, "w": 580, "h": 160,
        "label": "天气", "icon": "weather", "source": "weather.current",
        "head_size": 40, "size": 17,
    },
    "workbuddy.models": {
        "id": "wb-models", "kind": "text", "x": 20, "y": 840, "w": 960, "h": 390,
        "label": "模型消耗 · 按模型", "source": "workbuddy.models", "size": 18,
    },
    "workbuddy.usage": {
        "id": "wb-usage", "kind": "metric", "x": 20, "y": 840, "w": 960, "h": 300,
        "label": "用量总量", "source": "workbuddy.usage", "head_size": 34, "size": 20,
    },
    "projects.summary": {
        "id": "projects", "kind": "text", "x": 20, "y": 20, "w": 960, "h": 520,
        "label": "项目视图", "source": "projects.summary", "size": 19,
    },
    "workbuddy.models_detail": {
        "id": "wb-detail", "kind": "text", "x": 20, "y": 840, "w": 960, "h": 390,
        "label": "模型消耗 · 详细", "source": "workbuddy.models_detail", "size": 16,
    },
    "workbench.status": {
        "id": "workbench", "kind": "text", "x": 20, "y": 904, "w": 960, "h": 196,
        "label": "工作台", "source": "workbench.status", "size": 17,
    },
    "workbench.k3b": {
        "id": "workbench-k3b", "kind": "k3b", "x": 0, "y": 0, "w": 1000, "h": 1266,
        "label": "", "border": False, "source": "workbench.k3b",
    },
}

WORKBENCH_K3B_REGION = OPTIONAL_REGIONS["workbench.k3b"]


def build_k3b_dashboard(base: dict[str, Any] | None = None) -> dict[str, Any]:
    """构建 K3-B（黑条双层框重墨版）工作台副屏预设，保留现有 settings 与 device。"""
    data = deepcopy(base if base is not None else DEFAULT_DASHBOARD)
    device = data.setdefault("device", dict(DEVICE_PROFILES[DEFAULT_DEVICE]))
    width = int(device.get("width") or 600)
    height = int(device.get("height") or 800)
    inset = int(device.get("top_inset") or 0)
    region = deepcopy(WORKBENCH_K3B_REGION)
    region["h"] = max(100, int(CANVAS_WIDTH * max(1, height - inset) / max(1, width)))
    data["active_screen"] = "overview"
    data["screens"] = [{"id": "overview", "name": "工作台副屏", "regions": [region]}]
    return data

DEFAULT_DASHBOARD = {
    "version": 1,
    # Kindle 重载周期。锁屏期间刷新会暂停，唤醒后看到的画面最多旧这么久，
    # 所以不宜设长；但整页重绘有残影，也不宜短于 30 秒。
    "refresh_seconds": 60,
    "settings": {
        # 天气城市。留空则显示"未设置城市"，绝不猜测位置。
        # 在管理后台顶部填写，支持中文城市名。
        "weather": {"city": ""},
        # 模型用量看板。默认关闭：依赖自建网关和密码，
        # 相关模块也不进默认布局（在后台"可选模块"里一键添加）。
        # 密码不放这里，见 secrets.json。
        "workbuddy": {"url": "http://127.0.0.1:8788", "enabled": False},
    },
    "device": dict(DEVICE_PROFILES[DEFAULT_DEVICE]),
    "active_screen": "overview",
    "screens": [
        {
            "id": "overview",
            "name": "总览",
            "regions": [
                # 天气摘要放在状态栏里了（服务端自绘），这里不再重复。
                # 模型消耗依赖自建网关，不进默认布局——在后台"可选模块"里添加。
                {"id": "agents", "kind": "text", "x": 20, "y": 20, "w": 960, "h": 920,
                 "label": "AGENT 监控", "source": "agents.summary", "size": 19},
                # 数据新鲜度与采集异常自证
                {"id": "health", "kind": "text", "x": 20, "y": 960, "w": 960, "h": 70,
                 "label": "", "border": False, "source": "system.health", "size": 14,
                 "align": "center"},
            ],
        }
    ],
}
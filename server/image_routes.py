"""User-selected image generation routes, scoped to a model channel and call."""
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
import json


CHANNELS = ("codex", "openai_compatible", "anthropic_compatible", "claude_code_cli")
MODES = ("native", "external")
_KEY = "image_generation_routes"


def image_routes(storage):
    storage.initialize()
    with storage._database() as db:
        row = db.execute("SELECT value FROM app_preferences WHERE key=?", (_KEY,)).fetchone()
    return json.loads(row[0]) if row else {}


def save_image_route(storage, channel, mode):
    if channel not in CHANNELS or mode not in ("", *MODES):
        raise ValueError("生图渠道设置无效")
    storage.initialize()
    with storage._database() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT value FROM app_preferences WHERE key=?", (_KEY,)).fetchone()
        routes = json.loads(row[0]) if row else {}
        if mode:
            routes[channel] = mode
        else:
            routes.pop(channel, None)
        db.execute("INSERT INTO app_preferences(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                   (_KEY, json.dumps(routes)))
    return routes


@dataclass(frozen=True)
class ImageRoute:
    channel: str = ""
    mode: str = ""

    @property
    def native_enabled(self):
        # None deliberately retains the installed Codex default for legacy channels.
        return None if not self.mode else self.mode == "native"

    @property
    def description(self):
        if self.mode == "native":
            return ("使用当前模型渠道的原生生图；完成结果由小家保存并交付，可查询任务及收藏。"
                    if self.channel == "codex" else
                    "已选择渠道原生生图；当前渠道适配尚未接入原生生图，生成不可用。可查询已有图片任务。")
        return "使用用户配置的外接生图服务创作或修改图片。" if self.mode else ""

    @property
    def guide(self):
        return (self.description + " 生图方式由用户设置，不可自动切换。"
                "image.status 可查询已有本地任务；已交付图片可通过消息引用收藏。"
                if self.mode == "native" else "")


current_image_route = ContextVar("image_generation_route", default=ImageRoute())


def resolve_image_route(storage, channel):
    return ImageRoute(channel, image_routes(storage).get(channel, "") if storage is not None else "")


@contextmanager
def use_image_route(route):
    token = current_image_route.set(route)
    try:
        yield route
    finally:
        current_image_route.reset(token)

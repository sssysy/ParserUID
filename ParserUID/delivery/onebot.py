"""OneBotUID 可选集成：贴表情与 QQ 音乐卡片发送。"""

from __future__ import annotations

import importlib
from typing import Literal, Protocol, TypeAlias, TypedDict, runtime_checkable

from gsuid_core.logger import logger
from gsuid_core.models import Event

_ONEBOT_API_MODULES = (
    "plugins.OneBotUID.api",
    "gsuid_core.plugins.OneBotUID.api",
)


class _EmojiLikeParams(TypedDict):
    message_id: str
    emoji_id: str
    set: bool


class _JsonSegmentData(TypedDict):
    data: str


class _JsonSegment(TypedDict):
    type: Literal["json"]
    data: _JsonSegmentData


class _PrivateMusicParams(TypedDict):
    user_id: str | int
    message: list[_JsonSegment]


class _GroupMusicParams(TypedDict):
    group_id: str | int
    message: list[_JsonSegment]


_OneBotParams: TypeAlias = _EmojiLikeParams | _PrivateMusicParams | _GroupMusicParams


class _CallBotApi(Protocol):
    async def __call__(
        self,
        action: str,
        params: _OneBotParams,
        self_id: str = "",
        timeout: float = 30.0,
    ) -> object: ...


@runtime_checkable
class _OneBotApiModule(Protocol):
    OneBotApiError: type[Exception]
    call_bot_api: _CallBotApi


def _is_missing_target_module(exc: ModuleNotFoundError, module_name: str) -> bool:
    missing = exc.name
    return missing is not None and (module_name == missing or module_name.startswith(f"{missing}."))


def _load_onebot_api() -> _OneBotApiModule | None:
    for module_name in _ONEBOT_API_MODULES:
        try:
            module = importlib.import_module(module_name)
        except ModuleNotFoundError as exc:
            if not _is_missing_target_module(exc, module_name):
                logger.warning(
                    f"[Parser·OneBot] OneBotUID 依赖缺失 | module={module_name} | missing={exc.name}",
                )
            else:
                logger.debug(f"[Parser·OneBot] 未安装 OneBotUID 模块 | module={module_name}")
            continue
        if isinstance(module, _OneBotApiModule):
            return module
        logger.warning(f"[Parser·OneBot] OneBotUID 接口缺少必要成员 | module={module_name}")
    return None


def onebot_call_api_available() -> bool:
    """仅以 OneBotUID 的 call_bot_api 能否导入作为能力判断。"""
    return _load_onebot_api() is not None


async def send_music_card(ev: Event, signed_json: str) -> bool:
    """通过 OneBotUID 发送原始签名 JSON。"""
    direct = ev.user_type == "direct"
    target_id = ev.user_id if direct else ev.group_id
    if not target_id:
        logger.warning("[Parser·音乐卡片] 当前会话缺少目标 ID，跳过卡片")
        return False

    api = _load_onebot_api()
    if api is None:
        logger.warning("[Parser·音乐卡片] OneBotUID 接口不可用，跳过卡片")
        return False

    segments: list[_JsonSegment] = [{"type": "json", "data": {"data": signed_json}}]
    action: str
    params: _PrivateMusicParams | _GroupMusicParams
    if direct:
        action = "send_private_msg"
        params = {"user_id": _id_param(target_id), "message": segments}
    else:
        action = "send_group_msg"
        params = {"group_id": _id_param(target_id), "message": segments}

    try:
        response = await api.call_bot_api(
            action,
            params,
            ev.bot_self_id,
            20.0,
        )
    except (api.OneBotApiError, TimeoutError, OSError) as exc:
        logger.warning(f"[Parser·音乐卡片] OneBotUID 发送失败，跳过卡片 | error_type={type(exc).__name__}")
        return False
    if response is None:
        logger.warning("[Parser·音乐卡片] OneBotUID 未返回发送结果，跳过卡片")
        return False
    logger.info("[Parser·音乐卡片] 已交给 OneBotUID 发送")
    return True


async def react_to_trigger_message(
    ev: Event,
    emoji_id: str = "289",
) -> bool:
    """通过 OneBotUID 对触发解析的消息贴指定表情。"""
    normalized_emoji_id = emoji_id.strip()
    if not ev.msg_id or not (normalized_emoji_id.isascii() and normalized_emoji_id.isdigit()):
        return False

    api = _load_onebot_api()
    if api is None:
        logger.debug("[Parser·贴表情] 未安装 OneBotUID，已跳过")
        return False

    params: _EmojiLikeParams = {
        "message_id": ev.msg_id,
        "emoji_id": normalized_emoji_id,
        "set": True,
    }
    try:
        await api.call_bot_api(
            "set_msg_emoji_like",
            params,
            ev.bot_self_id,
            5.0,
        )
    except (api.OneBotApiError, TimeoutError, OSError) as exc:
        logger.warning(f"[Parser·贴表情] OneBotUID 贴表情失败 | error_type={type(exc).__name__}")
        return False

    logger.debug(f"[Parser·贴表情] 已请求 OneBotUID 贴表情 | emoji_id={normalized_emoji_id}")
    return True


def _id_param(value: str) -> str | int:
    return int(value) if value.isdigit() else value

"""Preserve provider reasoning round-trips without importing pipeline SDK tools.

LangChain's private conversion boundary is untyped; Any is confined here to the
same provider adapter previously embedded in core.agent.
"""
from typing import Any, Callable, Literal, Mapping, cast
from langchain_core.messages import AIMessage, BaseMessage, BaseMessageChunk
import langchain_openai.chat_models.base as _lc_base

_original_dict_to_message = cast(
    Callable[[Mapping[str, Any]], BaseMessage],
    getattr(_lc_base, "_convert_dict_to_message"),
)
_original_message_to_dict = cast(
    Callable[[BaseMessage, Literal["chat/completions", "responses"]], dict[str, Any]],
    getattr(_lc_base, "_convert_message_to_dict"),
)
_original_delta_to_message_chunk = cast(
    Callable[[Mapping[str, Any], type[BaseMessageChunk]], BaseMessageChunk],
    getattr(_lc_base, "_convert_delta_to_message_chunk"),
)


def _patched_dict_to_message(_dict: Mapping[str, Any]) -> BaseMessage:
    msg = _original_dict_to_message(_dict)
    if isinstance(msg, AIMessage):
        reasoning = _dict.get("reasoning_content")
        if reasoning:
            cast(dict[str, Any], getattr(msg, "additional_kwargs"))[
                "reasoning_content"
            ] = reasoning
    return msg


def _patched_message_to_dict(
    message: BaseMessage,
    api: Literal["chat/completions", "responses"] = "chat/completions",
) -> dict[str, Any]:
    msg_dict = _original_message_to_dict(message, api)
    if isinstance(message, AIMessage):
        reasoning = cast(dict[str, Any], getattr(message, "additional_kwargs")).get(
            "reasoning_content"
        )
        if reasoning:
            msg_dict["reasoning_content"] = reasoning
    return msg_dict


def _patched_delta_to_message_chunk(
    delta: Mapping[str, Any], default_class: type[BaseMessageChunk],
) -> BaseMessageChunk:
    chunk = _original_delta_to_message_chunk(delta, default_class)
    if isinstance(chunk, AIMessage) and (reasoning := delta.get("reasoning_content")):
        cast(dict[str, Any], getattr(chunk, "additional_kwargs"))["reasoning_content"] = reasoning
    return chunk


_installed = False


def install_reasoning_compat() -> None:
    global _installed
    if _installed:
        return
    setattr(_lc_base, "_convert_dict_to_message", _patched_dict_to_message)
    setattr(_lc_base, "_convert_message_to_dict", _patched_message_to_dict)
    setattr(_lc_base, "_convert_delta_to_message_chunk", _patched_delta_to_message_chunk)
    _installed = True

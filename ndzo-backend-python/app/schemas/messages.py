from typing import Any, Literal

from pydantic import BaseModel, Field

PROTOCOL_VERSION = 1


class StartMessage(BaseModel):
    v: int = PROTOCOL_VERSION
    type: Literal["start"]
    token: str = Field(max_length=200)
    src_lang: str = Field(max_length=8)
    dst_lang: str = Field(max_length=8)


def transcript_message(text: str, final: bool) -> dict[str, Any]:
    return {"v": PROTOCOL_VERSION, "type": "transcript", "text": text, "final": final}


def translation_message(text: str, final: bool) -> dict[str, Any]:
    return {"v": PROTOCOL_VERSION, "type": "translation", "text": text, "final": final}


def error_message(code: str) -> dict[str, Any]:
    return {"v": PROTOCOL_VERSION, "type": "error", "code": code}

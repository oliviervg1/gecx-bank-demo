"""Browser-to-proxy and proxy-to-browser WebSocket message types.

Matches `cloudbank/shared/ws_protocol.schema.json` and mirrors
`cloudbank/web/src/agent/protocol.ts`. Persona financial snapshots are owned
and loaded strictly on the server; client-function round-trip messages are
absent because screen state flows strictly server-to-browser via `ServerUiState`.
"""
from __future__ import annotations

import base64
import binascii
import json
import math
from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictFloat,
    StrictInt,
    StrictStr,
    TypeAdapter,
    ValidationError,
    ValidationInfo,
    field_validator,
    model_validator,
)
from pydantic_core import PydanticCustomError

Persona = Literal["chloe", "david", "tom", "sarah"]
TimeOfDay = Literal["morning", "afternoon", "evening"]

# Cap on a single inbound browser frame (1 MiB outer envelope; 64 KiB PCM16 = 87,384 base64 chars).
MAX_CLIENT_FRAME_BYTES = 1024 * 1024
MAX_AUDIO_B64_LEN = 87_384
_MAX_AUDIO_B64_LEN = MAX_AUDIO_B64_LEN
_MAX_SERVER_AUDIO_B64_LEN = 4 * 1024 * 1024
_MAX_TEXT_LEN = 8192


class BinaryFrameError(ValueError):
    """Raised when a client sends an unsupported binary WebSocket frame."""


class BrowserDisconnectError(Exception):
    """Raised when the browser WebSocket closes cleanly."""


class ClientProtocolError(ValueError):
    """Raised when an inbound client JSON message fails schema/protocol validation."""

    def __init__(
        self,
        detail: str,
        *,
        client_message: str = "malformed client message",
        field: str | None = None,
    ) -> None:
        self.client_message = client_message
        self.field = field
        super().__init__(detail)


# -- Client -> Proxy ----------------------------------------------------------


class ClientStart(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["start"]
    persona: Persona
    timeOfDay: TimeOfDay | None = None
    demoDate: StrictStr | None = None
    sessionId: StrictStr | None = Field(default=None, min_length=1)
    lastUiSeq: StrictInt | None = Field(default=None, ge=0)
    clientVersion: StrictInt | None = Field(default=None, ge=1, le=100)


class AudioFrame(BaseModel):
    """Base64-encoded 16-bit PCM audio frame used in both directions (`type='audio'`)."""

    model_config = ConfigDict(extra="forbid")

    type: Literal["audio"] = "audio"
    data: StrictStr = Field(min_length=1, max_length=_MAX_SERVER_AUDIO_B64_LEN)

    @field_validator("data")
    @classmethod
    def _validate_base64(cls, value: str, info: ValidationInfo) -> str:
        is_server = isinstance(info.context, dict) and info.context.get("direction") == "server"
        if not is_server and len(value) > _MAX_AUDIO_B64_LEN:
            raise PydanticCustomError(
                "string_too_long",
                "String should have at most {max_length} characters",
                {"max_length": _MAX_AUDIO_B64_LEN},
            )
        try:
            decoded = base64.b64decode(value, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise ValueError("audio data must be valid standard base64") from exc
        if not decoded:
            raise ValueError("audio data must not decode to empty bytes")
        if len(decoded) % 2 != 0:
            raise ValueError("PCM16 audio data must have an even byte length")
        return value


class ClientText(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["text"]
    text: StrictStr = Field(max_length=_MAX_TEXT_LEN)


class ClientLocation(BaseModel):
    """Opt-in browser geolocation update or revocation (`lat=None, lng=None`)."""

    model_config = ConfigDict(extra="forbid")

    type: Literal["location"]
    lat: StrictFloat | StrictInt | None
    lng: StrictFloat | StrictInt | None
    grantId: StrictInt | None = Field(default=None, ge=1, le=1_000_000)

    @field_validator("lat")
    @classmethod
    def _validate_lat(cls, value: float | int | None) -> float | int | None:
        if value is not None:
            if isinstance(value, float) and not math.isfinite(value):
                raise ValueError("lat must be finite and within [-90, 90]")
            if value < -90 or value > 90:
                raise ValueError("lat must be finite and within [-90, 90]")
        return value

    @field_validator("lng")
    @classmethod
    def _validate_lng(cls, value: float | int | None) -> float | int | None:
        if value is not None:
            if isinstance(value, float) and not math.isfinite(value):
                raise ValueError("lng must be finite and within [-180, 180]")
            if value < -180 or value > 180:
                raise ValueError("lng must be finite and within [-180, 180]")
        return value

    @model_validator(mode="after")
    def _validate_paired_coords(self) -> ClientLocation:
        if (self.lat is None) != (self.lng is None):
            raise ValueError("lat and lng must both be numbers or both be null")
        if self.lat is None and self.grantId is not None:
            raise ValueError("grantId must be null or omitted when clearing location")
        if self.lat is not None and self.grantId is None:
            raise ValueError(
                "grantId must be a positive integer when coordinates are provided"
            )
        return self


class ClientStop(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["stop"]


ClientMsg = Annotated[
    ClientStart | AudioFrame | ClientText | ClientLocation | ClientStop,
    Field(discriminator="type"),
]

_client_adapter: TypeAdapter[ClientMsg] = TypeAdapter(ClientMsg)
_UNKNOWN_TYPE_CODES = {"union_tag_invalid", "union_tag_not_found"}
_UNION_SAFE_FIELDS: dict[str, frozenset[str]] = {
    "start": frozenset(
        {
            "persona",
            "timeOfDay",
            "demoDate",
            "sessionId",
            "lastUiSeq",
            "clientVersion",
        }
    ),
    "audio": frozenset({"data"}),
    "text": frozenset({"text"}),
    "location": frozenset({"lat", "lng", "grantId"}),
    "stop": frozenset(),
}


def _classify_validation_error(exc: ValidationError) -> tuple[str, str, str | None]:
    """Derive sanitized exception detail, safe client message, and field name."""
    errors = exc.errors()
    for err in errors:
        if err["type"] in _UNKNOWN_TYPE_CODES:
            return "unknown client message", "unknown client message", "type"
        if err["type"] == "json_invalid":
            return "malformed client message", "malformed client message", None

    if errors:
        first = errors[0]
        err_type = first["type"]
        loc_strs = [str(part) for part in first.get("loc", ()) if isinstance(part, str)]
        # Branch on the discriminated union tag first so extra keys named after another
        # message type (e.g. `text` or `persona` on a `location` frame) stay scoped to
        # their own branch instead of leaking across branches.
        branch = loc_strs[0] if loc_strs and loc_strs[0] in _UNION_SAFE_FIELDS else None
        if branch is not None:
            branch_fields = _UNION_SAFE_FIELDS[branch]
            leaf = next(
                (part for part in reversed(loc_strs[1:]) if part in branch_fields),
                None,
            )
            field = leaf if leaf is not None else ("location" if branch == "location" else None)
        else:
            field = "type" if "type" in loc_strs else None

        if err_type == "string_too_long" and field == "text":
            return "text exceeds maximum length", "text exceeds maximum length", "text"
        if err_type == "string_too_long" and field == "data":
            return (
                "audio frame exceeds maximum length",
                "audio frame exceeds maximum length",
                "data",
            )
        if field == "data":
            # Static Pydantic/validator message only (never raw input values).
            raw_msg = str(first.get("msg") or "invalid audio frame")
            return raw_msg, "invalid audio frame", "data"
        if field is not None:
            msg = f"invalid {field}"
            return msg, msg, field
    return "malformed client message", "malformed client message", None


def parse_client_msg(raw: str) -> ClientMsg:
    try:
        return _client_adapter.validate_json(raw)
    except ValidationError as exc:
        detail, client_message, field = _classify_validation_error(exc)
        # Drop Pydantic's chained ValidationError (`from None`) so raw inputs such as
        # geolocation coordinates never leak into formatted exceptions or tracebacks.
        raise ClientProtocolError(
            detail,
            client_message=client_message,
            field=field,
        ) from None


def serialize_client_msg(msg: ClientMsg) -> str:
    if isinstance(msg, ClientLocation):
        # Preserve explicit `lat: null, lng: null` required by ws_protocol.schema.json,
        # while omitting `grantId` when unset so non-null coordinate frames stay schema-valid.
        dumped = msg.model_dump(mode="json")
        if dumped.get("grantId") is None:
            dumped.pop("grantId", None)
        return json.dumps(
            dumped,
            separators=(",", ":"),
        )
    return json.dumps(
        msg.model_dump(mode="json", exclude_none=True),
        separators=(",", ":"),
    )


# -- Proxy -> Client ----------------------------------------------------------


class ServerReady(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["ready"] = "ready"
    sessionId: StrictStr = Field(min_length=1)


class ServerTranscript(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["transcript"] = "transcript"
    text: StrictStr
    isFinal: StrictBool = False


class ServerText(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["text"] = "text"
    text: StrictStr
    partial: StrictBool = False


class ServerUiState(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["ui_state"] = "ui_state"
    state: dict[str, Any]
    tier: Literal[1, 2, 3] = 1


class ServerTurnDiagnostics(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["turn_diagnostics"] = "turn_diagnostics"
    turnIndex: StrictInt | None = None
    agentTransfers: list[dict[str, Any]] = Field(default_factory=list)


class ServerSearchSuggestions(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["search_suggestions"] = "search_suggestions"
    htmls: list[str] = Field(default_factory=list)
    webSearchQueries: list[str] = Field(default_factory=list)
    citations: list[dict[str, Any]] = Field(default_factory=list)


class ServerTurnComplete(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["turn_complete"] = "turn_complete"
    turnIndex: StrictInt | None = None


class ServerGoAway(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["go_away"] = "go_away"
    sessionId: StrictStr = Field(min_length=1)


class ServerSessionExpired(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["session_expired"] = "session_expired"
    message: StrictStr = "Session paused due to inactivity"


class ServerInterrupt(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["interrupt"] = "interrupt"


class ServerEnd(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["end"] = "end"


class ServerError(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["error"] = "error"
    message: StrictStr
    field: StrictStr | None = None


ServerMsg = Annotated[
    ServerReady
    | ServerTranscript
    | ServerText
    | AudioFrame
    | ServerUiState
    | ServerTurnDiagnostics
    | ServerSearchSuggestions
    | ServerTurnComplete
    | ServerGoAway
    | ServerSessionExpired
    | ServerInterrupt
    | ServerEnd
    | ServerError,
    Field(discriminator="type"),
]

_server_adapter: TypeAdapter[ServerMsg] = TypeAdapter(ServerMsg)


def parse_server_msg(raw: str) -> ServerMsg:
    try:
        return _server_adapter.validate_json(raw, context={"direction": "server"})
    except ValidationError as exc:
        raise ValueError(str(exc)) from exc


def serialize_server_msg(msg: ServerMsg) -> str:
    return json.dumps(
        msg.model_dump(mode="json", exclude_none=True),
        separators=(",", ":"),
    )

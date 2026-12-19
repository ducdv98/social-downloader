from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Literal

from social_downloader.domain.action import DecideOptions, TunnelPlan
from social_downloader.domain.extractor import ExtractOptions
from social_downloader.domain.url import Extracted

type TunnelStatus = Literal[400, 401, 404, 500]


@dataclass(frozen=True)
class TransplantRequest:
    extracted: Extracted
    options: ExtractOptions
    decision: DecideOptions
    source_index: int | None = None
    source_count: int | None = None


@dataclass(frozen=True)
class TunnelRecord:
    plan: TunnelPlan
    service: str
    headers: Mapping[str, str] = field(default_factory=dict)
    transplant: TransplantRequest | None = None


@dataclass(frozen=True)
class TunnelRejected:
    status: TunnelStatus

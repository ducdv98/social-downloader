from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Literal

from social_downloader.domain.action import TunnelPlan

type TunnelStatus = Literal[400, 401, 404, 500]


@dataclass(frozen=True)
class TunnelRecord:
    plan: TunnelPlan
    service: str
    headers: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class TunnelRejected:
    status: TunnelStatus

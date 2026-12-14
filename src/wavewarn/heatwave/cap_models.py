# src/wavewarn/heatwave/cap_models.py

from dataclasses import dataclass, field
from typing import List, Optional


@dataclass
class CAPFeed:
    """
    Registered CAP alert source.

    This represents the source/authority metadata.
    It does not contain an individual alert.
    """

    country: Optional[str] = None
    authority: Optional[str] = None
    feed_url: Optional[str] = None
    iso2: Optional[str] = None
    language: Optional[str] = None

    registered: bool = False
    accessible: Optional[bool] = None
    status: Optional[str] = None


@dataclass
class CAPArea:
    """
    Normalized geographical area from a CAP alert.
    """

    area_desc: Optional[str] = None
    polygon: List[str] = field(default_factory=list)
    circle: List[str] = field(default_factory=list)


@dataclass
class CAPAlert:
    """
    Normalized representation of a CAP alert.

    This model intentionally represents the official alert itself.
    It does NOT decide whether WaveWarn considers the conditions
    to be a heatwave.
    """

    identifier: Optional[str] = None
    sender: Optional[str] = None
    sent: Optional[str] = None

    status: Optional[str] = None
    msg_type: Optional[str] = None
    scope: Optional[str] = None

    category: Optional[str] = None
    event: Optional[str] = None

    urgency: Optional[str] = None
    severity: Optional[str] = None
    certainty: Optional[str] = None

    effective: Optional[str] = None
    onset: Optional[str] = None
    expires: Optional[str] = None

    headline: Optional[str] = None
    description: Optional[str] = None
    instruction: Optional[str] = None

    areas: List[CAPArea] = field(default_factory=list)

    source_url: Optional[str] = None

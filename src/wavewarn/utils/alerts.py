# src/wavewarn/utils/alerts.py
from typing import List, Dict, Any

from .risk_unified import COMMON_ORDER, normalize_tier


def first_window_at_or_above(timeline: List[Dict[str, Any]], min_tier: str = "high", needed_hours: int = 3):
    """
    Return the first contiguous window (start_idx, end_idx) where combined.tier >= min_tier
    holds for at least needed_hours. timeline entries must have keys: "ts" and "combined":{"tier": ...}

    Tiers use the shared scale: unknown < safe < caution < moderate < high < extreme.
    (The old label "risk" is still accepted and means "high".)
    """
    thresh = COMMON_ORDER.get(normalize_tier(min_tier), COMMON_ORDER["high"])
    run_start = None
    for i, row in enumerate(timeline):
        tier = row.get("combined", {}).get("tier", "unknown")
        ok = COMMON_ORDER.get(normalize_tier(tier), 0) >= thresh
        if ok and run_start is None:
            run_start = i
        if not ok and run_start is not None:
            if i - run_start >= needed_hours:
                return run_start, i - 1
            run_start = None
    # tail run
    if run_start is not None and len(timeline) - run_start >= needed_hours:
        return run_start, len(timeline) - 1
    return None

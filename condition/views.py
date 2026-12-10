"""Views sent for condition rating: native-pixel crops inside the API's image budget."""

from __future__ import annotations

import math

import numpy as np

from condition.manifest import Crop

MAX_LONG_EDGE = 2576      # px; larger images are downscaled by the API (vision docs, Dec 2026)
MAX_VISUAL_TOKENS = 4784  # ceil(w/28) * ceil(h/28)
PATCH = 28


class OversizedView(ValueError):
    """The view would be downscaled by the API. Crop tighter; never resize."""


def visual_tokens(width: int, height: int) -> int:
    """Visual tokens the API charges for an image of this size."""
    return math.ceil(width / PATCH) * math.ceil(height / PATCH)


def check_budget(width: int, height: int) -> None:
    """Raise OversizedView if an image of this size would be downscaled by the API."""
    if max(width, height) > MAX_LONG_EDGE or visual_tokens(width, height) > MAX_VISUAL_TOKENS:
        raise OversizedView(
            f"{width}x{height} px ({visual_tokens(width, height)} visual tokens) exceeds "
            f"{MAX_LONG_EDGE} px / {MAX_VISUAL_TOKENS} tokens and would be downscaled. "
            "Set camera.crop in the manifest to a carriageway window of at most 2576x1456."
        )


def carriageway_view(frame: np.ndarray, crop: Crop | None) -> np.ndarray:
    """Cut the rating view out of a native frame. Pixels are copied, never resampled."""
    h, w = frame.shape[:2]
    if crop is None:
        view = frame
    else:
        if crop.x < 0 or crop.y < 0 or crop.x + crop.width > w or crop.y + crop.height > h:
            raise ValueError(f"crop {crop} does not fit inside the {w}x{h} frame")
        view = frame[crop.y:crop.y + crop.height, crop.x:crop.x + crop.width]
    check_budget(view.shape[1], view.shape[0])
    return view

"""Local beat handlers. The render worker dispatches names in this registry."""

from __future__ import annotations

from typing import Any, Callable

from handlers.framing import (
    dual_speaker_crop,
    face_center_lock,
    object_focus_crop,
    pip_circle_cam,
)
from handlers.pacing import (
    apply_zoom_punch,
    auto_duck_bgm,
    beat_cut_sync,
    dialogue_turn_stitch,
)
from handlers.typography import (
    render_list_counter_badge,
    render_persisted_header,
    render_redacted_reveal,
    render_speaker_tag,
    render_word_karaoke,
)

Handler = Callable[..., Any]

HANDLER_REGISTRY: dict[str, Handler] = {
    "face_center_lock": face_center_lock,
    "dual_speaker_crop": dual_speaker_crop,
    "object_focus_crop": object_focus_crop,
    "pip_circle_cam": pip_circle_cam,
    "render_persisted_header": render_persisted_header,
    "render_speaker_tag": render_speaker_tag,
    "render_word_karaoke": render_word_karaoke,
    "render_list_counter_badge": render_list_counter_badge,
    "render_redacted_reveal": render_redacted_reveal,
    "apply_zoom_punch": apply_zoom_punch,
    "beat_cut_sync": beat_cut_sync,
    "dialogue_turn_stitch": dialogue_turn_stitch,
    "auto_duck_bgm": auto_duck_bgm,
}

__all__ = ["HANDLER_REGISTRY", *HANDLER_REGISTRY.keys()]

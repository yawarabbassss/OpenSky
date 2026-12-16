"""Confirmations answered in the Control Center.

The Windows and Linux clients have no window, so they answer no to every
confirmation: sending or deleting could never be approved there. While the
Control Center is open in a browser, it asks instead. The Mac app keeps its own
confirmation pill.

An agent that controls the screen could click Approve itself. It cannot here:
the run that asked is waiting for the answer and posts nothing meanwhile, no
other run may act at the same time (safety/acting.py), and an answer that comes
faster than a person could read the question is ignored.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from dataclasses import dataclass, field
from io import BytesIO

from PIL import Image, ImageDraw

TIMEOUT_S = 60.0
MIN_READ_S = 0.7  # an answer before this is a click that was already on its way
ATTACHED_S = 6.0  # the page polls every second; silent longer means closed


@dataclass
class Pending:
    summary: str
    reason: str
    app: str
    future: asyncio.Future
    picture: bytes | None = None  # JPEG of the screen around the target, with the spot marked
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    asked: float = field(default_factory=time.monotonic)

    def describe(self) -> dict:
        left = max(0, TIMEOUT_S - (time.monotonic() - self.asked))
        return dict(
            id=self.id,
            summary=self.summary,
            reason=self.reason,
            app=self.app,
            seconds=round(left),
            picture=self.picture is not None,
        )


def marked_spot(jpeg: bytes, x: int, y: int) -> bytes | None:
    """The part of the frame around (x, y) with a ring on the spot: "click 300
    200" says nothing to a person, the button it lands on does."""
    try:
        with Image.open(BytesIO(jpeg)) as im:
            w, h = min(640, im.width), min(360, im.height)
            left = min(max(0, x - w // 2), im.width - w)
            top = min(max(0, y - h // 2), im.height - h)
            crop = im.crop((left, top, left + w, top + h)).convert("RGB")
        draw, cx, cy = ImageDraw.Draw(crop), x - left, y - top
        for radius, width, color in ((20, 7, "#ffffff"), (19, 4, "#e3365a")):
            draw.ellipse((cx - radius, cy - radius, cx + radius, cy + radius), outline=color, width=width)
        out = BytesIO()
        crop.save(out, "JPEG", quality=82)
        return out.getvalue()
    except (OSError, ValueError):
        return None


class ApprovalDesk:
    def __init__(self) -> None:
        self.pending: Pending | None = None
        self._seen = float("-inf")

    def seen(self) -> None:
        """The signed-in page just asked for the state, so someone may be there."""
        self._seen = time.monotonic()

    @property
    def attached(self) -> bool:
        return time.monotonic() - self._seen < ATTACHED_S

    def answers_for(self, session) -> bool:
        """Only for clients that cannot ask the user themselves."""
        return self.attached and not session.local and session.platform in ("windows", "linux")

    async def ask(self, summary: str, reason: str, app: str = "", picture: bytes | None = None) -> bool:
        """True only for an explicit yes. No answer in time is no."""
        p = Pending(summary, reason, app, asyncio.get_running_loop().create_future(), picture)
        self.pending = p
        try:
            async with asyncio.timeout(TIMEOUT_S):
                return await p.future is True
        except TimeoutError:
            return False
        finally:
            if self.pending is p:
                self.pending = None

    def answer(self, pending_id: str, approved: bool) -> str | None:
        """Why the answer was not taken, or None."""
        p = self.pending
        if p is None or p.id != pending_id or p.future.done():
            return "This question is no longer open."
        if approved and time.monotonic() - p.asked < MIN_READ_S:
            return "Read the question first, then approve."
        p.future.set_result(approved is True)
        return None

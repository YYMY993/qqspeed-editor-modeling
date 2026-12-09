"""QQ Speed editor MCP. Stdout is reserved for the stdio protocol."""
import sys
from threading import Lock
from typing import Literal

from mcp.server.fastmcp import FastMCP

from controller import Controller
from panel import Unavailable
from placement import Placement, map_budget

app = FastMCP("qqspeed-editor")
control = Controller(hud_reader=map_budget)
placement = Placement()
lock = Lock()


def run(call, *args):
    with lock:
        try:
            return call(*args)
        except Unavailable as exc:
            return {"status": "blocked", "reason": str(exc)}
        except Exception as exc:
            print(f"Editor error: {exc!r}", file=sys.stderr)
            return {"status": "error", "reason": type(exc).__name__}


@app.tool()
def editor_status() -> dict:
    """Find the Windows editor and check input privilege and foreground, without capturing an image."""
    return run(control.status)


@app.tool()
def read_editor(activate: bool = False) -> dict:
    """Read a primitive's 12 fields or a group's 9 fields, plus the budget when recognizable.
    Set activate=true to bring the editor forward. A writable observation expires after 60 seconds."""
    return run(control.observe, activate)


@app.tool()
def nudge_field(observation: str,
                field: Literal["position.x", "position.y", "position.z",
                               "rotation.x", "rotation.y", "rotation.z"],
                expected_before: str, expected_after: str) -> dict:
    """Click one named +/- button once. expected_after is the exact value expected after ONE step.
    Acquire a fresh observation per call. Only verified indicates success. Never auto-retry uncertain."""
    return run(control.nudge, observation, field, expected_before, expected_after)


@app.tool()
def prepare_card_drag(card_name: str, source_xy: list[int] | None = None,
                      landing_xy: list[int] | None = None, expected_delta: int | None = None) -> dict:
    """Find an exact visible palette name, hover it, and return one placement observation.
    A source hint in client pixels can disambiguate namesakes or reveal a clipped card's tooltip.
    Supply a seen landing on populated maps. On zero-budget maps a clear patch may be proposed.
    This step sends no mouse button. expected_delta is the actual intended single-instance map cost."""
    return run(placement.prepare,card_name,source_xy,landing_xy,expected_delta)


@app.tool()
def place_prepared_card(observation: str) -> dict:
    """Consume one prepared placement once, compare map budget and selection, and return the receipt.
    An uncertain receipt may represent a successful placement. Inspect the scene before any new drag."""
    return run(placement.place,observation)


if __name__ == "__main__":
    app.run(transport="stdio")

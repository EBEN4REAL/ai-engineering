"""Interactive terminal UI for the payment agent.

Usage:
    python cli.py                             # interactive prompt
    python cli.py "Why did TXN-1042 fail?"    # ask a single question
"""
import json
import sys
import time

from openai import OpenAIError
from rich.console import Console
from rich.live import Live
from rich.markdown import Markdown
from rich.panel import Panel
from rich.text import Text

from agent_loop import MODEL, run_agent

# Demo identity. A real CLI would get this from a login flow.
DEMO_USER_ID = "customer-001"

ACCENT = "#d97757"
ACCENT_LIGHT = "#f2b8a0"
SPINNER_FRAMES = "·✢✳✶✻✽✻✶✳✢"
VERBS = (
    "Thinking",
    "Investigating",
    "Cross-checking",
    "Analyzing",
    "Reconciling",
    "Tracing",
)
SECONDS_PER_VERB = 3


def shimmer(label: str, t: float) -> Text:
    """Sweep a bright highlight across the label, left to right."""
    width = len(label) + 6
    center = int(t * 14) % width - 3

    text = Text()
    for i, char in enumerate(label):
        distance = abs(i - center)
        if distance == 0:
            style = "bold bright_white"
        elif distance == 1:
            style = f"bold {ACCENT_LIGHT}"
        else:
            style = ACCENT
        text.append(char, style=style)
    return text


class ThinkingIndicator:
    """Animated status line: pulsing glyph, shimmering verb, elapsed time.

    Rich calls __rich__ on every refresh, so each frame is computed
    from the current time.
    """

    def __init__(self, run_started_at: float, verb_offset: int):
        self.run_started_at = run_started_at
        self.phase_started_at = time.monotonic()
        self.verb_offset = verb_offset

    def __rich__(self) -> Text:
        now = time.monotonic()
        phase = now - self.phase_started_at

        frame = SPINNER_FRAMES[int(phase * 10) % len(SPINNER_FRAMES)]
        verb_index = self.verb_offset + int(phase // SECONDS_PER_VERB)
        verb = VERBS[verb_index % len(VERBS)] + "…"
        elapsed = now - self.run_started_at

        line = Text()
        line.append(f"{frame} ", style=f"bold {ACCENT}")
        line.append_text(shimmer(verb, phase))
        line.append(f"  ({elapsed:.0f}s · ctrl+c to interrupt)", style="dim")
        return line


def format_tool_call(name: str, raw_arguments: str) -> Text:
    try:
        arguments = json.loads(raw_arguments)
        shown = ", ".join(
            f"{key}={json.dumps(value)}" for key, value in arguments.items()
        )
    except (ValueError, AttributeError):
        shown = raw_arguments

    # Text objects (not markup strings) so model-provided
    # values can't inject rich formatting codes.
    line = Text()
    line.append("⏺ ", style=ACCENT)
    line.append(name, style="bold")
    line.append(f"({shown})")
    return line


def format_tool_result(result: dict) -> Text:
    line = Text("  ⎿  ", style="dim")

    if "error" in result:
        line.append(f"error: {result['error']}", style="red")
        return line

    summary = " · ".join(
        f"{key}: {value}" for key, value in result.items() if value is not None
    )
    line.append(summary, style="dim")
    return line


class AgentRenderer:
    """Turns agent events into terminal output.

    At most one Live display is active at a time: either the
    thinking indicator or the streaming answer.
    """

    def __init__(self, console: Console):
        self.console = console
        self.started_at = time.monotonic()
        self.live = None
        self.mode = None  # "thinking", "text" or None
        self.text = ""
        self.streamed_text = False
        self.has_output = False
        self.phase = 0

    def elapsed(self) -> float:
        return time.monotonic() - self.started_at

    def handle(self, event: str, **data) -> None:
        if event == "thinking":
            self._show_thinking()
        elif event == "text_delta":
            self._stream_text(data["text"])
        elif event == "tool_call":
            self.close()
            self._begin_block()
            self.console.print(format_tool_call(data["name"], data["arguments"]))
        elif event == "tool_result":
            # One line, cut with "…" at the terminal edge.
            self.console.print(
                format_tool_result(data["result"]),
                no_wrap=True,
                overflow="ellipsis",
            )

    def _begin_block(self) -> None:
        # Blank line between blocks (tool calls, answer text).
        if self.has_output:
            self.console.print()
        self.has_output = True

    def _show_thinking(self) -> None:
        self.close()
        indicator = ThinkingIndicator(self.started_at, verb_offset=self.phase)
        self.phase += 1
        self._start(
            Live(
                indicator,
                console=self.console,
                refresh_per_second=20,
                transient=True,  # disappears when stopped
            ),
            mode="thinking",
        )

    def _stream_text(self, chunk: str) -> None:
        if self.mode != "text":
            self.close()
            self._begin_block()
            self.text = ""
            self._start(
                Live(
                    # Re-render the accumulated markdown on each refresh.
                    get_renderable=lambda: Markdown(self.text),
                    console=self.console,
                    refresh_per_second=15,
                    vertical_overflow="visible",
                ),
                mode="text",
            )
        self.text += chunk
        self.streamed_text = True

    def _start(self, live: Live, mode: str) -> None:
        live.start()
        self.live = live
        self.mode = mode

    def close(self) -> None:
        if self.live is not None:
            self.live.stop()
        self.live = None
        self.mode = None


def show_outcome(console: Console, result: dict, elapsed: float) -> None:
    status = result["status"]

    if status == "completed":
        # The answer itself was already streamed above.
        icon, style = "✓", "green"
    elif status == "pending_approval":
        approval = result["approval"]
        body = Text()
        body.append(f"Cancel mandate {approval['mandate_id']}?\n", style="bold")
        body.append(f"Approval ID: {approval['approval_id']}\n", style="dim")
        body.append(result["answer"])
        console.print(
            Panel(body, title="Approval required", border_style="yellow", expand=False)
        )
        icon, style = "⏸", "yellow"
    else:
        console.print(Text(f"⚠  {result['answer']}", style="yellow"))
        icon, style = "⚠", "yellow"

    tool_calls = result["tool_calls"]
    steps = result["steps"]
    footer = Text()
    footer.append(f"\n{icon} ", style=style)
    footer.append(
        f"{elapsed:.1f}s · "
        f"{tool_calls} tool call{'s' if tool_calls != 1 else ''} · "
        f"{steps} step{'s' if steps != 1 else ''}",
        style="dim",
    )
    console.print(footer)


def ask(console: Console, question: str) -> None:
    renderer = AgentRenderer(console)
    error = None

    try:
        result = run_agent(
            question,
            authenticated_user_id=DEMO_USER_ID,
            on_event=renderer.handle,
        )
    except KeyboardInterrupt:
        error = Text("⏹  Interrupted.", style="yellow")
    except (OpenAIError, RuntimeError, ValueError) as exc:
        error = Text(f"✗  {exc}", style="red")
    finally:
        # Always stop the live display so the terminal is left clean.
        renderer.close()

    if error is not None:
        console.print(error)
        return

    if result["status"] == "completed" and not renderer.streamed_text:
        console.print(Markdown(result["answer"]))

    show_outcome(console, result, renderer.elapsed())


def print_banner(console: Console) -> None:
    body = Text()
    body.append("✻ ", style=ACCENT)
    body.append("Payment AI Agent\n", style="bold")
    body.append(f"  model: {MODEL} · signed in as {DEMO_USER_ID}\n", style="dim")
    body.append("  Try: Why did TXN-1042 fail? · type 'exit' to quit", style="dim")
    console.print(Panel(body, border_style=ACCENT, expand=False, padding=(0, 1)))


def main() -> None:
    console = Console()

    if len(sys.argv) > 1:
        ask(console, " ".join(sys.argv[1:]))
        return

    print_banner(console)

    while True:
        try:
            console.print()
            question = console.input(f"[bold {ACCENT}]❯[/] ").strip()
        except (EOFError, KeyboardInterrupt):
            console.print()
            break

        if not question:
            continue
        if question.lower() in {"exit", "quit"}:
            break

        console.print()
        ask(console, question)


if __name__ == "__main__":
    main()

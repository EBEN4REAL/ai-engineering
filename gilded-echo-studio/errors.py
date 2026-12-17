"""Errors shared by the production steps, the doctor and (later) the job runner."""


class ProductionError(RuntimeError):
    """A step cannot finish (bad script, missing input, a clip that came out wrong, a missing tool). The message says
    what to fix. Raised instead of SystemExit so a worker or test can catch it; the command line turns it into an
    exit code."""

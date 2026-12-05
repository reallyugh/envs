"""tracecap: render agent trajectories (SFT teacher traces and RL rollouts) as a
step-by-step HTML viewer, per-step PNG streams and videos, for quick quality review.

Everything here runs locally. Nothing calls a model, an API or a cloud service.
"""

from .adapter import Step, Trace, load_trace, load_traces, normalize

__all__ = ["Step", "Trace", "load_trace", "load_traces", "normalize"]

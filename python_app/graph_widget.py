"""Workflow graph canvas facade backed by `python_app.ui.graph_widget`."""

from .ui.graph_widget import GRAPH_PALETTE, PipelineGraphCanvas

__all__ = [
    "GRAPH_PALETTE",
    "PipelineGraphCanvas",
]

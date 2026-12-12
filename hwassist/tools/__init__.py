from . import battery, cpu, gpu, memory, overview, storage, system
from .base import Capability, Tool, ToolResult

ALL_TOOLS = (
    cpu.TOOL,
    memory.TOOL,
    storage.TOOL,
    gpu.TOOL,
    battery.TOOL,
    system.TOOL,
    overview.TOOL,
)

__all__ = ["ALL_TOOLS", "Capability", "Tool", "ToolResult"]

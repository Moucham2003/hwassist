"""Exception hierarchy. Every failure the assistant can anticipate maps to one of these."""


class HWAssistError(Exception):
    """Base class for all expected errors."""


class CommandNotAllowed(HWAssistError):
    """A command key that is not in the allow-list was requested."""


class PathNotAllowed(HWAssistError):
    """A file or directory outside the read allow-list was requested."""


class ToolUnavailable(HWAssistError):
    """A required binary is not installed on this machine."""


class PrivilegeError(HWAssistError):
    """A privileged command could not be run (no sudo rule, sudo disabled, ...)."""


class CommandFailed(HWAssistError):
    """A command ran but failed or timed out."""


class ParseError(HWAssistError):
    """Command output did not look the way the parser expected."""

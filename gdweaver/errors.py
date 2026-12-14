"""Typed exceptions. Every error names the Godot thing involved and, where possible, the fix."""
from __future__ import annotations

from typing import Any


class GDWeaverError(Exception):
    """Base class for every error raised by gdweaver."""


class BridgeError(GDWeaverError):
    """The bridge answered a request with an error."""

    def __init__(self, code: int, message: str, data: Any = None):
        super().__init__(f"[{code}] {message}")
        self.code = code
        self.message = message
        self.data = data


class AuthenticationError(BridgeError):
    """The bridge rejected the session token."""


class ProtocolError(GDWeaverError):
    """Malformed, oversized or out-of-order frame. The connection is closed, never reused."""


class EngineLost(GDWeaverError):
    """The connection to Godot dropped. Any request in flight has an UNKNOWN outcome and is
    never resent automatically: start a new session and check the project state."""

    def __init__(self, message: str, exit_code: int | None = None, log_tail: str = ""):
        super().__init__(message + (f"\nexit code: {exit_code}" if exit_code is not None else "")
                         + (f"\nGodot output (last lines):\n{log_tail}" if log_tail else ""))
        self.exit_code = exit_code
        self.log_tail = log_tail


class EngineTimeout(EngineLost):
    """No reply within the timeout. The outcome is unknown and the session is closed."""


class BatchError(BridgeError):
    """An operation in a batch failed. Batches are not transactions: operations before
    `op_index` ran and their effects stay; operations after it never ran."""

    @property
    def _d(self) -> dict:
        return self.data if isinstance(self.data, dict) else {}

    @property
    def op_index(self) -> int | None:
        return self._d.get("op_index")

    @property
    def completed(self) -> list:
        """Decoded results of the operations that completed before the failure."""
        return self._d.get("results", [])

    @property
    def engine_errors(self) -> list[dict]:
        """Errors Godot logged while the failing operation ran (message, file, line, backtrace)."""
        return self._d.get("errors", [])

    def __str__(self) -> str:
        s = super().__str__()
        if self.op_index is not None:
            s += f" (operation {self.op_index})"
        for e in self.engine_errors[:5]:
            s += f"\n  Godot {e.get('kind', 'error')}: {e.get('message')}"
            if e.get("function"):
                s += f" [{e.get('function')} {e.get('file')}:{e.get('line')}]"
            if e.get("backtrace"):
                s += "\n    " + e["backtrace"].strip().replace("\n", "\n    ")
        return s


class EngineError(BatchError):
    """The operation returned normally but Godot logged an error while it ran."""


class StaleObjectError(BatchError):
    """The Godot object was freed (by the SDK or by game code) or its handle was released."""


class OperationNotExecuted(GDWeaverError):
    """A deferred value whose operation never ran because an earlier operation failed."""


class NotCommitted(GDWeaverError):
    """A deferred value was read before its batch was committed."""


class BatchStateError(GDWeaverError):
    """A batch was committed twice after failing or with an unknown outcome. Batches are
    never replayed: build a new batch after checking the state."""


class SessionClosed(GDWeaverError):
    """The session this object belongs to has been closed."""


class WrongSession(GDWeaverError):
    """An object from one session was used in another."""


class NoActiveSession(GDWeaverError):
    """A Godot object was created outside `with gd.open_project(...)`."""


class RequiresCapability(GDWeaverError):
    """The connected bridge does not offer a capability this call needs."""

    HINTS = {
        "render": "open the project with rendering: gd.open_project(path, render=True) (it opens a "
                  "small window, so it needs a display and a GPU)",
        "editor": "open the project in the editor: gd.open_editor(path)",
        "import": "close the session and open it again (the import step runs at launch), or use "
                  "project.import_files()",
        "fs.move": "use project.files.move(src, dst)",
    }

    def __init__(self, capability: str, what: str = "", hint: str = ""):
        hint = hint or self.HINTS.get(capability, "")
        super().__init__(f"{what or 'this call'} requires the '{capability}' capability, which "
                         f"this session's bridge does not provide" + (f"; {hint}" if hint else ""))
        self.capability = capability


class EditorOnly(GDWeaverError):
    """The call is for the editor's own state and needs a session from gd.open_editor()."""


class NotInEditor(GDWeaverError):
    """The call would disturb a running editor (play(), changing the main loop's scene)."""


class UnsupportedEngine(GDWeaverError):
    """The Godot binary is missing, not runnable or not a supported version."""


class EngineStartError(GDWeaverError):
    """Godot did not start the bridge."""


class ProjectLocked(GDWeaverError):
    """Another SDK session is writing to this project."""


class ImportFailed(GDWeaverError):
    """Godot's import step reported errors."""


class ImportTimeout(ImportFailed):
    """Godot's import step did not finish in time."""


class UnsupportedValue(TypeError, GDWeaverError):
    """A Python value that cannot be represented as the Godot type it is sent as."""


class ImmutableValue(AttributeError, GDWeaverError):
    """Godot value types (Vector3, Color, ...) are immutable in Python."""


class ScriptError(GDWeaverError):
    """A GDScript failed to compile. Nothing was written (unless `written`: the end of a
    project.scripts.deferred() block found preloads that were never saved)."""

    def __init__(self, path: str, errors: list[dict], *, deferred: bool = False, written: bool = False):
        lines = "\n".join(f"  {path} line {e.get('line')}: {e.get('message')}" for e in errors)
        import re
        hint = ""
        for e in errors:
            m = re.search(r'Identifier (?:"(\w+)" not declared|not found: (\w+))', str(e.get("message", "")))
            name = m and (m.group(1) or m.group(2))
            if name and name[:1].isupper():
                hint = (f"\nIf {name} is an autoload or a class_name script, Godot only knows it after "
                        f"a restart: register it (project.settings['autoload/{name}'] = "
                        "'*res://path/to/script.gd'), call project.restart(), then create this script.")
                break
        if not hint and not deferred and any('Preload file "res://' in str(e.get("message", "")) for e in errors):
            hint = ("\nTo preload a scene or resource that is saved later in the build, create the "
                    "scripts inside `with project.scripts.deferred():` (or save the file first).")
        done = ("The scripts were written; save the missing files, or fix the preloads."
                if written else "Nothing was written.")
        super().__init__(f"GDScript {path} does not compile. {done}\n{lines}{hint}")
        self.path = path
        self.errors = errors


class NotInSceneTree(GDWeaverError):
    """A method that needs a running scene tree (look_at, global_transform, ...) was called
    on a node that is only being authored."""

    def __init__(self, message: str, cause: "BatchError | None" = None):
        detail = ""
        if cause is not None:
            detail = "".join(f"\n  Godot {e.get('kind', 'error')}: {e.get('message')}" for e in cause.engine_errors[:3])
        super().__init__(message + detail)
        self.engine_errors = cause.engine_errors if cause is not None else []


class SceneError(GDWeaverError):
    """A scene operation was refused (read-only scene, wrong root, existing file)."""


class SettingsError(GDWeaverError):
    """A project setting could not be changed safely; project.godot was left unchanged."""


class NodeNotFound(LookupError, GDWeaverError):
    """No node at the given path."""


class SceneNotSafeToEdit(GDWeaverError):
    """Re-saving this scene with no edits changes it; editing it here could lose data."""


class SharedResourceEdit(GDWeaverError):
    """Editing a resource that belongs to another file would change every user of it."""


class FileConflict(GDWeaverError):
    """Refusing to overwrite a file that already exists with different content."""


class UnsavedChanges(GDWeaverError):
    """A restart would lose work that exists only in the running engine. `.report` is the
    project.unsaved() report that lists it."""

    def __init__(self, action: str, report: Any):
        super().__init__(
            f"{action} would lose work that is not saved:\n{report}\n"
            "Save it first (scene.save(), project.save(resource, path)), free what you do not need, "
            "or pass discard_unsaved=True to drop it.")
        self.report = report


class ScriptInUse(GDWeaverError):
    """An overwrite would change what a script extends so that the nodes and scenes using it
    can no longer take it. Nothing was written."""


class ActionFailed(GDWeaverError):
    """An editor action could not be applied. Nothing of it stays: a step refused before
    anything was sent left the scene and the undo history untouched; a step that failed
    inside Godot was undone, so the scene is as it was (the failed action is then on the
    redo side of the history, and the next action drops it)."""


class MoveFailed(GDWeaverError):
    """A file move could not be completed or verified. Every change it made was undone:
    the files, the references and the moved assets are back where they were."""


class ExportFailed(GDWeaverError):
    """Godot's export did not produce a working build. `.log` holds Godot's output."""

    def __init__(self, message: str, log: str = ""):
        super().__init__(message)
        self.log = log


class ExportTemplatesMissing(ExportFailed):
    """The export templates for this Godot version are not installed."""

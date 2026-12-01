"""Minimal stand-in for OrcaSlicer's embedded `orca` module (shapes taken from the C++ bindings)."""
import json, types, enum
_registered = []
_pkg = None
class ExecutionResult:
    def __init__(self, status, message="", data=""): self.status, self.message, self.data = status, message, data
    @staticmethod
    def success(message="", data=""): return ExecutionResult("Success", message, data)
    @staticmethod
    def failure(status, message, data=""): return ExecutionResult(status, message, data)
class PluginResult:
    Success, Skipped, RecoverableError, FatalError = "Success", "Skipped", "RecoverableError", "FatalError"
class _Base:
    _configs = {}
    def get_config(self): return json.dumps(_Base._configs.get(self.get_name(), {}))
    def save_config(self, s): _Base._configs[self.get_name()] = json.loads(s); return True
    def on_load(self): pass
    def on_unload(self): pass
    def on_lifecycle_event(self, e, c): pass
pages = types.SimpleNamespace()
class PagesPluginCapabilityBase(_Base):
    sender = None
    def __init__(self): pass
    def post_message(self, data):
        if PagesPluginCapabilityBase.sender: PagesPluginCapabilityBase.sender(json.dumps(data))
pages.PagesPluginCapabilityBase = PagesPluginCapabilityBase
class Step(enum.Enum):
    posSlice = 1; psGCodePostProcess = 99
slicing = types.SimpleNamespace(SlicingPipelineCapabilityBase=type("SlicingPipelineCapabilityBase", (_Base,), {"__init__": lambda self: None}), Step=Step)
class LifecycleEvent(enum.Enum):
    SliceStarted = 1; SlicingJobComplete = 2
    DeviceSelected = 3; DeviceOnline = 4; DeviceOffline = 5; DeviceDiscovered = 6; PrintStateChanged = 7
    PrintJobStarted = 8; PrintJobFinished = 9; UploadStarted = 10; UploadFinished = 11; PresetSelected = 12; ObjectAdded = 13; SendJobStarted = 14
class LifecycleEvtCode(enum.Enum):
    Ok = 0; Error = 1; Warn = 2
script = types.SimpleNamespace(ScriptPluginCapabilityBase=type("ScriptPluginCapabilityBase", (_Base,), {"__init__": lambda self: None}))
class base: pass
def plugin(cls):
    global _pkg; _pkg = cls; return cls
def register_capability(cls): _registered.append(cls)
_requested = []                  # what request_permissions was asked for (OrcaSlicer 2.5: only while the plugin loads)
def request_permissions(fs_read=(), fs_readwrite=(), network_http=(), network_socket=(), process=(), threading=False, network=()):
    _requested.append({"fs_read": list(fs_read), "fs_readwrite": list(fs_readwrite), "network": list(network) + list(network_http),
                       "network_socket": list(network_socket), "process": list(process), "threading": threading})

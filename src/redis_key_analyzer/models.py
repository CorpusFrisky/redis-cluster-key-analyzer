"""Data models for Redis key analysis."""

from dataclasses import dataclass, field
from enum import Enum
from typing import Optional


class RedisCommandType(Enum):
    """Classification of Redis commands."""
    SINGLE_KEY = "single_key"
    MULTI_KEY = "multi_key"
    TRANSACTION_START = "transaction_start"
    TRANSACTION_END = "transaction_end"
    PIPELINE = "pipeline"
    LUA_SCRIPT = "lua_script"
    WATCH = "watch"


@dataclass
class SourceLocation:
    """Location in source code."""
    file_path: str
    line_start: int
    line_end: int
    col_start: int = 0
    col_end: int = 0

    def __str__(self) -> str:
        return f"{self.file_path}:{self.line_start}"


@dataclass
class KeyComponent:
    """A component of a Redis key (static or dynamic)."""
    value: str
    is_static: bool
    variable_name: Optional[str] = None
    variable_origin: Optional[str] = None  # e.g., "request.user.id"

    def __str__(self) -> str:
        if self.is_static:
            return self.value
        return f"{{{self.variable_name or '?'}}}"


@dataclass
class KeyPattern:
    """A Redis key pattern with static and dynamic parts."""
    components: list[KeyComponent]
    raw_expression: str
    location: SourceLocation

    def to_pattern_string(self) -> str:
        """Convert to pattern like 'user:{user_id}:profile'."""
        return "".join(str(c) for c in self.components)

    def get_dynamic_components(self) -> list[KeyComponent]:
        """Get all dynamic (variable) components."""
        return [c for c in self.components if not c.is_static]

    def get_common_variable(self) -> Optional[str]:
        """Get the primary variable name if there's a clear one."""
        dynamic = self.get_dynamic_components()
        if len(dynamic) == 1:
            return dynamic[0].variable_name
        return None


@dataclass
class RedisOperation:
    """A single Redis operation detected in source code."""
    command: str
    command_type: RedisCommandType
    keys: list[KeyPattern]
    location: SourceLocation
    context_id: Optional[str] = None  # Links to transaction/pipeline context

    def __str__(self) -> str:
        keys_str = ", ".join(k.to_pattern_string() for k in self.keys)
        return f"{self.command}({keys_str}) at {self.location}"


@dataclass
class AtomicContext:
    """A context where multiple operations must be atomic (transaction/pipeline)."""
    context_type: str  # "transaction", "pipeline", "multi_key_command"
    operations: list[RedisOperation] = field(default_factory=list)
    location: SourceLocation = None
    watch_keys: list[KeyPattern] = field(default_factory=list)

    def get_all_keys(self) -> list[KeyPattern]:
        """Get all keys involved in this atomic context."""
        keys = list(self.watch_keys)
        for op in self.operations:
            keys.extend(op.keys)
        return keys


@dataclass
class CoLocationCluster:
    """A cluster of keys that must be co-located in the same slot."""
    key_patterns: list[KeyPattern]
    reason: str
    source_locations: list[SourceLocation]
    common_variable: Optional[str] = None

    def __post_init__(self):
        # Try to identify common variable across patterns
        variables = set()
        for pattern in self.key_patterns:
            var = pattern.get_common_variable()
            if var:
                variables.add(var)
        if len(variables) == 1:
            self.common_variable = variables.pop()


@dataclass
class HashTagRecommendation:
    """A recommended hash tag scheme for a cluster of keys."""
    cluster: CoLocationCluster
    recommended_tag: str
    old_patterns: list[str]
    new_patterns: list[str]
    rationale: str


@dataclass
class AnalysisResult:
    """Complete analysis result for a codebase."""
    files_scanned: int
    operations: list[RedisOperation]
    key_patterns: list[KeyPattern]
    atomic_contexts: list[AtomicContext]
    co_location_clusters: list[CoLocationCluster]
    recommendations: list[HashTagRecommendation]
    issues: list[str] = field(default_factory=list)

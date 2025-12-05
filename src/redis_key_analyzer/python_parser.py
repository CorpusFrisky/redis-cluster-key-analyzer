"""Python AST parser for detecting Redis operations."""

import ast
from pathlib import Path
from typing import Optional

from .models import (
    AtomicContext,
    KeyComponent,
    KeyPattern,
    RedisCommandType,
    RedisOperation,
    SourceLocation,
)


# Redis commands and their key positions
SINGLE_KEY_COMMANDS = {
    "get", "set", "setnx", "setex", "psetex", "getset", "getex", "getdel",
    "incr", "incrby", "incrbyfloat", "decr", "decrby",
    "append", "strlen", "setrange", "getrange",
    "hget", "hset", "hsetnx", "hmset", "hmget", "hgetall", "hdel",
    "hincrby", "hincrbyfloat", "hkeys", "hvals", "hlen", "hexists",
    "lpush", "rpush", "lpop", "rpop", "llen", "lrange", "lindex", "lset",
    "linsert", "lrem", "ltrim",
    "sadd", "srem", "smembers", "sismember", "scard", "spop", "srandmember",
    "zadd", "zrem", "zscore", "zrank", "zrevrank", "zrange", "zrevrange",
    "zrangebyscore", "zrevrangebyscore", "zcard", "zcount", "zincrby",
    "expire", "expireat", "ttl", "pttl", "persist",
    "delete", "exists", "type", "dump", "restore",
    "publish",
}

MULTI_KEY_COMMANDS = {
    "mget": "all",  # All args are keys
    "mset": "even",  # Every other arg starting at 0 is a key
    "msetnx": "even",
    "del": "all",
    "delete": "all",
    "unlink": "all",
    "exists": "all",
    "rename": "all",
    "renamenx": "all",
    "rpoplpush": "all",
    "brpoplpush": (0, 1),  # Specific positions
    "lmove": (0, 1),
    "blmove": (0, 1),
    "smove": (0, 1),
    "sdiff": "all",
    "sinter": "all",
    "sunion": "all",
    "sdiffstore": "all",
    "sinterstore": "all",
    "sunionstore": "all",
    "zdiff": "all",
    "zinter": "all",
    "zunion": "all",
    "zdiffstore": "all",
    "zinterstore": "all",
    "zunionstore": "all",
    "copy": (0, 1),
}


class VariableTracker:
    """Tracks variable assignments for key construction tracing."""

    def __init__(self):
        self.variables: dict[str, ast.expr] = {}
        self.string_values: dict[str, str] = {}

    def add_assignment(self, name: str, value: ast.expr):
        """Track a variable assignment."""
        self.variables[name] = value
        # If it's a simple string, store the value
        if isinstance(value, ast.Constant) and isinstance(value.value, str):
            self.string_values[name] = value.value

    def get_value(self, name: str) -> Optional[ast.expr]:
        """Get the AST node for a variable."""
        return self.variables.get(name)

    def has_expression(self, name: str) -> bool:
        """Check if we have the AST expression for a variable."""
        return name in self.variables


class KeyExtractor:
    """Extracts key patterns from AST expressions."""

    def __init__(self, tracker: VariableTracker):
        self.tracker = tracker

    def extract(self, node: ast.expr, location: SourceLocation) -> KeyPattern:
        """Extract a key pattern from an AST expression."""
        components = self._extract_components(node)
        raw = ast.unparse(node) if hasattr(ast, 'unparse') else str(node)
        return KeyPattern(components=components, raw_expression=raw, location=location)

    def _extract_components(self, node: ast.expr, depth: int = 0) -> list[KeyComponent]:
        """Recursively extract key components from an expression."""
        # Prevent infinite recursion
        if depth > 10:
            return [KeyComponent(value="{?}", is_static=False)]

        if isinstance(node, ast.Constant):
            # String literal
            if isinstance(node.value, str):
                return [KeyComponent(value=node.value, is_static=True)]
            return [KeyComponent(value=str(node.value), is_static=True)]

        elif isinstance(node, ast.Name):
            # Variable reference
            var_name = node.id
            # Check if we have a known string value
            if var_name in self.tracker.string_values:
                return [KeyComponent(
                    value=self.tracker.string_values[var_name],
                    is_static=True
                )]
            # Check if we have the AST expression - resolve it
            if self.tracker.has_expression(var_name):
                expr = self.tracker.get_value(var_name)
                # Recursively extract from the expression (e.g., f-string)
                return self._extract_components(expr, depth + 1)
            # Otherwise it's a dynamic variable we can't resolve
            return [KeyComponent(
                value=f"{{{var_name}}}",
                is_static=False,
                variable_name=var_name
            )]

        elif isinstance(node, ast.JoinedStr):
            # f-string
            components = []
            for value in node.values:
                components.extend(self._extract_components(value, depth + 1))
            return components

        elif isinstance(node, ast.FormattedValue):
            # {expr} inside f-string
            return self._extract_formatted_value(node)

        elif isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            # String concatenation
            left = self._extract_components(node.left, depth + 1)
            right = self._extract_components(node.right, depth + 1)
            return left + right

        elif isinstance(node, ast.BinOp) and isinstance(node.op, ast.Mod):
            # % formatting: "user:%s" % user_id
            return self._extract_percent_format(node)

        elif isinstance(node, ast.Call):
            # Could be str.format() or other
            return self._extract_call(node)

        elif isinstance(node, ast.Attribute):
            # e.g., obj.attr - treat as dynamic
            attr_chain = self._get_attribute_chain(node)
            return [KeyComponent(
                value=f"{{{attr_chain}}}",
                is_static=False,
                variable_name=attr_chain.split('.')[0],
                variable_origin=attr_chain
            )]

        elif isinstance(node, ast.Subscript):
            # e.g., data['key'] or data[0]
            base = self._get_subscript_repr(node)
            return [KeyComponent(
                value=f"{{{base}}}",
                is_static=False,
                variable_name=base
            )]

        # Unknown expression type - treat as dynamic
        return [KeyComponent(
            value="{?}",
            is_static=False,
            variable_name=None
        )]

    def _extract_formatted_value(self, node: ast.FormattedValue) -> list[KeyComponent]:
        """Extract from a FormattedValue (f-string interpolation)."""
        inner = node.value

        if isinstance(inner, ast.Name):
            var_name = inner.id
            if var_name in self.tracker.string_values:
                return [KeyComponent(
                    value=self.tracker.string_values[var_name],
                    is_static=True
                )]
            return [KeyComponent(
                value=f"{{{var_name}}}",
                is_static=False,
                variable_name=var_name
            )]

        elif isinstance(inner, ast.Attribute):
            attr_chain = self._get_attribute_chain(inner)
            return [KeyComponent(
                value=f"{{{attr_chain}}}",
                is_static=False,
                variable_name=attr_chain.split('.')[0],
                variable_origin=attr_chain
            )]

        elif isinstance(inner, ast.Subscript):
            base = self._get_subscript_repr(inner)
            return [KeyComponent(
                value=f"{{{base}}}",
                is_static=False,
                variable_name=base
            )]

        elif isinstance(inner, ast.Call):
            # Function call inside f-string
            return [KeyComponent(
                value="{?}",
                is_static=False,
                variable_name=None
            )]

        return [KeyComponent(value="{?}", is_static=False)]

    def _extract_percent_format(self, node: ast.BinOp) -> list[KeyComponent]:
        """Extract from % string formatting."""
        components = []

        if isinstance(node.left, ast.Constant) and isinstance(node.left.value, str):
            template = node.left.value
            # Split by %s, %d, etc.
            import re
            parts = re.split(r'%[sdifr]', template)
            placeholders = re.findall(r'%[sdifr]', template)

            # Get the values being substituted
            if isinstance(node.right, ast.Tuple):
                values = node.right.elts
            else:
                values = [node.right]

            for i, part in enumerate(parts):
                if part:
                    components.append(KeyComponent(value=part, is_static=True))
                if i < len(placeholders) and i < len(values):
                    components.extend(self._extract_components(values[i]))

        return components if components else [KeyComponent(value="{?}", is_static=False)]

    def _extract_call(self, node: ast.Call) -> list[KeyComponent]:
        """Extract from a function call (e.g., str.format())."""
        if isinstance(node.func, ast.Attribute) and node.func.attr == 'format':
            # "template".format(args)
            if isinstance(node.func.value, ast.Constant):
                template = node.func.value.value
                # Simple parsing of {0}, {name}, {} placeholders
                import re
                parts = re.split(r'\{[^}]*\}', template)
                placeholders = re.findall(r'\{([^}]*)\}', template)

                components = []
                for i, part in enumerate(parts):
                    if part:
                        components.append(KeyComponent(value=part, is_static=True))
                    if i < len(placeholders):
                        ph = placeholders[i]
                        # Find the corresponding argument
                        if ph.isdigit() and int(ph) < len(node.args):
                            components.extend(self._extract_components(node.args[int(ph)]))
                        elif ph == '' and i < len(node.args):
                            components.extend(self._extract_components(node.args[i]))
                        elif ph in [kw.arg for kw in node.keywords]:
                            for kw in node.keywords:
                                if kw.arg == ph:
                                    components.extend(self._extract_components(kw.value))
                                    break
                        else:
                            components.append(KeyComponent(
                                value=f"{{{ph or '?'}}}",
                                is_static=False,
                                variable_name=ph or None
                            ))
                return components

        return [KeyComponent(value="{?}", is_static=False)]

    def _get_attribute_chain(self, node: ast.Attribute) -> str:
        """Get dotted attribute chain like 'request.user.id'."""
        parts = []
        current = node
        while isinstance(current, ast.Attribute):
            parts.append(current.attr)
            current = current.value
        if isinstance(current, ast.Name):
            parts.append(current.id)
        return '.'.join(reversed(parts))

    def _get_subscript_repr(self, node: ast.Subscript) -> str:
        """Get string representation of subscript access."""
        if isinstance(node.value, ast.Name):
            base = node.value.id
        else:
            base = "?"

        if isinstance(node.slice, ast.Constant):
            return f"{base}[{node.slice.value!r}]"
        elif isinstance(node.slice, ast.Name):
            return f"{base}[{node.slice.id}]"
        return f"{base}[?]"


class PythonRedisVisitor(ast.NodeVisitor):
    """AST visitor that detects Redis operations."""

    def __init__(self, file_path: str):
        self.file_path = file_path
        self.operations: list[RedisOperation] = []
        self.atomic_contexts: list[AtomicContext] = []
        self.tracker = VariableTracker()
        self.extractor = KeyExtractor(self.tracker)

        # Track Redis client variable names
        self.redis_client_names: set[str] = set()

        # Track current context (transaction/pipeline)
        self.current_context: Optional[AtomicContext] = None
        self.context_stack: list[AtomicContext] = []

    def _make_location(self, node: ast.AST) -> SourceLocation:
        """Create a SourceLocation from an AST node."""
        return SourceLocation(
            file_path=self.file_path,
            line_start=node.lineno,
            line_end=getattr(node, 'end_lineno', node.lineno),
            col_start=node.col_offset,
            col_end=getattr(node, 'end_col_offset', node.col_offset)
        )

    def visit_Import(self, node: ast.Import):
        """Track redis imports."""
        for alias in node.names:
            if 'redis' in alias.name.lower():
                name = alias.asname or alias.name
                self.redis_client_names.add(name)
        self.generic_visit(node)

    def visit_ImportFrom(self, node: ast.ImportFrom):
        """Track redis imports."""
        if node.module and 'redis' in node.module.lower():
            for alias in node.names:
                name = alias.asname or alias.name
                self.redis_client_names.add(name)
        self.generic_visit(node)

    def visit_Assign(self, node: ast.Assign):
        """Track variable assignments."""
        for target in node.targets:
            if isinstance(target, ast.Name):
                self.tracker.add_assignment(target.id, node.value)

                # Check if this is a Redis client instantiation
                if isinstance(node.value, ast.Call):
                    if self._is_redis_constructor(node.value):
                        self.redis_client_names.add(target.id)

        self.generic_visit(node)

    def visit_AnnAssign(self, node: ast.AnnAssign):
        """Track annotated assignments."""
        if isinstance(node.target, ast.Name) and node.value:
            self.tracker.add_assignment(node.target.id, node.value)
        self.generic_visit(node)

    def _is_redis_constructor(self, call: ast.Call) -> bool:
        """Check if a call is a Redis client constructor."""
        if isinstance(call.func, ast.Attribute):
            return call.func.attr in ('Redis', 'StrictRedis', 'RedisCluster')
        elif isinstance(call.func, ast.Name):
            return call.func.id in ('Redis', 'StrictRedis', 'RedisCluster')
        return False

    def visit_Call(self, node: ast.Call):
        """Detect Redis operation calls."""
        self.generic_visit(node)

        if not isinstance(node.func, ast.Attribute):
            return

        method_name = node.func.attr.lower()

        # Check if this is a call on a Redis client
        if not self._is_redis_call(node.func.value):
            return

        location = self._make_location(node)

        # Handle transaction/pipeline context managers
        if method_name == 'pipeline':
            return self._handle_pipeline_start(node, location)
        if method_name == 'multi':
            return self._handle_transaction_start(node, location)
        if method_name == 'execute':
            return self._handle_context_end(node, location)
        if method_name == 'watch':
            return self._handle_watch(node, location)

        # Handle Redis commands
        if method_name in SINGLE_KEY_COMMANDS:
            self._handle_single_key_command(node, method_name, location)
        elif method_name in MULTI_KEY_COMMANDS:
            self._handle_multi_key_command(node, method_name, location)
        elif method_name in ('eval', 'evalsha'):
            self._handle_lua_script(node, method_name, location)

    def _is_redis_call(self, node: ast.expr) -> bool:
        """Check if an expression is likely a Redis client."""
        if isinstance(node, ast.Name):
            name = node.id.lower()
            if name in self.redis_client_names:
                return True
            # Heuristic: common Redis client variable names
            if any(x in name for x in ('redis', 'r', 'client', 'cache', 'conn')):
                return True

        elif isinstance(node, ast.Attribute):
            # e.g., self.redis, app.redis
            if node.attr.lower() in ('redis', 'cache', 'client', 'r'):
                return True

        elif isinstance(node, ast.Call):
            # Chained calls like redis.pipeline().set()
            if isinstance(node.func, ast.Attribute):
                if node.func.attr in ('pipeline', 'multi'):
                    return self._is_redis_call(node.func.value)
            return self._is_redis_call(node.func)

        return False

    def _handle_single_key_command(self, node: ast.Call, command: str, location: SourceLocation):
        """Handle a single-key Redis command."""
        if not node.args:
            return

        key_pattern = self.extractor.extract(node.args[0], location)
        op = RedisOperation(
            command=command.upper(),
            command_type=RedisCommandType.SINGLE_KEY,
            keys=[key_pattern],
            location=location,
            context_id=id(self.current_context) if self.current_context else None
        )

        if self.current_context:
            self.current_context.operations.append(op)
        self.operations.append(op)

    def _handle_multi_key_command(self, node: ast.Call, command: str, location: SourceLocation):
        """Handle a multi-key Redis command."""
        key_spec = MULTI_KEY_COMMANDS[command]
        keys = []

        if key_spec == "all":
            for arg in node.args:
                keys.append(self.extractor.extract(arg, location))
        elif key_spec == "even":
            for i, arg in enumerate(node.args):
                if i % 2 == 0:
                    keys.append(self.extractor.extract(arg, location))
        elif isinstance(key_spec, tuple):
            for idx in key_spec:
                if idx < len(node.args):
                    keys.append(self.extractor.extract(node.args[idx], location))

        if keys:
            op = RedisOperation(
                command=command.upper(),
                command_type=RedisCommandType.MULTI_KEY,
                keys=keys,
                location=location,
                context_id=id(self.current_context) if self.current_context else None
            )

            # Multi-key commands create implicit atomic contexts
            if not self.current_context:
                ctx = AtomicContext(
                    context_type="multi_key_command",
                    operations=[op],
                    location=location
                )
                self.atomic_contexts.append(ctx)

            if self.current_context:
                self.current_context.operations.append(op)
            self.operations.append(op)

    def _handle_lua_script(self, node: ast.Call, command: str, location: SourceLocation):
        """Handle EVAL/EVALSHA commands."""
        # EVAL script numkeys key [key ...] arg [arg ...]
        # EVALSHA sha1 numkeys key [key ...] arg [arg ...]
        keys = []

        if len(node.args) >= 2:
            # Try to determine number of keys
            numkeys_arg = node.args[1]
            if isinstance(numkeys_arg, ast.Constant) and isinstance(numkeys_arg.value, int):
                numkeys = numkeys_arg.value
                for i in range(numkeys):
                    if 2 + i < len(node.args):
                        keys.append(self.extractor.extract(node.args[2 + i], location))

        # Also check for keys keyword argument
        for kw in node.keywords:
            if kw.arg == 'keys' and isinstance(kw.value, (ast.List, ast.Tuple)):
                for elt in kw.value.elts:
                    keys.append(self.extractor.extract(elt, location))

        if keys:
            op = RedisOperation(
                command=command.upper(),
                command_type=RedisCommandType.LUA_SCRIPT,
                keys=keys,
                location=location
            )

            ctx = AtomicContext(
                context_type="lua_script",
                operations=[op],
                location=location
            )
            self.atomic_contexts.append(ctx)
            self.operations.append(op)

    def _handle_pipeline_start(self, node: ast.Call, location: SourceLocation):
        """Handle pipeline() call."""
        ctx = AtomicContext(
            context_type="pipeline",
            location=location
        )
        self.context_stack.append(ctx)
        self.current_context = ctx

    def _handle_transaction_start(self, node: ast.Call, location: SourceLocation):
        """Handle multi() call (start transaction)."""
        if self.current_context:
            self.current_context.context_type = "transaction"

    def _handle_context_end(self, node: ast.Call, location: SourceLocation):
        """Handle execute() call (end transaction/pipeline)."""
        if self.context_stack:
            ctx = self.context_stack.pop()
            if ctx.operations:
                self.atomic_contexts.append(ctx)
            self.current_context = self.context_stack[-1] if self.context_stack else None

    def _handle_watch(self, node: ast.Call, location: SourceLocation):
        """Handle WATCH command."""
        keys = []
        for arg in node.args:
            keys.append(self.extractor.extract(arg, location))

        if self.current_context:
            self.current_context.watch_keys.extend(keys)

        op = RedisOperation(
            command="WATCH",
            command_type=RedisCommandType.WATCH,
            keys=keys,
            location=location
        )
        self.operations.append(op)

    def visit_With(self, node: ast.With):
        """Handle 'with' statements for pipeline context managers."""
        for item in node.items:
            if isinstance(item.context_expr, ast.Call):
                call = item.context_expr
                if isinstance(call.func, ast.Attribute):
                    if call.func.attr == 'pipeline' and self._is_redis_call(call.func.value):
                        location = self._make_location(node)
                        ctx = AtomicContext(
                            context_type="pipeline",
                            location=location
                        )
                        self.context_stack.append(ctx)
                        self.current_context = ctx

                        # Track the pipeline variable name (e.g., 'pipe' in 'with r.pipeline() as pipe:')
                        if item.optional_vars and isinstance(item.optional_vars, ast.Name):
                            self.redis_client_names.add(item.optional_vars.id)

                        # Visit the body
                        for child in node.body:
                            self.visit(child)

                        # End context
                        if self.context_stack:
                            ctx = self.context_stack.pop()
                            if ctx.operations:
                                self.atomic_contexts.append(ctx)
                        self.current_context = self.context_stack[-1] if self.context_stack else None
                        return

        self.generic_visit(node)


def parse_python_file(file_path: Path) -> tuple[list[RedisOperation], list[AtomicContext]]:
    """Parse a Python file and extract Redis operations."""
    with open(file_path, 'r', encoding='utf-8') as f:
        source = f.read()

    try:
        tree = ast.parse(source)
    except SyntaxError as e:
        raise ValueError(f"Syntax error in {file_path}: {e}")

    visitor = PythonRedisVisitor(str(file_path))
    visitor.visit(tree)

    return visitor.operations, visitor.atomic_contexts

"""Co-access analyzer for building key relationship graphs."""

from collections import defaultdict
from pathlib import Path

import networkx as nx

from .models import (
    AnalysisResult,
    AtomicContext,
    CoLocationCluster,
    KeyPattern,
    RedisOperation,
)
from .python_parser import parse_python_file


class CoAccessAnalyzer:
    """Analyzes key co-access patterns and builds relationship graphs."""

    def __init__(self):
        self.graph = nx.Graph()
        self.pattern_to_keys: dict[str, list[KeyPattern]] = defaultdict(list)

    def add_atomic_context(self, context: AtomicContext):
        """Add keys from an atomic context to the relationship graph."""
        keys = context.get_all_keys()
        if len(keys) < 2:
            return

        patterns = [k.to_pattern_string() for k in keys]

        # Add nodes for each pattern
        for i, pattern in enumerate(patterns):
            if pattern not in self.graph:
                self.graph.add_node(pattern, keys=[keys[i]])
            else:
                self.graph.nodes[pattern]['keys'].append(keys[i])
            self.pattern_to_keys[pattern].append(keys[i])

        # Add edges between all patterns in this context
        for i, p1 in enumerate(patterns):
            for j, p2 in enumerate(patterns):
                if i < j:
                    if self.graph.has_edge(p1, p2):
                        # Increment weight
                        self.graph[p1][p2]['weight'] += 1
                        self.graph[p1][p2]['contexts'].append(context)
                    else:
                        self.graph.add_edge(
                            p1, p2,
                            weight=1,
                            contexts=[context],
                            reason=context.context_type
                        )

    def get_clusters(self) -> list[CoLocationCluster]:
        """Extract co-location clusters from the graph."""
        clusters = []

        # Find connected components - these are groups of keys that must be co-located
        for component in nx.connected_components(self.graph):
            if len(component) < 2:
                continue

            key_patterns = []
            source_locations = []
            reasons = set()

            for pattern in component:
                if pattern in self.pattern_to_keys:
                    key_patterns.extend(self.pattern_to_keys[pattern])
                    for key in self.pattern_to_keys[pattern]:
                        source_locations.append(key.location)

                # Collect reasons from edges
                for neighbor in self.graph.neighbors(pattern):
                    if self.graph.has_edge(pattern, neighbor):
                        edge_data = self.graph[pattern][neighbor]
                        reasons.add(edge_data.get('reason', 'co-access'))

            # Deduplicate patterns
            seen_patterns = set()
            unique_patterns = []
            for kp in key_patterns:
                pattern_str = kp.to_pattern_string()
                if pattern_str not in seen_patterns:
                    seen_patterns.add(pattern_str)
                    unique_patterns.append(kp)

            cluster = CoLocationCluster(
                key_patterns=unique_patterns,
                reason=", ".join(reasons),
                source_locations=list(set(str(loc) for loc in source_locations))[:5]  # Limit locations
            )
            # Fix: source_locations should be SourceLocation objects, let's keep first few
            cluster.source_locations = source_locations[:5]
            clusters.append(cluster)

        return clusters

    def get_independent_keys(self) -> list[KeyPattern]:
        """Get keys that are not part of any co-location requirement."""
        independent = []
        for pattern, keys in self.pattern_to_keys.items():
            if pattern not in self.graph or self.graph.degree(pattern) == 0:
                independent.extend(keys)
        return independent


class CodebaseAnalyzer:
    """Main analyzer that scans a codebase for Redis key patterns."""

    def __init__(self, root_path: Path):
        self.root_path = root_path
        self.operations: list[RedisOperation] = []
        self.atomic_contexts: list[AtomicContext] = []
        self.files_scanned = 0

    def scan(self, file_patterns: list[str] = None) -> None:
        """Scan the codebase for Python files with Redis operations."""
        if file_patterns is None:
            file_patterns = ['**/*.py']

        for pattern in file_patterns:
            for file_path in self.root_path.glob(pattern):
                if self._should_skip(file_path):
                    continue

                try:
                    ops, contexts = parse_python_file(file_path)
                    self.operations.extend(ops)
                    self.atomic_contexts.extend(contexts)
                    self.files_scanned += 1
                except (ValueError, UnicodeDecodeError) as e:
                    print(f"Warning: Could not parse {file_path}: {e}")

    def _should_skip(self, path: Path) -> bool:
        """Check if a file should be skipped."""
        skip_dirs = {'venv', '.venv', 'env', '.env', 'node_modules', '__pycache__', '.git', '.tox', 'dist', 'build'}
        return any(part in skip_dirs for part in path.parts)

    def analyze(self) -> AnalysisResult:
        """Run full analysis and return results."""
        co_access = CoAccessAnalyzer()

        # Add all atomic contexts to the co-access analyzer
        for context in self.atomic_contexts:
            co_access.add_atomic_context(context)

        # Also create implicit contexts for operations in the same function
        # (This is a simplification - a more sophisticated version would do
        # actual function-level analysis)

        clusters = co_access.get_clusters()
        all_patterns = self._collect_unique_patterns()

        # Generate recommendations
        from .recommender import HashTagRecommender
        recommender = HashTagRecommender()
        recommendations = recommender.generate_recommendations(clusters)

        # Identify issues
        issues = self._identify_issues(clusters)

        return AnalysisResult(
            files_scanned=self.files_scanned,
            operations=self.operations,
            key_patterns=all_patterns,
            atomic_contexts=self.atomic_contexts,
            co_location_clusters=clusters,
            recommendations=recommendations,
            issues=issues
        )

    def _collect_unique_patterns(self) -> list[KeyPattern]:
        """Collect all unique key patterns."""
        seen = set()
        patterns = []
        for op in self.operations:
            for key in op.keys:
                pattern_str = key.to_pattern_string()
                if pattern_str not in seen:
                    seen.add(pattern_str)
                    patterns.append(key)
        return patterns

    def _identify_issues(self, clusters: list[CoLocationCluster]) -> list[str]:
        """Identify potential issues with key patterns."""
        issues = []

        for cluster in clusters:
            patterns = [kp.to_pattern_string() for kp in cluster.key_patterns]

            # Check if patterns have different variable components
            variables = set()
            for kp in cluster.key_patterns:
                var = kp.get_common_variable()
                if var:
                    variables.add(var)

            if len(variables) > 1:
                issues.append(
                    f"Cluster has multiple different variables ({', '.join(variables)}), "
                    f"which may cause slot distribution issues. "
                    f"Patterns: {', '.join(patterns[:3])}"
                )

            # Check if any pattern lacks a clear dynamic component
            for kp in cluster.key_patterns:
                if not kp.get_dynamic_components():
                    issues.append(
                        f"Pattern '{kp.to_pattern_string()}' is fully static - "
                        f"all keys will map to the same slot"
                    )

        return issues

"""Hash tag recommendation engine."""

import re
from collections import Counter

from .models import CoLocationCluster, HashTagRecommendation, KeyPattern


class HashTagRecommender:
    """Generates hash tag recommendations for co-location clusters."""

    def generate_recommendations(
        self, clusters: list[CoLocationCluster]
    ) -> list[HashTagRecommendation]:
        """Generate hash tag recommendations for all clusters."""
        recommendations = []

        for cluster in clusters:
            rec = self._recommend_for_cluster(cluster)
            if rec:
                recommendations.append(rec)

        return recommendations

    def _recommend_for_cluster(
        self, cluster: CoLocationCluster
    ) -> HashTagRecommendation | None:
        """Generate recommendation for a single cluster."""
        if len(cluster.key_patterns) < 2:
            return None

        # Find the common variable that should be the hash tag
        common_var = self._find_common_variable(cluster.key_patterns)

        if not common_var:
            return HashTagRecommendation(
                cluster=cluster,
                recommended_tag="<manual review needed>",
                old_patterns=[kp.to_pattern_string() for kp in cluster.key_patterns],
                new_patterns=[],
                rationale="Could not identify a common variable component across patterns. Manual review required."
            )

        # Generate new patterns with hash tags
        old_patterns = []
        new_patterns = []

        for kp in cluster.key_patterns:
            old_pattern = kp.to_pattern_string()
            old_patterns.append(old_pattern)
            new_pattern = self._apply_hash_tag(kp, common_var)
            new_patterns.append(new_pattern)

        # Check if patterns already have correct hash tags
        already_correct = all(
            self._has_correct_hash_tag(old, common_var)
            for old in old_patterns
        )

        if already_correct:
            rationale = f"Patterns already use '{{{common_var}}}' as the hash tag - no changes needed."
        else:
            rationale = (
                f"Use '{{{common_var}}}' as the hash tag to ensure co-location. "
                f"All keys with the same {common_var} value will map to the same slot."
            )

        return HashTagRecommendation(
            cluster=cluster,
            recommended_tag=common_var,
            old_patterns=old_patterns,
            new_patterns=new_patterns if not already_correct else old_patterns,
            rationale=rationale
        )

    def _find_common_variable(self, patterns: list[KeyPattern]) -> str | None:
        """Find the most common variable across patterns."""
        variable_counts = Counter()

        for pattern in patterns:
            for component in pattern.components:
                if not component.is_static and component.variable_name:
                    variable_counts[component.variable_name] += 1

        if not variable_counts:
            return None

        # Return the most common variable that appears in most patterns
        most_common = variable_counts.most_common()

        # Prefer variables that appear in all patterns
        num_patterns = len(patterns)
        for var, count in most_common:
            if count >= num_patterns:
                return var

        # Otherwise return the most common one
        return most_common[0][0]

    def _apply_hash_tag(self, pattern: KeyPattern, variable: str) -> str:
        """Generate a new pattern string with hash tag applied."""
        result = []
        hash_tag_added = False

        for component in pattern.components:
            if component.is_static:
                result.append(component.value)
            elif component.variable_name == variable and not hash_tag_added:
                # This is the component to use as hash tag
                result.append(f"{{{{{component.variable_name}}}}}")  # Double braces for literal {var}
                hash_tag_added = True
            else:
                result.append(f"{{{component.variable_name or '?'}}}")

        # If variable wasn't found in components, we need a different strategy
        if not hash_tag_added:
            # Prepend the hash tag
            return f"{{{{{variable}}}}}:" + "".join(result)

        return "".join(result)

    def _has_correct_hash_tag(self, pattern: str, variable: str) -> bool:
        """Check if a pattern already has the correct hash tag format."""
        # Look for {variable} at the start of the pattern or as a component
        # In key format, hash tags are literal { }, so we're looking for patterns like:
        # {user_id}:profile or user:{user_id}:profile where {user_id} is the hash tag part

        # For our internal representation, dynamic parts are shown as {var}
        # A "correct" hash tag means the variable is the first dynamic component
        # and ideally positioned to be used as a hash tag

        # This is a simplification - in real keys, the hash tag is determined by
        # the first { } pair in the actual key string
        var_pattern = f"{{{variable}}}"
        return var_pattern in pattern


class MigrationGenerator:
    """Generates migration scripts for key renaming."""

    def generate_script(
        self,
        recommendations: list[HashTagRecommendation],
        output_format: str = "python"
    ) -> str:
        """Generate a migration script."""
        if output_format == "python":
            return self._generate_python_script(recommendations)
        else:
            raise ValueError(f"Unknown output format: {output_format}")

    def _generate_python_script(
        self, recommendations: list[HashTagRecommendation]
    ) -> str:
        """Generate a Python migration script."""
        lines = [
            '"""',
            'Redis Key Migration Script',
            'Generated by redis-cluster-key-analyzer',
            '',
            'This script renames keys to use hash tags for Redis Cluster compatibility.',
            'Review carefully before running in production!',
            '"""',
            '',
            'import redis',
            'from typing import Iterator',
            '',
            '',
            'def migrate_keys(r: redis.Redis, dry_run: bool = True) -> Iterator[tuple[str, str]]:',
            '    """',
            '    Migrate keys to new hash-tagged format.',
            '    ',
            '    Args:',
            '        r: Redis client connection',
            '        dry_run: If True, only print what would be done',
            '    ',
            '    Yields:',
            '        Tuples of (old_key, new_key) for each migrated key',
            '    """',
        ]

        for rec in recommendations:
            if rec.recommended_tag == "<manual review needed>":
                continue

            for old, new in zip(rec.old_patterns, rec.new_patterns):
                if old == new:
                    continue

                # Generate migration code for this pattern
                lines.extend(self._generate_pattern_migration(old, new, rec.recommended_tag))

        lines.extend([
            '',
            '',
            'if __name__ == "__main__":',
            '    import argparse',
            '    parser = argparse.ArgumentParser(description="Migrate Redis keys for cluster compatibility")',
            '    parser.add_argument("--host", default="localhost", help="Redis host")',
            '    parser.add_argument("--port", type=int, default=6379, help="Redis port")',
            '    parser.add_argument("--execute", action="store_true", help="Actually perform migration (default is dry-run)")',
            '    args = parser.parse_args()',
            '    ',
            '    r = redis.Redis(host=args.host, port=args.port, decode_responses=True)',
            '    ',
            '    for old_key, new_key in migrate_keys(r, dry_run=not args.execute):',
            '        action = "Renamed" if args.execute else "Would rename"',
            '        print(f"{action}: {old_key} -> {new_key}")',
        ])

        return '\n'.join(lines)

    def _generate_pattern_migration(
        self, old_pattern: str, new_pattern: str, variable: str
    ) -> list[str]:
        """Generate migration code for a single pattern."""
        # Convert pattern to Redis SCAN match pattern
        scan_pattern = self._pattern_to_scan_match(old_pattern)

        # Generate extraction and transformation code
        lines = [
            f'    # Migrate: {old_pattern} -> {new_pattern}',
            f'    cursor = 0',
            f'    while True:',
            f'        cursor, keys = r.scan(cursor, match="{scan_pattern}")',
            f'        for old_key in keys:',
        ]

        # Add key transformation logic
        transform = self._generate_transform(old_pattern, new_pattern, variable)
        lines.extend([f'            {line}' for line in transform])

        lines.extend([
            f'            if dry_run:',
            f'                yield (old_key, new_key)',
            f'            else:',
            f'                r.rename(old_key, new_key)',
            f'                yield (old_key, new_key)',
            f'        if cursor == 0:',
            f'            break',
            '',
        ])

        return lines

    def _pattern_to_scan_match(self, pattern: str) -> str:
        """Convert a key pattern to a Redis SCAN match pattern."""
        # Replace {variable} placeholders with *
        return re.sub(r'\{[^}]+\}', '*', pattern)

    def _generate_transform(
        self, old_pattern: str, new_pattern: str, variable: str
    ) -> list[str]:
        """Generate code to transform old key to new key."""
        # This is a simplified implementation
        # A more robust version would parse the patterns and generate
        # proper extraction/substitution code

        lines = []

        # Find the position of the variable in the old pattern
        old_parts = re.split(r'(\{[^}]+\})', old_pattern)
        var_index = -1
        static_parts_before = []

        for i, part in enumerate(old_parts):
            if part == f'{{{variable}}}':
                var_index = i
                break
            elif part and not part.startswith('{'):
                static_parts_before.append(part)

        if var_index >= 0:
            # We can extract the variable from the old key
            prefix = ''.join(static_parts_before)
            if prefix:
                lines.append(f'# Extract {variable} from old key')
                lines.append(f'parts = old_key.split(":")')

                # Calculate which part contains the variable
                prefix_colons = prefix.count(':')
                lines.append(f'{variable} = parts[{prefix_colons}]')
            else:
                lines.append(f'{variable} = old_key.split(":")[0]')

            # Generate new key
            new_key_expr = self._pattern_to_fstring(new_pattern)
            lines.append(f'new_key = {new_key_expr}')
        else:
            # Fallback: just note that manual transformation is needed
            lines.append('# Manual transformation needed')
            lines.append('new_key = old_key  # TODO: implement transformation')

        return lines

    def _pattern_to_fstring(self, pattern: str) -> str:
        """Convert a pattern to a Python f-string."""
        # Replace {var} with {var} in f-string
        # But {{var}} (hash tags) should become {{var}} in f-string (escaped braces)
        result = pattern

        # First, handle hash tags (double braces)
        result = re.sub(r'\{\{(\w+)\}\}', r'{{\1}}', result)

        # Then handle regular variables - they're already in {var} format
        # which is correct for f-strings

        return f'f"{result}"'

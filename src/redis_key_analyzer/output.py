"""Output formatters for analysis results."""

import json
from typing import Any

import yaml

from .models import AnalysisResult, HashTagRecommendation


class OutputFormatter:
    """Base class for output formatters."""

    def format(self, result: AnalysisResult) -> str:
        raise NotImplementedError


class TextFormatter(OutputFormatter):
    """Human-readable text output."""

    def format(self, result: AnalysisResult) -> str:
        lines = [
            "Redis Cluster Key Analysis Report",
            "=" * 35,
            "",
            f"Scanned: {result.files_scanned} files",
            f"Redis operations found: {len(result.operations)}",
            f"Unique key patterns: {len(result.key_patterns)}",
            f"Co-location clusters: {len(result.co_location_clusters)}",
            "",
        ]

        # Issues
        if result.issues:
            lines.append("⚠️  ISSUES DETECTED:")
            lines.append("")
            for i, issue in enumerate(result.issues, 1):
                lines.append(f"  {i}. {issue}")
            lines.append("")

        # Co-location clusters
        if result.co_location_clusters:
            lines.append("📦 CO-LOCATION CLUSTERS:")
            lines.append("")

            for i, cluster in enumerate(result.co_location_clusters, 1):
                lines.append(f"  Cluster {i} (must co-locate):")
                for pattern in cluster.key_patterns:
                    lines.append(f"    - {pattern.to_pattern_string()}")
                lines.append(f"    Reason: {cluster.reason}")
                if cluster.source_locations:
                    loc = cluster.source_locations[0]
                    lines.append(f"    Location: {loc}")
                if cluster.common_variable:
                    lines.append(f"    Common variable: {cluster.common_variable}")
                lines.append("")

        # Recommendations
        if result.recommendations:
            lines.append("💡 RECOMMENDATIONS:")
            lines.append("")

            for rec in result.recommendations:
                lines.append(f"  Hash tag: {{{rec.recommended_tag}}}")
                lines.append(f"  {rec.rationale}")
                lines.append("")

                if rec.old_patterns != rec.new_patterns:
                    lines.append("  Suggested changes:")
                    for old, new in zip(rec.old_patterns, rec.new_patterns):
                        if old != new:
                            lines.append(f"    {old} → {new}")
                    lines.append("")

        # Summary of all key patterns
        lines.append("📋 ALL KEY PATTERNS:")
        lines.append("")

        for pattern in result.key_patterns:
            dynamic = pattern.get_dynamic_components()
            if dynamic:
                vars_str = ", ".join(c.variable_name or "?" for c in dynamic)
                lines.append(f"  - {pattern.to_pattern_string()} (vars: {vars_str})")
            else:
                lines.append(f"  - {pattern.to_pattern_string()} (static)")

        return "\n".join(lines)


class YamlFormatter(OutputFormatter):
    """YAML output for machine consumption."""

    def format(self, result: AnalysisResult) -> str:
        data = self._to_dict(result)
        return yaml.dump(data, default_flow_style=False, sort_keys=False)

    def _to_dict(self, result: AnalysisResult) -> dict[str, Any]:
        return {
            "summary": {
                "files_scanned": result.files_scanned,
                "operations_found": len(result.operations),
                "unique_patterns": len(result.key_patterns),
                "co_location_clusters": len(result.co_location_clusters),
            },
            "issues": result.issues,
            "clusters": [
                {
                    "patterns": [kp.to_pattern_string() for kp in c.key_patterns],
                    "reason": c.reason,
                    "common_variable": c.common_variable,
                    "locations": [str(loc) for loc in c.source_locations],
                }
                for c in result.co_location_clusters
            ],
            "recommendations": [
                {
                    "hash_tag": rec.recommended_tag,
                    "old_patterns": rec.old_patterns,
                    "new_patterns": rec.new_patterns,
                    "rationale": rec.rationale,
                }
                for rec in result.recommendations
            ],
            "key_patterns": [
                {
                    "pattern": kp.to_pattern_string(),
                    "location": str(kp.location),
                    "variables": [
                        {
                            "name": c.variable_name,
                            "origin": c.variable_origin,
                        }
                        for c in kp.get_dynamic_components()
                    ],
                }
                for kp in result.key_patterns
            ],
        }


class JsonFormatter(OutputFormatter):
    """JSON output for machine consumption."""

    def format(self, result: AnalysisResult) -> str:
        data = YamlFormatter()._to_dict(result)
        return json.dumps(data, indent=2)


def get_formatter(format_type: str) -> OutputFormatter:
    """Get a formatter by type name."""
    formatters = {
        "text": TextFormatter,
        "yaml": YamlFormatter,
        "json": JsonFormatter,
    }

    if format_type not in formatters:
        raise ValueError(f"Unknown format: {format_type}. Available: {list(formatters.keys())}")

    return formatters[format_type]()

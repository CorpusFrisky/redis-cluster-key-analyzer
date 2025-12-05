# Redis Cluster Key Analyzer

## Project Overview

An AI-powered static analysis tool that scans application codebases to understand Redis key usage patterns and recommend optimal hash tag schemes for Redis Cluster deployments.

### The Problem

Redis Cluster partitions data across 16,384 hash slots. Multi-key operations (transactions, pipelines, `MGET`/`MSET`, Lua scripts) require all involved keys to reside in the same slot. This is achieved through **hash tags** — the substring between `{` and `}` in a key name is used for slot calculation.

The challenge: determining which keys need to be co-located requires understanding application-level access patterns. This knowledge lives in the codebase, not in Redis itself. Currently, developers must manually audit their code and design key schemas by hand — a tedious, error-prone process.

### The Solution

Build a tool that:
1. Scans application source code for all Redis operations
2. Traces how keys are constructed from variables, constants, and parameters
3. Identifies which keys are accessed together in atomic operations
4. Builds a relationship graph of key co-access patterns
5. Recommends hash tag schemes that satisfy cluster constraints
6. Optionally generates migration scripts for existing keys

---

## Technical Approach

### Phase 1: Redis Operation Detection

Scan source files for Redis client library calls. Support multiple languages:

**Target Libraries:**
| Language | Libraries |
|----------|-----------|
| Python | `redis-py`, `aioredis` |
| Node.js | `ioredis`, `node-redis` |
| Java | `Jedis`, `Lettuce`, `Spring Data Redis` |
| Go | `go-redis` |
| Ruby | `redis-rb` |

**Operations to Detect:**
- Single-key: `GET`, `SET`, `INCR`, `HGET`, `HSET`, `LPUSH`, etc.
- Multi-key: `MGET`, `MSET`, `RPOPLPUSH`, `SMOVE`, `RENAME`, etc.
- Transactions: `MULTI`/`EXEC` blocks, `WATCH` commands
- Pipelines: Batched command sequences
- Lua scripts: `EVAL`/`EVALSHA` with `KEYS` array
- Pub/Sub: `PUBLISH`, `SUBSCRIBE` (channel names)

### Phase 2: Key Construction Tracing

For each detected Redis operation, trace backward to understand how the key string is built:

```python
# Example: Trace this key construction
user_id = request.user.id
profile_key = f"user:{user_id}:profile"
session_key = f"user:{user_id}:session"

redis.get(profile_key)
redis.get(session_key)
```

**Output:**
```
Key Pattern: user:{user_id}:profile
Key Pattern: user:{user_id}:session
Variable Component: user_id (from request.user.id)
```

**Techniques:**
- AST parsing for string interpolation/concatenation
- Data flow analysis to track variable origins
- Pattern extraction (identify static vs. dynamic components)

### Phase 3: Co-Access Analysis

Identify keys that must be co-located:

**Atomic Operation Contexts:**
- Keys within `MULTI`/`EXEC` blocks
- Keys in the same pipeline
- Keys passed to multi-key commands (`MGET`, `MSET`, etc.)
- Keys in `KEYS` array of Lua scripts
- Keys used with `WATCH` before a transaction

**Function-Level Analysis:**
- Keys accessed in the same function may indicate logical grouping
- Weight co-access by proximity and frequency

**Output: Relationship Graph**
```
Cluster 1 (must co-locate):
  - user:{id}:profile
  - user:{id}:session
  - user:{id}:preferences
  Reason: Used together in MULTI/EXEC block (auth.py:45-52)

Cluster 2 (must co-locate):
  - order:{order_id}
  - order:{order_id}:items
  Reason: Used in pipeline (checkout.py:112-118)

Cluster 3 (independent):
  - rate_limit:{ip}
  Reason: No multi-key operations detected
```

### Phase 4: Hash Tag Recommendation

Generate hash tag schemes that satisfy co-location requirements:

**Input:** Relationship clusters from Phase 3

**Algorithm:**
1. For each cluster, identify the common variable component
2. Propose hash tag placement: `{variable}:rest:of:key`
3. Validate no conflicts between clusters
4. Optimize for even slot distribution where possible

**Output:**
```yaml
recommended_schema:
  user_keys:
    pattern: "{user_id}:user:*"
    examples:
      - "{123}:user:profile"
      - "{123}:user:session"
    rationale: "Co-located for atomic profile updates"
  
  order_keys:
    pattern: "{order_id}:order:*"
    examples:
      - "{456}:order:data"
      - "{456}:order:items"
    rationale: "Co-located for transactional order processing"

migration_required:
  - old: "user:123:profile" -> new: "{123}:user:profile"
  - old: "user:123:session" -> new: "{123}:user:session"
```

### Phase 5: Migration Script Generation (Optional)

Generate scripts to rename existing keys:

```python
# Generated migration script
import redis

def migrate_keys(r: redis.Redis):
    cursor = 0
    while True:
        cursor, keys = r.scan(cursor, match="user:*:profile")
        for old_key in keys:
            # Extract user_id from old key
            parts = old_key.decode().split(":")
            user_id = parts[1]
            new_key = f"{{{user_id}}}:user:profile"
            
            # RENAME (or COPY + DEL for safety)
            r.rename(old_key, new_key)
        
        if cursor == 0:
            break
```

---

## Implementation Suggestions

### Language Choice
Python is recommended for the analyzer itself:
- Rich AST parsing libraries (`ast` for Python, `tree-sitter` for multi-language)
- Good Redis client for testing
- Easy to integrate with LLMs for the AI-assisted analysis

### Architecture

```
┌─────────────────────────────────────────────────────────┐
│                    CLI Interface                         │
│         analyze <path> [--language] [--output]          │
└─────────────────────────────────────────────────────────┘
                            │
                            ▼
┌─────────────────────────────────────────────────────────┐
│                   Language Parsers                       │
│  ┌─────────┐  ┌─────────┐  ┌─────────┐  ┌─────────┐    │
│  │ Python  │  │  Node   │  │  Java   │  │   Go    │    │
│  │ Parser  │  │ Parser  │  │ Parser  │  │ Parser  │    │
│  └─────────┘  └─────────┘  └─────────┘  └─────────┘    │
└─────────────────────────────────────────────────────────┘
                            │
                            ▼
┌─────────────────────────────────────────────────────────┐
│              Redis Operation Extractor                   │
│  • Identify Redis client calls                          │
│  • Extract key expressions                              │
│  • Detect transaction/pipeline boundaries               │
└─────────────────────────────────────────────────────────┘
                            │
                            ▼
┌─────────────────────────────────────────────────────────┐
│               Key Pattern Analyzer                       │
│  • Trace key string construction                        │
│  • Extract static/dynamic components                    │
│  • Normalize to patterns                                │
└─────────────────────────────────────────────────────────┘
                            │
                            ▼
┌─────────────────────────────────────────────────────────┐
│             Co-Access Graph Builder                      │
│  • Build key relationship graph                         │
│  • Identify co-location requirements                    │
│  • Cluster related keys                                 │
└─────────────────────────────────────────────────────────┘
                            │
                            ▼
┌─────────────────────────────────────────────────────────┐
│            Hash Tag Recommender                          │
│  • Generate hash tag schemes                            │
│  • Validate constraints                                 │
│  • Produce migration plan                               │
└─────────────────────────────────────────────────────────┘
                            │
                            ▼
┌─────────────────────────────────────────────────────────┐
│               Output Generator                           │
│  • Human-readable report                                │
│  • JSON/YAML schema file                                │
│  • Migration scripts                                    │
└─────────────────────────────────────────────────────────┘
```

### Key Libraries

**Multi-language parsing:**
- `tree-sitter` — Fast, multi-language AST parsing
- Language-specific bindings: `tree-sitter-python`, `tree-sitter-javascript`, etc.

**Python-specific:**
- `ast` — Built-in Python AST module
- `astroid` — Enhanced AST with type inference (used by pylint)

**Graph analysis:**
- `networkx` — For building and analyzing the key relationship graph

**Output:**
- `pyyaml` — YAML output for schema recommendations
- `jinja2` — Template-based migration script generation

---

## Example Usage

```bash
# Analyze a Python project
redis-key-analyzer ./myapp --language python --output report.yaml

# Analyze with migration script generation
redis-key-analyzer ./myapp --generate-migration --output-dir ./migration

# Analyze specific files
redis-key-analyzer ./myapp/services/*.py --verbose
```

**Sample Output:**
```
Redis Cluster Key Analysis Report
=================================

Scanned: 47 files
Redis operations found: 234
Unique key patterns: 18
Co-location clusters: 5

⚠️  ISSUES DETECTED:

1. Transaction in auth/session.py:45-52 uses keys that would span slots:
   - user:{id}:profile
   - user:{id}:session
   
   RECOMMENDATION: Use hash tags
   - {user:{id}}:profile  →  user:{id}:profile  (no change needed, id is consistent)
   - Actually OK! Keys already share the same variable component.

2. MGET in cache/batch.py:78 mixes unrelated keys:
   - product:{pid}
   - inventory:{pid}
   
   RECOMMENDATION: Refactor to separate calls, or use hash tag:
   - {pid}:product
   - {pid}:inventory

✓ VALID PATTERNS (no changes needed):
   - rate_limit:{ip} — single-key operations only
   - cache:{hash} — single-key operations only

Full report written to: report.yaml
```

---

## Future Enhancements

1. **IDE Integration** — VS Code extension showing real-time warnings
2. **CI/CD Hook** — Fail builds if new code violates cluster constraints  
3. **Runtime Validation** — Middleware that catches cross-slot operations in dev
4. **LLM-Assisted Refactoring** — Use AI to suggest code changes, not just key changes
5. **Cross-Repository Analysis** — For microservices sharing a Redis cluster

---

## References

- [Redis Cluster Specification](https://redis.io/docs/latest/operate/oss_and_stack/reference/cluster-spec/)
- [Redis Cluster Tutorial](https://redis.io/docs/latest/operate/oss_and_stack/management/scaling/)
- [Hash Tags Documentation](https://redis.io/docs/latest/operate/oss_and_stack/reference/cluster-spec/#hash-tags)
- [tree-sitter](https://tree-sitter.github.io/tree-sitter/)

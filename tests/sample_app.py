"""Sample application code for testing the analyzer."""

import redis

# Create Redis client
r = redis.Redis(host='localhost', port=6379, db=0)


def get_user_profile(user_id: str) -> dict:
    """Get user profile - single key access."""
    profile_key = f"user:{user_id}:profile"
    return r.hgetall(profile_key)


def update_user_session(user_id: str, session_data: dict) -> None:
    """Update user session with transaction."""
    profile_key = f"user:{user_id}:profile"
    session_key = f"user:{user_id}:session"
    prefs_key = f"user:{user_id}:preferences"

    # These keys should be co-located for the transaction
    with r.pipeline() as pipe:
        pipe.hset(profile_key, mapping={"last_active": "now"})
        pipe.set(session_key, str(session_data))
        pipe.hgetall(prefs_key)
        pipe.execute()


def get_order_details(order_id: str) -> dict:
    """Get order with items - multi-key operation."""
    order_key = f"order:{order_id}"
    items_key = f"order:{order_id}:items"

    # MGET requires keys to be in same slot
    data = r.mget(order_key, items_key)
    return {"order": data[0], "items": data[1]}


def process_cart(user_id: str, cart_id: str) -> None:
    """Process cart - mixing different ID types."""
    cart_key = f"cart:{cart_id}"
    user_cart_key = f"user:{user_id}:cart"

    # This is problematic - different variables!
    with r.pipeline() as pipe:
        pipe.get(cart_key)
        pipe.get(user_cart_key)
        pipe.execute()


def check_rate_limit(ip_address: str) -> bool:
    """Check rate limit - independent key."""
    key = f"rate_limit:{ip_address}"
    count = r.incr(key)
    if count == 1:
        r.expire(key, 60)
    return count <= 100


def batch_get_products(product_ids: list[str]) -> list:
    """Batch get products - variable number of keys."""
    keys = [f"product:{pid}" for pid in product_ids]
    return r.mget(*keys)


def transfer_between_accounts(from_id: str, to_id: str, amount: int) -> None:
    """Transfer between accounts using Lua script."""
    script = """
    local from_balance = redis.call('GET', KEYS[1])
    local to_balance = redis.call('GET', KEYS[2])
    if tonumber(from_balance) >= tonumber(ARGV[1]) then
        redis.call('DECRBY', KEYS[1], ARGV[1])
        redis.call('INCRBY', KEYS[2], ARGV[1])
        return 1
    end
    return 0
    """
    from_key = f"account:{from_id}:balance"
    to_key = f"account:{to_id}:balance"

    # Lua script with two keys - need co-location
    r.eval(script, 2, from_key, to_key, amount)


def watch_and_update(key: str) -> None:
    """Optimistic locking with WATCH."""
    r.watch(key)
    value = r.get(key)
    with r.pipeline() as pipe:
        pipe.multi()
        pipe.set(key, int(value or 0) + 1)
        pipe.execute()

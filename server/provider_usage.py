"""Normalize provider counters and retain coverage when combining model calls."""

USAGE_FIELDS = ("input_tokens", "cached_input_tokens", "cache_creation_input_tokens", "output_tokens", "total_tokens")


def token_count(*values):
    return next((value for value in values if type(value) is int and value >= 0), None)


def normalize_usage(raw, *, anthropic=False):
    usage = raw if isinstance(raw, dict) else {}
    if anthropic:
        uncached = token_count(usage.get("input_tokens"))
        read = token_count(usage.get("cache_read_input_tokens"))
        write = token_count(usage.get("cache_creation_input_tokens"))
        total_input = None if uncached is None else uncached + (read or 0) + (write or 0)
        output = token_count(usage.get("output_tokens"))
    else:
        prompt = usage.get("prompt_tokens_details")
        prompt = prompt if isinstance(prompt, dict) else {}
        inputs = usage.get("input_tokens_details")
        inputs = inputs if isinstance(inputs, dict) else {}
        total_input = token_count(usage.get("prompt_tokens"), usage.get("input_tokens"))
        read = token_count(prompt.get("cached_tokens"), inputs.get("cached_tokens"),
                           usage.get("prompt_cache_hit_tokens"), usage.get("cache_read_input_tokens"))
        write = token_count(prompt.get("cache_creation_tokens"), prompt.get("cache_write_tokens"),
                            inputs.get("cache_creation_tokens"), inputs.get("cache_write_tokens"),
                            usage.get("prompt_cache_creation_tokens"), usage.get("cache_creation_input_tokens"))
        output = token_count(usage.get("completion_tokens"), usage.get("output_tokens"))
    total = token_count(usage.get("total_tokens"))
    if total is None and total_input is not None and output is not None:
        total = total_input + output
    return dict(zip(USAGE_FIELDS, (total_input, read, write, output, total)))


def normalize_codex_usage(usage):
    return normalize_usage({
        "input_tokens": token_count(usage.get("inputTokens"), usage.get("input_tokens")),
        "cache_read_input_tokens": token_count(usage.get("cachedInputTokens"), usage.get("cached_input_tokens")),
        "output_tokens": token_count(usage.get("outputTokens"), usage.get("output_tokens")),
        "total_tokens": token_count(usage.get("totalTokens"), usage.get("total_tokens")),
    })


def accumulate_usage(calls):
    totals = {"requests": len(calls), "reported": {}, "reported_tokens": {}}
    for field in USAGE_FIELDS:
        counts = [value for call in calls if (value := token_count(call.get(field))) is not None]
        totals["reported"][field] = len(counts)
        totals["reported_tokens"][field] = sum(counts) if counts else None
        totals[field] = sum(counts) if counts and len(counts) == len(calls) else None
    return totals


def merge_usage_event(usage, update):
    for field, value in update.items():
        if isinstance(value, dict):
            previous = usage.get(field)
            usage[field] = {**(previous if isinstance(previous, dict) else {}), **value}
        elif value is not None:
            usage[field] = value


def reasoning_token_count(raw, *, codex=False):
    usage = raw if isinstance(raw, dict) else {}
    if codex:
        return token_count(usage.get("reasoningOutputTokens"), usage.get("reasoning_output_tokens"))
    completion = usage.get("completion_tokens_details")
    output = usage.get("output_tokens_details")
    return token_count(
        completion.get("reasoning_tokens") if isinstance(completion, dict) else None,
        output.get("reasoning_tokens") if isinstance(output, dict) else None,
        usage.get("reasoning_tokens"), usage.get("reasoning_output_tokens"),
    )

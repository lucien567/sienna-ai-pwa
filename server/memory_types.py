"""Shared rock-layer record schema. Legacy rows retain unknown mood rather than inventing one."""
import math

MOODS = ("warm", "sweet", "calm", "flutter", "fire", "hope", "joy", "yearn",
         "fresh", "rain", "night", "weary", "stuffy", "grit", "jolt", "ache",
         "awkward", "sour", "anger", "grieve")
MEMORY_TYPES = ("memory", "feel", "dream", "knowledge")
TYPE_FIELDS = ("memory_type", "mood", "intensity", "weight", "pinned", "title",
               "surface_count", "last_surfaced_at")

def validate_memory_metadata(value, *, legacy=False):
    category = value.get("memory_type", "memory")
    if category not in MEMORY_TYPES:
        raise ValueError("记忆分类无效")
    mood, intensity, weight, pinned, title = (value.get(k) for k in ("mood", "intensity", "weight", "pinned", "title"))
    if category in ("memory", "feel"):
        if mood not in MOODS and not (legacy and mood is None):
            raise ValueError("情绪必须从固定20项中选择")
    elif mood is not None:
        raise ValueError("梦境和知识不使用情绪字段")
    if category == "feel":
        if type(intensity) not in (int, float) or not math.isfinite(intensity):
            raise ValueError("感受需要有效情绪强度")
    elif intensity is not None:
        raise ValueError("仅感受使用情绪强度")
    if category == "memory":
        if weight is not None and (type(weight) not in (int, float) or not math.isfinite(weight) or not 0 <= weight <= 1):
            raise ValueError("记忆权重须在0到1之间")
        if pinned is not None and type(pinned) not in (bool, int):
            raise ValueError("置顶状态无效")
        if pinned not in (None, 0, 1):
            raise ValueError("置顶状态无效")
    elif weight is not None or pinned is not None:
        raise ValueError("仅经历使用权重和置顶")
    if category in ("dream", "knowledge"):
        if not isinstance(title, str) or not title.strip():
            raise ValueError("梦境和知识需要标题")
    elif title is not None:
        raise ValueError("该分类不使用标题")
    count = value.get("surface_count", 0)
    last = value.get("last_surfaced_at")
    if type(count) is not int or count < 0 or (last is not None and not isinstance(last, str)):
        raise ValueError("浮现记录无效")
    return dict(memory_type=category, mood=mood, intensity=intensity, weight=weight,
                pinned=None if pinned is None else bool(pinned), title=title,
                surface_count=count, last_surfaced_at=last)

"""Local studio composites without modifying the photographed subject."""

from collections import Counter, defaultdict, deque
from functools import lru_cache

from PIL import Image, ImageFilter, ImageOps

NEUTRAL = "#f2f0ec"
TOP = (247, 245, 242)
BOTTOM = (235, 231, 224)
SHADOW = "#2a2622"


def _distance(a: tuple[int, int, int], b: tuple[int, int, int]) -> int:
    r, g, b_delta = (a[0] - b[0], a[1] - b[1], a[2] - b[2])
    return 2 * r * r + 4 * g * g + b_delta * b_delta


def _neighbours(i: int, width: int, end: int):
    x = i % width
    if x:
        yield i - 1
    if x < width - 1:
        yield i + 1
    if i >= width:
        yield i - width
    if i + width < end:
        yield i + width


def _infer_mask(rgb: Image.Image) -> Image.Image | None:
    work = rgb.copy()
    work.thumbnail((320, 320))
    width, height = work.size
    if min(work.size) < 8:
        return None
    pixels = list(work.get_flattened_data())
    end = len(pixels)
    edge = [*range(width), *range(end - width, end)]
    for row in range(1, height - 1):
        edge.extend((row * width, row * width + width - 1))
    strip = max(1, min(work.size) // 50)
    samples = []
    buckets = Counter()
    bucket_edges = defaultdict(set)
    for y in range(0, height, strip):
        for x in range(0, width, strip):
            distances = (y, height - 1 - y, x, width - 1 - x)
            sides = [side for side, distance in enumerate(distances) if distance < 2 * strip]
            if not sides:
                continue
            colour = pixels[y * width + x]
            key = tuple(channel // 24 for channel in colour)
            samples.append(colour)
            buckets[key] += 1
            bucket_edges[key].update(sides)
    common = buckets.most_common()
    common = [(key, count) for key, count in common if len(bucket_edges[key]) >= 2][:8] or common[:1]
    prototypes = [tuple(24 * level + 12 for level in key) for key, count in common if count * 12 >= common[0][1]]

    @lru_cache(maxsize=8192)
    def background_distance(colour):
        return min(_distance(colour, prototype) for prototype in prototypes)

    spread = sorted(map(background_distance, samples))
    close = min(7 * 26**2, max(7 * 18**2, spread[len(spread) * 3 // 4]))
    mask = bytearray(b"\xff") * end
    queue = deque(i for i in edge if background_distance(pixels[i]) <= close)
    for i in queue:
        mask[i] = 0
    while queue:
        i = queue.popleft()
        for j in _neighbours(i, width, end):
            if not mask[j]:
                continue
            distance = background_distance(pixels[j])
            if distance <= close or (distance <= 3 * close and _distance(pixels[i], pixels[j]) <= 7 * 13**2):
                mask[j] = 0
                queue.append(j)

    components = []
    for i in range(end):
        if not mask[i]:
            continue
        mask[i] = 0
        component = [i]
        for j in component:
            for k in _neighbours(j, width, end):
                if mask[k]:
                    mask[k] = 0
                    component.append(k)
        components.append(component)
    if not components:
        return None
    largest = max(map(len, components))
    size = 0
    for component in components:
        if len(component) * 20 >= largest:
            size += len(component)
            for i in component:
                mask[i] = 255
    if not 4 * end <= 100 * size <= 92 * end:
        return None
    subject = Image.frombytes("L", work.size, bytes(mask))
    left, top, right, bottom = subject.getbbox()
    if (right - left) * 10 < width or (bottom - top) * 10 < height:
        return None
    return subject.resize(rgb.size, Image.Resampling.BILINEAR).filter(ImageFilter.GaussianBlur(0.5))


def _studio_composite(rgb: Image.Image, alpha: Image.Image) -> Image.Image:
    box = alpha.getbbox()
    subject = rgb.crop(box)
    mask = alpha.crop(box)
    width, height = subject.size
    pad = max(2, round(max(subject.size) * 0.12))
    canvas_width = max(rgb.width, width + 2 * pad)
    canvas_height = max(rgb.height, height + 2 * pad)
    x, y = (canvas_width - width) // 2, (canvas_height - height) // 2
    ramp = Image.new("RGB", (1, 2))
    ramp.putdata([TOP, BOTTOM])
    backdrop = ramp.resize((canvas_width, canvas_height), Image.Resampling.BILINEAR, box=(0, 0.5, 1, 1.5))
    scale = max(subject.size)

    ambient = Image.new("L", backdrop.size)
    ambient.paste(mask, (x, y + max(1, round(scale * 0.025))))
    ambient = ambient.filter(ImageFilter.GaussianBlur(max(1, scale * 0.035))).point(lambda value: value * 0.16)
    backdrop.paste(SHADOW, mask=ambient)

    contact = Image.new("L", backdrop.size)
    contact_height = max(1, height // 12)
    contact.paste(
        mask.resize((width, contact_height), Image.Resampling.BILINEAR), (x, y + height - contact_height // 2)
    )
    contact = contact.filter(ImageFilter.GaussianBlur(max(1, scale * 0.018))).point(lambda value: value * 0.18)
    backdrop.paste(SHADOW, mask=contact)
    backdrop.paste(subject, (x, y), mask)
    return backdrop


def studio_photo(rgb: Image.Image, alpha: Image.Image | None) -> tuple[Image.Image, bool]:
    if alpha is None:
        mask = _infer_mask(rgb)
    else:
        low, high = alpha.getextrema()
        if low == high == 255:
            mask = _infer_mask(rgb)
        else:
            mask = alpha if low < 128 < high else None
    if mask is not None:
        return _studio_composite(rgb, mask), True
    if alpha is not None:
        flat = Image.new("RGB", rgb.size, NEUTRAL)
        flat.paste(rgb, mask=alpha)
        rgb = flat
    return ImageOps.expand(rgb, border=max(1, round(max(rgb.size) * 0.035)), fill=NEUTRAL), False

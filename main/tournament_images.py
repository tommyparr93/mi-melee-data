"""Tournament pictures from start.gg, for the journey map and lists.

fetch_image_url() asks start.gg for the tournament's images and picks one;
save_tournament_image() downloads it, shrinks it to a small square thumbnail
with Pillow and stores it in Tournament.image (media/tournament_images/).
Used by `manage.py pull_tournament_images` and, best effort, by enter_tournament.

Tournament.id is the start.gg *event* id, so the query goes through
event(id) { tournament { images } }.
"""
import io
import time

import requests
from django.core.files.base import ContentFile

STARTGG_ENDPOINT = 'https://api.start.gg/gql/alpha'
IMAGES_QUERY = """
query EventImages($eventId: ID!) {
  event(id: $eventId) {
    tournament { images { url type width height } }
  }
}
"""
THUMB_PX = 128
MAX_DOWNLOAD_BYTES = 8 * 1024 * 1024


class RateLimited(Exception):
    """start.gg answered 429; the caller should wait and retry."""


def pick_image(images):
    """The 'profile' image if there is one (the square logo), else the smallest."""
    images = [i for i in (images or []) if i and i.get('url')]
    if not images:
        return None
    profile = [i for i in images if (i.get('type') or '').lower() == 'profile']
    if profile:
        return profile[0]['url']
    return min(images, key=lambda i: (i.get('width') or 10 ** 6) * (i.get('height') or 10 ** 6))['url']


def fetch_image_url(token, event_id):
    """The chosen image URL for an event's tournament, '' when it has none.
    Raises RateLimited on 429 and requests/ValueError errors on other failures."""
    resp = requests.post(
        STARTGG_ENDPOINT,
        json={'query': IMAGES_QUERY, 'variables': {'eventId': event_id}},
        headers={'Authorization': f'Bearer {token}', 'Content-Type': 'application/json'},
        timeout=20,
    )
    if resp.status_code == 429:
        raise RateLimited()
    if resp.status_code != 200:
        raise ValueError(f'start.gg answered {resp.status_code}')
    event = (resp.json().get('data') or {}).get('event') or {}
    return pick_image((event.get('tournament') or {}).get('images')) or ''


MAX_PIXELS = 16_000_000   # about 4000x4000; profile pictures are far smaller


def make_thumbnail(data, size=THUMB_PX):
    """PNG bytes of a centred square crop shrunk to `size`, or None if `data`
    isn't an image Pillow can read."""
    from PIL import Image, UnidentifiedImageError
    try:
        img = Image.open(io.BytesIO(data))   # reads the header only
        w, h = img.size
        # The byte cap doesn't bound pixels: refuse huge images before decoding, so an
        # import on a small server can't allocate hundreds of MB.
        if w * h > MAX_PIXELS:
            return None
        img.draft('RGB', (size * 2, size * 2))    # JPEG: decode at a reduced scale
        side = min(img.size)
        left, top = (img.size[0] - side) // 2, (img.size[1] - side) // 2
        img = img.crop((left, top, left + side, top + side))
        img.thumbnail((size, size), Image.LANCZOS, reducing_gap=2.0)
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
        return None
    img = img.convert('RGBA')
    if img.size != (size, size):
        img = img.resize((size, size), Image.LANCZOS)
    out = io.BytesIO()
    img.save(out, format='PNG', optimize=True)
    return out.getvalue()


def download_thumbnail(url):
    """Download an image URL and return thumbnail PNG bytes (None if not an image)."""
    resp = requests.get(url, timeout=20, stream=True)
    if resp.status_code == 429:
        raise RateLimited()
    if resp.status_code != 200:
        raise ValueError(f'image download answered {resp.status_code}')
    ctype = resp.headers.get('Content-Type', '')
    if ctype and not ctype.startswith('image/'):
        return None
    data = resp.raw.read(MAX_DOWNLOAD_BYTES + 1, decode_content=True) if hasattr(resp, 'raw') and resp.raw else resp.content
    if len(data) > MAX_DOWNLOAD_BYTES:
        return None
    return make_thumbnail(data)


def save_tournament_image(tournament, token, overwrite=False):
    """Fill tournament.image_url and tournament.image. Returns 'saved', 'no-image',
    'not-an-image' or 'skipped' (already has one and overwrite is off)."""
    if tournament.image and tournament.image_url and not overwrite:
        return 'skipped'
    url = tournament.image_url if (tournament.image_url and not overwrite) else fetch_image_url(token, tournament.id)
    if not url:
        return 'no-image'
    thumb = download_thumbnail(url)
    if thumb is None:
        tournament.image_url = url
        tournament.save(update_fields=['image_url'])
        return 'not-an-image'
    if tournament.image:
        tournament.image.delete(save=False)
    tournament.image_url = url
    tournament.image.save(f'{tournament.id}.png', ContentFile(thumb), save=False)
    tournament.save(update_fields=['image_url', 'image'])
    return 'saved'


def with_backoff(fn, tries=4, base_sleep=2.0, sleep=time.sleep):
    """Call fn(), waiting base_sleep, 2x, 4x ... seconds after each RateLimited."""
    for attempt in range(tries):
        try:
            return fn()
        except RateLimited:
            if attempt == tries - 1:
                raise
            sleep(base_sleep * (2 ** attempt))


def tournament_image_url(tournament):
    """What the map shows for a tournament: its own image, else the logo of its
    confirmed series, else None."""
    if tournament.image:
        return tournament.image.url
    series = tournament.series if tournament.series_id else None
    if series is not None and series.status == 'confirmed' and series.logo:
        return series.logo.url
    return None

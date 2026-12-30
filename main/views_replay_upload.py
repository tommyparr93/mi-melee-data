"""Replay upload, progress and match review. Access: main.site_settings.can_upload_replays
and the replay_upload switch.

Who sees what:
- the replay_upload switch off: every page is a 404;
- anonymous: sent to log in; logged in without permission: 403;
- staff: every upload; Tournament Organizers (main.upload_replays): their own uploads.

Tournament Organizers may upload for any tournament for now. To limit them to
their own events later, change tournaments_for_uploader() and can_manage_tournament()
below; every view goes through them.
"""
import hashlib
import os
import re
import zipfile
from functools import wraps

from django.conf import settings
from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import PermissionDenied
from django.core.files.uploadedfile import UploadedFile
from django.core.files.uploadhandler import FileUploadHandler, StopFutureHandlers, StopUpload
from django.db import transaction
from django.db.models import Count, Q
from django.http import Http404, HttpResponse, HttpResponseRedirect
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.views.decorators.csrf import csrf_exempt, csrf_protect
from django.views.decorators.http import require_POST

from .models import ReplayGame, ReplaySet, ReplayUpload, Set, Tournament
from .replays import review, storage
from .replays.constants import character_name, stage_name
from .query_params import safe_date
from .site_settings import can_upload_replays, feature_required


# --- access hooks ---------------------------------------------------------------------

def tournaments_for_uploader(user):
    """Tournaments this user may upload replays for. Hook: limit TOs to their own events here."""
    return Tournament.objects.all()


def can_manage_tournament(user, tournament):
    """Hook twin of tournaments_for_uploader for a single tournament."""
    return user.is_staff or tournaments_for_uploader(user).filter(pk=tournament.pk).exists()


def uploads_for(user):
    qs = ReplayUpload.objects.select_related('tournament', 'uploaded_by')
    return qs if user.is_staff else qs.filter(uploaded_by=user)


def uploader_required(view):
    @feature_required('replay_upload')
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path())
        if not can_upload_replays(request.user):
            raise PermissionDenied
        return view(request, *args, **kwargs)
    return wrapper


def _get_upload(request, pk):
    upload = get_object_or_404(uploads_for(request.user), pk=pk)
    if upload.tournament and not can_manage_tournament(request.user, upload.tournament):
        raise Http404
    return upload


# --- streaming upload -------------------------------------------------------------------

def max_upload_bytes():
    return int(getattr(settings, 'REPLAY_MAX_UPLOAD_MB', 1024)) * 1024 * 1024


class ReplayArchiveUploadHandler(FileUploadHandler):
    """Writes the uploaded zip straight into REPLAY_ROOT/uploads/ while hashing it,
    instead of Django's temp file + copy. Stops once the size limit is passed."""

    chunk_size = 1024 * 1024

    def __init__(self, request=None):
        super().__init__(request)
        self.limit = max_upload_bytes()
        self.file = None
        self.too_big = False

    def new_file(self, field_name, file_name, content_type, content_length, charset=None, content_type_extra=None):
        super().new_file(field_name, file_name, content_type, content_length, charset, content_type_extra)
        storage.uploads_dir()
        self.relpath = storage.new_upload_relpath()
        self.path = storage.abspath(self.relpath)
        self.file = open(self.path, 'wb')
        self.size = 0
        self.sha = hashlib.sha256()
        raise StopFutureHandlers()

    def receive_data_chunk(self, raw_data, start):
        self.size += len(raw_data)
        if self.size > self.limit:
            self.too_big = True
            self._discard()
            raise StopUpload(connection_reset=False)
        self.sha.update(raw_data)
        self.file.write(raw_data)
        return None

    def file_complete(self, file_size):
        if self.file is None:
            return None
        self.file.close()
        f = UploadedFile(file=None, name=self.file_name, size=self.size)
        f.relpath = self.relpath
        f.sha256 = self.sha.hexdigest()
        self.file = None
        return f

    def upload_interrupted(self):
        self._discard()

    def _discard(self):
        if self.file is not None:
            self.file.close()
            self.file = None
            try:
                os.remove(self.path)
            except OSError:
                pass


def _remove_upload_file(relpath):
    try:
        os.remove(storage.abspath(relpath))
    except (OSError, ValueError):
        pass


@csrf_exempt
@uploader_required
def replay_upload(request):
    """GET: the form. POST: stream the zip to disk, create a ReplayUpload, start the ingest."""
    if request.method != 'POST':
        return render(request, 'main/replay_upload/upload.html', {'max_mb': settings.REPLAY_MAX_UPLOAD_MB})
    try:
        length = int(request.META.get('CONTENT_LENGTH') or 0)
    except ValueError:
        length = 0
    if length > max_upload_bytes() + 1024 * 1024:
        return _upload_error(request, f'The file is larger than {settings.REPLAY_MAX_UPLOAD_MB} MB.', status=413)
    handler = ReplayArchiveUploadHandler(request)
    request.upload_handlers = [handler]
    response = _replay_upload_post(request, handler)
    if response.status_code == 403 and getattr(handler, 'relpath', None):  # CSRF failure after the body was read
        _remove_upload_file(handler.relpath)
    return response


@csrf_protect
def _replay_upload_post(request, handler):
    f = request.FILES.get('archive')
    if handler.too_big:
        return _upload_error(request, f'The file is larger than {settings.REPLAY_MAX_UPLOAD_MB} MB.', status=413)
    if f is None or not getattr(f, 'relpath', None):
        return _upload_error(request, 'Choose a .zip file to upload.')
    try:
        tournament = tournaments_for_uploader(request.user).get(pk=int(request.POST.get('tournament') or 0))
    except (Tournament.DoesNotExist, ValueError):
        _remove_upload_file(f.relpath)
        return _upload_error(request, 'Pick the tournament these replays are from.')
    if not zipfile.is_zipfile(storage.abspath(f.relpath)):
        _remove_upload_file(f.relpath)
        return _upload_error(request, 'That file is not a zip archive.')
    upload = ReplayUpload.objects.create(
        tournament=tournament, uploaded_by=request.user, original_name=os.path.basename(f.name or '')[:255],
        archive_path=f.relpath, sha256=f.sha256, status='pending',
        log=f'Uploaded {f.name} ({f.size / 1024 / 1024:.1f} MB) by {request.user.get_username()}.\n')
    from .replays.jobs import start_background_ingest
    transaction.on_commit(lambda: start_background_ingest(upload.pk))
    return HttpResponseRedirect(reverse('replay_upload_detail', args=[upload.pk]))


def _upload_error(request, message, status=400):
    return render(request, 'main/replay_upload/upload.html',
                  {'max_mb': settings.REPLAY_MAX_UPLOAD_MB, 'error': message}, status=status)


@uploader_required
def replay_upload_tournament_search(request):
    """HTMX: tournaments by name or date (YYYY-MM or YYYY-MM-DD) for the upload form."""
    q = (request.GET.get('q') or '').strip()
    qs = tournaments_for_uploader(request.user).order_by('-date', '-id')
    if q:
        cond = Q(name__icontains=q)
        if q.isdecimal():
            cond |= Q(id=int(q))
        day = safe_date(q)
        if day:
            cond |= Q(date=day)
        elif re.fullmatch(r'\d{4}(-\d{0,2}(-\d?)?)?', q):   # part of a date: 2026, 2026-12
            cond |= Q(date__startswith=q)
        qs = qs.filter(cond)
    return render(request, 'main/replay_upload/partials/tournament_options.html',
                  {'tournaments': qs.annotate(replay_count=Count('replay_sets'))[:20], 'q': q})


# --- list, progress, review ---------------------------------------------------------------

@uploader_required
def replay_upload_list(request):
    uploads = uploads_for(request.user)[:200]
    return render(request, 'main/replay_upload/list.html', {'uploads': uploads})


def _review_context(upload):
    sets = list(upload.replay_sets.select_related('set', 'set__player1', 'set__player2', 'player1', 'player2')
                .prefetch_related('games', 'games__players').order_by('match_status', 'bracket', 'round_code', 'id'))
    taken = set(ReplaySet.objects.filter(tournament=upload.tournament, set__isnull=False)
                .values_list('set_id', flat=True))
    free_sets = list(Set.objects.filter(tournament=upload.tournament).exclude(id__in=taken)
                     .select_related('player1', 'player2').order_by('location', 'id'))
    rows = []
    for rs in sets:
        games = []
        for g in rs.games.all():
            mapping, method = review.mapping_of(g)
            ports = []
            for p in sorted(g.players.all(), key=lambda p: p.port):
                side = mapping.get(p.port)
                ports.append({'port': p.port, 'tag': p.tag, 'character': character_name(p.character_id),
                              'side': side, 'won': p.won,
                              'player_tag': (rs.p1_tag if side == 0 else rs.p2_tag if side == 1 else '?')})
            games.append({'game': g, 'stage': stage_name(g.stage_id) if g.stage_id is not None else '?',
                          'ports': ports, 'method': method, 'error': (g.stats or {}).get('error')})
        rows.append({'rs': rs, 'games': games, 'agree': review.scores_agree(rs),
                     'publishable': review.is_publishable(rs),
                     'weak': any(x['method'] == 'port-order' for x in games)})
    counts = {k: sum(1 for r in rows if r['rs'].match_status == k) for k in ('auto', 'manual', 'side', 'unmatched')}
    counts['published'] = sum(1 for r in rows if r['rs'].is_published)
    counts['differs'] = sum(1 for r in rows if r['agree'] is False)
    site_total = Set.objects.filter(tournament=upload.tournament).count() if upload.tournament else 0
    return {'upload': upload, 'rows': rows, 'free_sets': free_sets, 'counts': counts, 'site_total': site_total,
            'busy': upload.status in ('pending', 'processing')}


@uploader_required
def replay_upload_detail(request, pk):
    upload = _get_upload(request, pk)
    return render(request, 'main/replay_upload/detail.html', _review_context(upload))


@uploader_required
def replay_upload_status(request, pk):
    """HTMX poll target. Once processing ends, tells the page to reload and show the review."""
    upload = _get_upload(request, pk)
    busy = upload.status in ('pending', 'processing')
    resp = render(request, 'main/replay_upload/partials/status.html', {'upload': upload, 'busy': busy})
    if not busy and request.GET.get('was_busy'):
        resp['HX-Refresh'] = 'true'
    return resp


def _back(upload, anchor=''):
    return HttpResponseRedirect(reverse('replay_upload_detail', args=[upload.pk]) + anchor)


@require_POST
@uploader_required
def replay_set_match(request, pk, rs_id):
    upload = _get_upload(request, pk)
    rs = get_object_or_404(ReplaySet, pk=rs_id, upload=upload)
    value = request.POST.get('match') or ''
    with transaction.atomic():
        if value == 'side':
            review.mark_side(rs)
        elif value == 'ignore':
            review.mark_ignored(rs)
        elif value.isdigit():
            site_set = get_object_or_404(Set.objects.select_related('player1', 'player2'),
                                         pk=int(value), tournament=rs.tournament)
            try:
                review.match_to_set(rs, site_set)
            except ValueError as e:
                return HttpResponse(str(e), status=409)
        else:
            return HttpResponse('Unknown choice', status=400)
    return _back(upload, f'#rs-{rs.pk}')


@require_POST
@uploader_required
def replay_game_swap(request, pk, game_id):
    upload = _get_upload(request, pk)
    game = get_object_or_404(ReplayGame, pk=game_id, replay_set__upload=upload)
    with transaction.atomic():
        review.swap_ports(game)
    return _back(upload, f'#rs-{game.replay_set_id}')


@require_POST
@uploader_required
def replay_set_publish(request, pk, rs_id):
    upload = _get_upload(request, pk)
    rs = get_object_or_404(ReplaySet, pk=rs_id, upload=upload)
    with transaction.atomic():
        review.set_published(rs, request.POST.get('publish') == '1' and rs.match_status != 'unmatched')
    return _back(upload, f'#rs-{rs.pk}')


@require_POST
@uploader_required
def replay_upload_publish(request, pk):
    upload = _get_upload(request, pk)
    if upload.status in ('pending', 'processing', 'failed'):
        return HttpResponse('This upload is not ready for review.', status=409)
    review.publish_good(upload)
    return _back(upload)


@require_POST
@uploader_required
def replay_upload_unpublish(request, pk):
    upload = _get_upload(request, pk)
    review.unpublish_all(upload)
    return _back(upload)


@require_POST
@uploader_required
def replay_upload_retry(request, pk):
    upload = _get_upload(request, pk)
    if upload.status != 'failed' or not upload.archive_path:
        return HttpResponse('Only a failed upload whose file is still here can be retried.', status=409)
    upload.status = 'pending'
    upload.log += 'Retrying.\n'
    upload.save(update_fields=['status', 'log'])
    from .replays.jobs import start_background_ingest
    start_background_ingest(upload.pk)
    return _back(upload)

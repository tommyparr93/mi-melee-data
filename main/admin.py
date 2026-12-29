from django import forms
from django.contrib import admin, messages
from django.db.models import Count, Q

from . import elo, pr_notable
from .models import (AgentTurn, Player, Set, Tournament, Region, PRSeason, PRSeasonResult, SyncErrorLog, Character,
                     EloSeedOverride, EloTier, PlayerRating)

# 1. Register simple models as before
admin.site.register(Region)
admin.site.register(PRSeason)
admin.site.register(Character)

@admin.register(SyncErrorLog)
class SyncErrorLogAdmin(admin.ModelAdmin):
    list_display = ('timestamp', 'tournament_name', 'tournament_url', 'is_resolved')
    list_filter = ('is_resolved',)
    search_fields = ('tournament_name', 'tournament_slug', 'error_message')
    readonly_fields = ('timestamp',)


@admin.register(AgentTurn)
class AgentTurnAdmin(admin.ModelAdmin):
    """Ask Tom's log. Filter on "Reported at" to see the answers people flagged."""
    list_display = ('created_at', 'question', 'outcome', 'reported_at', 'report_note', 'model', 'steps', 'cost_usd')
    list_filter = ('reported_at', 'outcome', 'source')
    search_fields = ('question', 'answer', 'report_note')
    readonly_fields = [f.name for f in AgentTurn._meta.fields]


# 2. Optimized PlayerAdmin
class PlayerAdmin(admin.ModelAdmin):
    search_fields = ('name',)
    list_display = ('name', 'region_code', 'pr_notable', 'pr_eligible')
    list_filter = ('region_code', 'pr_notable', 'pr_eligible')
    list_per_page = 50

    # PERFORMANCE FIX: Replaces giant dropdown with a searchable box
    autocomplete_fields = ('main_account',)

    # SPEED FIX: Edit status without opening each player page.
    # pr_notable is computed from the active season (main/pr_notable.py), so it
    # is read-only; changing pr_eligible here recalculates it after saving.
    list_editable = ('pr_eligible', 'region_code')
    fields = (
        'name',
        'region_code',
        'main_char',
        'secondary_char',
        'pr_notable',
        'pr_eligible'
    )
    readonly_fields = ('pr_notable',)
    change_list_template = 'admin/main/player/change_list.html'

    def get_urls(self):
        from django.urls import path
        return [path('recalculate-pr-notable/', self.admin_site.admin_view(self.recalculate_pr_notable),
                     name='main_player_recalculate_pr_notable')] + super().get_urls()

    def recalculate_pr_notable(self, request):
        """Preview (GET) and apply (POST) the PR notable recalculation."""
        from django.shortcuts import redirect
        from django.template.response import TemplateResponse
        from .pr_notable import recompute_pr_notable
        if not request.user.has_perm('main.change_player'):
            from django.core.exceptions import PermissionDenied
            raise PermissionDenied
        if request.method == 'POST':
            result = recompute_pr_notable()
            if result is None:
                messages.warning(request, 'No active PR season, so nothing changed.')
            else:
                messages.success(request, f"PR notable recalculated for {result['season'].name}: "
                                          f"{len(result['added'])} added, {len(result['removed'])} removed, "
                                          f"{result['total']} notable now.")
            return redirect('admin:main_player_changelist')
        result = recompute_pr_notable(dry_run=True)
        names = {}
        if result:
            names = dict(Player.objects.filter(id__in=result['added'] + result['removed']).values_list('id', 'name'))
        return TemplateResponse(request, 'admin/main/player/recalculate_pr_notable.html', {
            **self.admin_site.each_context(request), 'opts': self.model._meta, 'title': 'Recalculate PR notable',
            'result': result,
            'added': [names.get(i, i) for i in result['added']] if result else [],
            'removed': [names.get(i, i) for i in result['removed']] if result else [],
        })

    # This removes the initial list but keeps the search bar active
    def changelist_view(self, request, extra_context=None):
        search_term = request.GET.get('q')

        # If there's no search term, show an instructional message
        if not search_term:
            messages.info(request, "Search for a player by name above to view or edit their profile.")

        return super().changelist_view(request, extra_context=extra_context)

    def get_queryset(self, request):
        queryset = super().get_queryset(request)

        # Only restrict the queryset on the main list (changelist)
        if request.resolver_match and request.resolver_match.url_name.endswith('_changelist'):
            search_term = request.GET.get('q')
            if not search_term:
                return queryset.none()

        return queryset


@admin.register(PRSeasonResult)
class PRSeasonResultAdmin(admin.ModelAdmin):
    # This turns the 'player' dropdown into a searchable box
    autocomplete_fields = ('player',)
    list_display = ('player', 'rank', 'pr_season')
    list_filter = ('pr_season',)

class RecomputesEloMixin:
    """Queue an Elo rebuild when an admin save or delete could change ratings.

    `elo_fields` lists the form fields that matter; None means any change does.
    Adding or deleting always counts. Covers single edits, list edits and bulk
    deletes. Several in one request start one rebuild (see elo.request_recompute).
    """
    elo_fields = None

    def _queue_elo(self, request):
        elo.request_recompute()
        if not getattr(request, '_elo_notice_sent', False):
            request._elo_notice_sent = True
            self.message_user(request, 'Elo ratings will update in the background in under a minute.',
                              messages.INFO)

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        if not change or self.elo_fields is None or set(form.changed_data) & set(self.elo_fields):
            self._queue_elo(request)

    def delete_model(self, request, obj):
        super().delete_model(request, obj)
        self._queue_elo(request)

    def delete_queryset(self, request, queryset):
        super().delete_queryset(request, queryset)
        self._queue_elo(request)


@admin.register(Set)
class SetAdmin(RecomputesEloMixin, admin.ModelAdmin):
    # Use the method name 'get_winner_name' in list_display
    list_display = ('__str__', 'tournament', 'get_winner_name', 'pr_eligible')
    list_editable = ('pr_eligible',)
    list_filter = ('pr_eligible',)
    search_fields = ('tournament__name', 'player1__name', 'player2__name')
    autocomplete_fields = ('player1', 'player2')
    list_select_related = ('player1', 'player2', 'tournament')
    list_per_page = 50
    elo_fields = ('pr_eligible', 'player1', 'player2', 'player1_score', 'player2_score', 'winner_id',
                  'tournament')

    @admin.display(description='Winner') # Sets the column header text
    def get_winner_name(self, obj):
        # Logic to match the winner_id to the correct player object
        if obj.winner_id == obj.player1_id:
            return obj.player1.name
        elif obj.winner_id == obj.player2_id:
            return obj.player2.name
        return "Unknown"

# 3. Register Player with the new Admin class
admin.site.register(Player, PlayerAdmin)


# --- Elo ------------------------------------------------------------------------
# Inputs staff control: Elo tiers, each tournament's tier and multiplier, and
# seed overrides. Ratings are derived and read-only here. Edits that affect
# them queue a background rebuild on their own; the action below is a manual
# fallback.

@admin.action(description='Recompute all Elo ratings now (runs in the background, ignores the selection)')
def recompute_elo_action(modeladmin, request, queryset):
    elo.start_background_recompute()
    modeladmin.message_user(
        request, f'Elo recompute started. Ratings update within a minute; output goes to {elo.recompute_log_path()}.',
        messages.SUCCESS)


def _tiers():
    return list(EloTier.objects.all())


class EffectiveTierFilter(admin.SimpleListFilter):
    """Filter by the tier a tournament actually gets, assigned or automatic."""
    title = 'Elo tier (effective)'
    parameter_name = 'effective_tier'

    def lookups(self, request, model_admin):
        return [(t.pk, t.name) for t in _tiers()]

    def queryset(self, request, queryset):
        if not self.value():
            return queryset
        tiers = _tiers()
        tier = next((t for t in tiers if str(t.pk) == self.value()), None)
        if tier is None:
            return queryset
        if tier.min_entrants is None:
            # Manual-only tier (an invitational): only pinned tournaments.
            return queryset.filter(elo_tier=tier)
        auto_mins = [t.min_entrants for t in tiers if t.min_entrants is not None]
        higher = [m for m in auto_mins if m > tier.min_entrants]
        auto = Q(elo_tier__isnull=True, entrant_count__gte=tier.min_entrants)
        if higher:
            auto &= Q(entrant_count__lt=min(higher))
        if tier.min_entrants == min(auto_mins):
            auto |= Q(elo_tier__isnull=True, entrant_count__isnull=True)
        return queryset.filter(Q(elo_tier=tier) | auto)


class KOverrideFilter(admin.SimpleListFilter):
    title = 'K multiplier override'
    parameter_name = 'k_override'

    def lookups(self, request, model_admin):
        return [('yes', 'Has override'), ('no', 'Uses tier'), ('excluded', 'Excluded (0)')]

    def queryset(self, request, queryset):
        if self.value() == 'yes':
            return queryset.filter(elo_k_multiplier__isnull=False)
        if self.value() == 'no':
            return queryset.filter(elo_k_multiplier__isnull=True)
        if self.value() == 'excluded':
            return queryset.filter(elo_k_multiplier=0)
        return queryset


@admin.action(description='Make selected tournaments PR-ineligible (all their sets)')
def mark_tournaments_pr_ineligible(modeladmin, request, queryset):
    n = Set.objects.filter(tournament__in=queryset, pr_eligible=True).update(pr_eligible=False)
    modeladmin.message_user(request, f'{n} sets marked PR-ineligible.', messages.SUCCESS)
    modeladmin._queue_elo(request)
    pr_notable.request_recompute()   # .update() sends no signals


@admin.action(description='Make selected tournaments PR-eligible (every set with a valid score)')
def mark_tournaments_pr_eligible(modeladmin, request, queryset):
    # Same rule as import: a missing score (stored as -1) or a DQ stays out.
    n = (Set.objects.filter(tournament__in=queryset, pr_eligible=False)
         .exclude(Q(player1_score__isnull=True) | Q(player2_score__isnull=True)
                  | Q(player1_score=-1) | Q(player2_score=-1))
         .update(pr_eligible=True))
    modeladmin.message_user(request, f'{n} sets marked PR-eligible.', messages.SUCCESS)
    modeladmin._queue_elo(request)
    pr_notable.request_recompute()   # .update() sends no signals


@admin.register(Tournament)
class TournamentAdmin(RecomputesEloMixin, admin.ModelAdmin):
    """Tournament management, including Elo tier, K multiplier and PR eligibility.

    "Elo tier" pins a tournament to a tier (blank = by entrant count); the
    invitational tiers are only ever set here. "Elo k multiplier" overrides the
    tier's weight for this event only. The actions make a whole tournament PR
    eligible or not. Ratings update on their own after any of these.
    """
    list_display = ('name', 'date', 'state', 'entrant_count', 'pr_sets', 'auto_tier', 'elo_tier',
                    'elo_k_multiplier', 'effective_k')
    list_editable = ('elo_tier', 'elo_k_multiplier')
    list_filter = (EffectiveTierFilter, KOverrideFilter, 'online', 'state')
    search_fields = ('name', 'slug', 'city')
    ordering = ('-date',)
    list_per_page = 50
    list_select_related = ('elo_tier',)
    actions = (mark_tournaments_pr_ineligible, mark_tournaments_pr_eligible, recompute_elo_action)
    elo_fields = ('elo_tier', 'elo_k_multiplier', 'date', 'entrant_count')
    _tier_cache = None

    def get_queryset(self, request):
        qs = super().get_queryset(request)
        if request.resolver_match and request.resolver_match.url_name.endswith('_changelist'):
            qs = qs.annotate(_pr_sets=Count('set', filter=Q(set__pr_eligible=True)), _sets=Count('set'))
        return qs

    @admin.display(description='PR sets')
    def pr_sets(self, obj):
        return f'{obj._pr_sets}/{obj._sets}' if hasattr(obj, '_sets') else '-'

    def changelist_view(self, request, extra_context=None):
        # One tier query per page instead of one per row. gunicorn's sync
        # workers serve one request at a time, so this per-instance cache is safe.
        self._tier_cache = _tiers()
        return super().changelist_view(request, extra_context=extra_context)

    def _cached_tiers(self):
        return self._tier_cache if self._tier_cache is not None else _tiers()

    @admin.display(description='Tier by entrants')
    def auto_tier(self, obj):
        tier = elo.auto_tier(obj.entrant_count, self._cached_tiers())
        return tier.name if tier else '-'

    @admin.display(description='Effective K')
    def effective_k(self, obj):
        k = elo.tournament_k_multiplier(obj.entrant_count, obj.elo_tier, obj.elo_k_multiplier,
                                        self._cached_tiers())
        return f'x{k:g}'


@admin.register(EloTier)
class EloTierAdmin(RecomputesEloMixin, admin.ModelAdmin):
    list_display = ('name', 'min_entrants', 'k_multiplier', 'pinned_tournaments')
    list_editable = ('min_entrants', 'k_multiplier')
    actions = (recompute_elo_action,)

    def get_queryset(self, request):
        return super().get_queryset(request).annotate(_pinned=Count('tournaments'))

    @admin.display(description='Tournaments pinned to this tier', ordering='_pinned')
    def pinned_tournaments(self, obj):
        return obj._pinned


def _seed_scale_help():
    points = ', '.join(f'#{r} = {elo.seed_from_rank(r):.0f}' for r in (1, 10, 25, 50, 100))
    return (f"Starting rating on this site's scale. SSBMRank seeds use {points}; a new player starts at "
            f"{elo.DEFAULT_RATING:.0f}. Other sites (e.g. luckystats) use different scales, so translate "
            f"through national rank rather than copying their number.")


class EloSeedOverrideForm(forms.ModelForm):
    class Meta:
        model = EloSeedOverride
        fields = ('player', 'rating', 'note')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['rating'].help_text = _seed_scale_help()


@admin.register(EloSeedOverride)
class EloSeedOverrideAdmin(RecomputesEloMixin, admin.ModelAdmin):
    """Hand-set starting ratings for strong players with few sets here."""
    form = EloSeedOverrideForm
    autocomplete_fields = ('player',)
    list_display = ('player', 'rating', 'note', 'created_at')
    search_fields = ('player__name', 'note')
    actions = (recompute_elo_action,)


class EstablishedFilter(admin.SimpleListFilter):
    title = 'sets played'
    parameter_name = 'established'

    def lookups(self, request, model_admin):
        return [('yes', f'Established ({elo.ESTABLISHED_SETS}+ sets)'),
                ('no', f'Provisional (under {elo.ESTABLISHED_SETS})')]

    def queryset(self, request, queryset):
        if self.value() == 'yes':
            return queryset.filter(sets_played__gte=elo.ESTABLISHED_SETS)
        if self.value() == 'no':
            return queryset.filter(sets_played__lt=elo.ESTABLISHED_SETS)
        return queryset


class SeededFilter(admin.SimpleListFilter):
    title = 'seeded'
    parameter_name = 'seeded'

    def lookups(self, request, model_admin):
        return [('yes', 'Seeded'), ('no', 'Not seeded')]

    def queryset(self, request, queryset):
        if self.value() == 'yes':
            return queryset.exclude(seed_source='')
        if self.value() == 'no':
            return queryset.filter(seed_source='')
        return queryset


@admin.register(PlayerRating)
class PlayerRatingAdmin(admin.ModelAdmin):
    """Read-only rating list. Rebuilt by recompute_elo, so nothing here is editable."""
    list_display = ('player', 'rating_display', 'peak_display', 'sets_played', 'record', 'seed_source',
                    'last_set_date')
    list_filter = (EstablishedFilter, SeededFilter, 'player__pr_eligible', 'player__region_code')
    search_fields = ('player__name',)
    ordering = ('-rating',)
    list_select_related = ('player',)
    list_per_page = 100
    actions = (recompute_elo_action,)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    # Delete stays allowed: deleting a Player in admin cascades to its rating,
    # and Django refuses that delete if this model denies delete permission.
    # The bulk action is removed so ratings aren't deleted by mistake.
    def get_actions(self, request):
        actions = super().get_actions(request)
        actions.pop('delete_selected', None)
        return actions

    @admin.display(description='Rating', ordering='rating')
    def rating_display(self, obj):
        return f'{obj.rating:.0f}'

    @admin.display(description='Peak', ordering='peak_rating')
    def peak_display(self, obj):
        return f'{obj.peak_rating:.0f}'

    @admin.display(description='W-L')
    def record(self, obj):
        return f'{obj.wins}-{obj.losses}'

# --- Site feature switches -----------------------------------------------------
from django.shortcuts import redirect  # noqa: E402
from .models import (SiteSettings, PlayerTagAlias, ReplayUpload, ReplaySet, ReplayGame,  # noqa: E402
                     ReplayPlayerGame, UserProfile, DailyUsage, Stage, Game)


@admin.register(SiteSettings)
class SiteSettingsAdmin(admin.ModelAdmin):
    """One row of on/off switches. The list page goes straight to it."""
    fieldsets = (
        ('Site design', {'fields': ('new_look',)}),
        ('Who can see each feature', {
            'description': 'Off hides it (its pages return Not Found). Logged-in users asks visitors to sign in.',
            'fields': ('elo_player_tile', 'elo_player_tab', 'elo_page', 'elo_journey', 'elo_analytics',
                       'stage_analytics', 'replays_public', 'replay_downloads', 'journey_access',
                       'analytics_access')}),
        ('Journey', {'fields': ('journey_v2', 'journey_default_layout')}),
        ('Replays', {'fields': ('replay_upload', 'replay_daily_game_limit', 'replay_daily_download_limit')}),
    )

    def changelist_view(self, request, extra_context=None):
        obj, _ = SiteSettings.objects.get_or_create(pk=1)
        return redirect('admin:main_sitesettings_change', obj.pk)

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


# --- Replays ---------------------------------------------------------------------

@admin.register(PlayerTagAlias)
class PlayerTagAliasAdmin(admin.ModelAdmin):
    list_display = ('alias', 'display', 'player', 'source', 'created_at')
    search_fields = ('alias', 'display', 'player__name')
    raw_id_fields = ('player',)


@admin.register(ReplayUpload)
class ReplayUploadAdmin(admin.ModelAdmin):
    list_display = ('created_at', 'original_name', 'tournament', 'uploaded_by', 'status', 'set_count', 'game_count',
                    'matched_count')
    list_filter = ('status',)
    search_fields = ('original_name', 'tournament__name')
    raw_id_fields = ('tournament',)
    readonly_fields = ('sha256', 'log', 'created_at', 'finished_at')


class ReplayGameInline(admin.TabularInline):
    model = ReplayGame
    fields = ('game_number', 'stage_id', 'duration_frames', 'winner_port', 'file_path', 'stats_version')
    readonly_fields = fields
    extra = 0
    can_delete = False


@admin.register(ReplaySet)
class ReplaySetAdmin(admin.ModelAdmin):
    list_display = ('tournament', 'bracket', 'round_code', 'p1_tag', 'p2_tag', 'match_status', 'is_published')
    list_filter = ('match_status', 'is_published', 'bracket')
    search_fields = ('p1_tag', 'p2_tag', 'tournament__name')
    raw_id_fields = ('tournament', 'set', 'player1', 'player2', 'upload')
    inlines = (ReplayGameInline,)


@admin.register(ReplayPlayerGame)
class ReplayPlayerGameAdmin(admin.ModelAdmin):
    list_display = ('game', 'port', 'player', 'tag', 'character_id', 'won', 'kills', 'openings_per_kill')
    search_fields = ('tag', 'player__name')
    raw_id_fields = ('game', 'player')


@admin.register(UserProfile)
class UserProfileAdmin(admin.ModelAdmin):
    list_display = ('user', 'player', 'player_verified', 'created_at')
    list_filter = ('player_verified',)
    search_fields = ('user__username', 'user__email', 'player__name')
    raw_id_fields = ('user', 'player')


@admin.register(DailyUsage)
class DailyUsageAdmin(admin.ModelAdmin):
    list_display = ('day', 'user', 'replay_games', 'replay_downloads')
    list_filter = ('day',)
    search_fields = ('user__username',)
    raw_id_fields = ('user',)


@admin.register(Stage)
class StageAdmin(admin.ModelAdmin):
    list_display = ('id', 'name', 'short_name', 'is_legal', 'startgg_id')
    list_filter = ('is_legal',)
    list_editable = ('is_legal',)


@admin.register(Game)
class GameAdmin(admin.ModelAdmin):
    list_display = ('set', 'game_number', 'stage', 'player1_character', 'player2_character', 'winner', 'source')
    list_filter = ('source', 'stage')
    raw_id_fields = ('set', 'winner', 'replay_game')


# --- Users (viewer accounts) -------------------------------------------------------
from django.contrib.auth import get_user_model  # noqa: E402
from django.contrib.auth.admin import UserAdmin as DjangoUserAdmin  # noqa: E402

_User = get_user_model()


class UserProfileInline(admin.StackedInline):
    model = UserProfile
    can_delete = False
    extra = 0
    max_num = 1
    fields = ('player', 'player_verified', 'created_at')
    readonly_fields = ('created_at',)
    raw_id_fields = ('player',)
    verbose_name = verbose_name_plural = 'Profile ("this is me" player link)'


class HasPlayerFilter(admin.SimpleListFilter):
    title = 'linked player'
    parameter_name = 'has_player'

    def lookups(self, request, model_admin):
        return (('yes', 'Linked'), ('no', 'Not linked'))

    def queryset(self, request, queryset):
        if self.value() == 'yes':
            return queryset.filter(profile__player__isnull=False)
        if self.value() == 'no':
            return queryset.exclude(profile__player__isnull=False)
        return queryset


if admin.site.is_registered(_User):
    admin.site.unregister(_User)


@admin.register(_User)
class UserAdmin(DjangoUserAdmin):
    """Viewer accounts and staff. To let someone upload replays, add them to the
    Tournament Organizers group (it carries the main.upload_replays permission)."""
    inlines = (UserProfileInline,)
    list_display = ('username', 'email', 'linked_player', 'is_active', 'is_staff', 'is_superuser', 'date_joined',
                    'last_login')
    list_filter = ('is_staff', 'is_superuser', 'is_active', 'groups', HasPlayerFilter, 'date_joined')
    search_fields = ('username', 'email', 'first_name', 'last_name', 'profile__player__name')
    ordering = ('-date_joined',)
    list_per_page = 50

    fieldsets = tuple(
        (name, {**opts, 'description': (
            'Tournament Organizers: add a user to the <b>Tournament Organizers</b> group to let them upload '
            'replays. Staff status gives access to this admin; only give it to site admins.')})
        if opts.get('fields') and 'groups' in opts['fields'] else (name, opts)
        for name, opts in DjangoUserAdmin.fieldsets
    )

    def get_queryset(self, request):
        return super().get_queryset(request).select_related('profile__player')

    @admin.display(description='Player', ordering='profile__player__name')
    def linked_player(self, obj):
        profile = getattr(obj, 'profile', None)
        return profile.player if profile and profile.player_id else ''


# --- Tournament series (main/series.py; review page at /series/review/) ----------
from django.db.models import Max as _Max  # noqa: E402
from django.urls import reverse as _reverse  # noqa: E402
from django.utils.html import format_html as _format_html  # noqa: E402
from .models import TournamentSeries  # noqa: E402


class SeriesTournamentInline(admin.TabularInline):
    """Members as read-only links. Move tournaments on /series/review/ instead."""
    model = Tournament
    fields = ('link', 'date', 'city', 'entrant_count', 'series_source')
    readonly_fields = fields
    extra = 0
    can_delete = False
    ordering = ('-date',)

    def has_add_permission(self, request, obj=None):
        return False

    @admin.display(description='Tournament')
    def link(self, obj):
        return _format_html('<a href="{}">{}</a>', _reverse('admin:main_tournament_change', args=[obj.id]), obj.name)


@admin.register(TournamentSeries)
class TournamentSeriesAdmin(admin.ModelAdmin):
    list_display = ('name', 'status', 'details_confirmed', 'schedule_day', 'city', 'event_count', 'last_event',
                    'is_active')
    list_filter = ('status', 'details_confirmed', 'is_active', 'kind')
    list_editable = ('status',)
    search_fields = ('name', 'organizer', 'venue_name', 'city')
    prepopulated_fields = {'slug': ('name',)}
    filter_horizontal = ('managers',)
    readonly_fields = ('created_at', 'updated_at', 'public_page', 'details_updated_at', 'details_updated_by')
    fieldsets = (
        (None, {'fields': ('name', 'slug', 'status', 'logo', 'public_page')}),
        ('Confirmed details (shown publicly once "details confirmed" is set)', {'fields': (
            'details_confirmed', 'is_active', 'schedule_day', 'start_time', 'venue_name', 'venue_address', 'city',
            'schedule_notes', 'description', 'organizer', 'discord_url', 'startgg_url',
            'details_updated_at', 'details_updated_by')}),
        ('Managers (tournament organizers who may edit the details)', {'fields': ('managers',)}),
        ('Grouping (guesses from the grouping command)', {'classes': ('collapse',), 'fields': (
            'kind', 'usual_weekday', 'region_code', 'match_pattern', 'created_at', 'updated_at')}),
    )
    inlines = [SeriesTournamentInline]
    actions = ['confirm_series', 'hide_series']

    def get_queryset(self, request):
        return super().get_queryset(request).annotate(n=Count('tournaments'), last=_Max('tournaments__date'))

    @admin.display(description='Events', ordering='n')
    def event_count(self, obj):
        return obj.n

    @admin.display(description='Last event', ordering='last')
    def last_event(self, obj):
        return obj.last

    @admin.display(description='Public page')
    def public_page(self, obj):
        if not obj.pk:
            return ''
        url = _reverse('series_detail', args=[obj.slug])
        return _format_html('<a href="{}">{}</a> (the public only sees confirmed series)', url, url)

    @admin.action(description='Confirm selected series')
    def confirm_series(self, request, queryset):
        self.message_user(request, f'Confirmed {queryset.update(status="confirmed")} series.')

    @admin.action(description='Hide selected series')
    def hide_series(self, request, queryset):
        self.message_user(request, f'Hid {queryset.update(status="hidden")} series.')

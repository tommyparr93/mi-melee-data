# Django model that represents the database
from django.db import models
from django.conf import settings
from django.core.validators import FileExtensionValidator, MaxValueValidator, MinValueValidator


class AuthGroup(models.Model):
    name = models.CharField(unique=True, max_length=150)

    class Meta:
        managed = False
        db_table = 'auth_group'


class AuthGroupPermissions(models.Model):
    id = models.BigAutoField(primary_key=True)
    group = models.ForeignKey(AuthGroup, models.DO_NOTHING)
    permission = models.ForeignKey('AuthPermission', models.DO_NOTHING)

    class Meta:
        managed = False
        db_table = 'auth_group_permissions'
        unique_together = (('group', 'permission'),)


class AuthPermission(models.Model):
    name = models.CharField(max_length=255)
    content_type = models.ForeignKey('DjangoContentType', models.DO_NOTHING)
    codename = models.CharField(max_length=100)

    class Meta:
        managed = False
        db_table = 'auth_permission'
        unique_together = (('content_type', 'codename'),)


class AuthUser(models.Model):
    password = models.CharField(max_length=128)
    last_login = models.DateTimeField(blank=True, null=True)
    is_superuser = models.BooleanField()
    username = models.CharField(unique=True, max_length=150)
    first_name = models.CharField(max_length=150)
    last_name = models.CharField(max_length=150)
    email = models.CharField(max_length=254)
    is_staff = models.BooleanField()
    is_active = models.BooleanField()
    date_joined = models.DateTimeField()

    class Meta:
        managed = False
        db_table = 'auth_user'


class AuthUserGroups(models.Model):
    id = models.BigAutoField(primary_key=True)
    user = models.ForeignKey(AuthUser, models.DO_NOTHING)
    group = models.ForeignKey(AuthGroup, models.DO_NOTHING)

    class Meta:
        managed = False
        db_table = 'auth_user_groups'
        unique_together = (('user', 'group'),)


class AuthUserUserPermissions(models.Model):
    id = models.BigAutoField(primary_key=True)
    user = models.ForeignKey(AuthUser, models.DO_NOTHING)
    permission = models.ForeignKey(AuthPermission, models.DO_NOTHING)

    class Meta:
        managed = False
        db_table = 'auth_user_user_permissions'
        unique_together = (('user', 'permission'),)


class DjangoAdminLog(models.Model):
    action_time = models.DateTimeField()
    object_id = models.TextField(blank=True, null=True)
    object_repr = models.CharField(max_length=200)
    action_flag = models.SmallIntegerField()
    change_message = models.TextField()
    content_type = models.ForeignKey('DjangoContentType', models.DO_NOTHING, blank=True, null=True)
    user = models.ForeignKey(AuthUser, models.DO_NOTHING)

    class Meta:
        managed = False
        db_table = 'django_admin_log'


class DjangoContentType(models.Model):
    app_label = models.CharField(max_length=100)
    model = models.CharField(max_length=100)

    class Meta:
        managed = False
        db_table = 'django_content_type'
        unique_together = (('app_label', 'model'),)


class DjangoMigrations(models.Model):
    id = models.BigAutoField(primary_key=True)
    app = models.CharField(max_length=255)
    name = models.CharField(max_length=255)
    applied = models.DateTimeField()

    class Meta:
        managed = False
        db_table = 'django_migrations'


class DjangoSession(models.Model):
    session_key = models.CharField(primary_key=True, max_length=40)
    session_data = models.TextField()
    expire_date = models.DateTimeField()

    class Meta:
        managed = False
        db_table = 'django_session'


class Character(models.Model):
    name = models.CharField(max_length=50, unique=True)
    icon_path = models.CharField(max_length=255, blank=True, null=True)
    melee_id = models.SmallIntegerField(null=True, blank=True, unique=True,
                                        help_text="Melee's external character id, as in .slp files.")
    startgg_id = models.IntegerField(null=True, blank=True, unique=True)

    def __str__(self):
        return self.name

    class Meta:
        db_table = 'character'


class Player(models.Model):
    id = models.AutoField(primary_key=True)
    name = models.CharField(blank=True, null=True)
    created_at = models.DateTimeField(blank=True, null=True)
    region_code = models.ForeignKey('Region', models.DO_NOTHING, db_column='region_code', blank=True, null=True)
    
    # New Relational Fields
    main_char = models.ForeignKey(Character, on_delete=models.SET_NULL, null=True, blank=True, related_name='main_players')
    secondary_char = models.ForeignKey(Character, on_delete=models.SET_NULL, null=True, blank=True, related_name='secondary_players')
    
    pr_notable = models.BooleanField(blank=True, null=True, default=False)
    pr_eligible = models.BooleanField(blank=True, null=True, default=False)
    main_account = models.ForeignKey('self', on_delete=models.SET_NULL, null=True, blank=True)
    startgg_slug = models.CharField(max_length=64, blank=True, null=True)

    def __str__(self):
        return self.name if self.name is not None else "Unknown Player"

    @property
    def startgg_url(self):
        return f'https://www.start.gg/user/{self.startgg_slug}' if self.startgg_slug else None

    class Meta:
        db_table = 'player'


class Region(models.Model):
    id = models.IntegerField(primary_key=True)
    name = models.CharField(blank=True, null=True)

    def __str__(self):
        return self.name
    class Meta:
        db_table = 'region'


class Set(models.Model):
    id = models.IntegerField(primary_key=True)
    player1 = models.ForeignKey(Player, models.DO_NOTHING, db_column='player1', blank=True, null=True)
    player2 = models.ForeignKey(Player, models.DO_NOTHING, db_column='player2', related_name='sets_player2_set', blank=True, null=True)
    player1_score = models.IntegerField(blank=True, null=True)
    player2_score = models.IntegerField(blank=True, null=True)
    winner_id = models.IntegerField(blank=True, null=True)
    tournament = models.ForeignKey('Tournament', blank=True, null=True, on_delete=models.CASCADE)
    location = models.CharField(blank=True, null=True)
    played = models.BooleanField(blank=True, null=True)
    pr_eligible = models.BooleanField(default=True, null=False)

    def __str__(self):
        return f"{self.player1} vs {self.player2} @ {self.tournament} {self.location}"

    class Meta:
        db_table = 'set'


# Region ids are assigned by hand (Region.id is not an auto-increment column).
MICHIGAN_REGION_CODE = 7
NATIONAL_REGION_CODE = 100


class PRSeason(models.Model):
    name = models.CharField(max_length=255)
    start_date = models.DateField(null=True, blank=True)
    end_date = models.DateField(null=True, blank=True)
    is_active = models.BooleanField(default=False, null=False)
    region_code = models.ForeignKey(Region, models.DO_NOTHING, db_column='region_code', blank=True, null=True,
                                    related_name='seasons')
    # The season's custom PR graphic. Any aspect ratio / format; shown as the page hero when set.
    graphic = models.ImageField(upload_to='season_graphics/', blank=True, null=True)
    # Optional video version of the graphic (some seasons are announced as a video).
    graphic_video = models.FileField(
        upload_to='season_videos/', blank=True, null=True,
        validators=[FileExtensionValidator(['mp4', 'm4v', 'webm'])])

    def __str__(self):
        return self.name

    class Meta:
        db_table = 'pr_season'
        constraints = [
            # Several views pick "the" active season with .filter(is_active=True).first().
            models.CheckConstraint(
                condition=~models.Q(is_active=True, region_code=NATIONAL_REGION_CODE),
                name='pr_season_national_never_active',
                violation_error_message='A National season cannot be the active season.',
            ),
        ]


class PRSeasonResult(models.Model):

    player = models.ForeignKey(Player, on_delete=models.CASCADE)
    pr_season = models.ForeignKey(PRSeason, on_delete=models.CASCADE)
    rank = models.CharField(max_length=3)

    class Meta:
        db_table = 'pr_season_results'
        unique_together = ('player', 'pr_season',)


class RankingListEntry(models.Model):
    """One row of a published ranking list, exactly as the source printed it.

    Every row is kept, including players we can't find in the database (player
    is null). PRSeasonResult only holds the rows that matched a player.
    """
    pr_season = models.ForeignKey(PRSeason, on_delete=models.CASCADE, related_name='ranking_entries')
    player = models.ForeignKey(Player, on_delete=models.SET_NULL, null=True, blank=True,
                               related_name='ranking_entries')
    source_tag = models.CharField(max_length=255)
    rank = models.CharField(max_length=20)
    previous_rank = models.CharField(max_length=20, blank=True, default='')
    score = models.FloatField(null=True, blank=True)
    # The full source row (wikitext or CSV), so no value on the list is lost.
    raw_row = models.TextField(blank=True, default='')

    def __str__(self):
        return f'{self.rank} {self.source_tag} ({self.pr_season})'

    class Meta:
        db_table = 'ranking_list_entry'
        unique_together = ('pr_season', 'source_tag',)


class Tournament(models.Model):
    id = models.IntegerField(primary_key=True)
    name = models.CharField(blank=True, null=True)
    date = models.DateField(blank=True, null=True)
    pr_season = models.ForeignKey(PRSeason, on_delete=models.CASCADE, null=True, blank=True)
    region_code = models.ForeignKey(Region, models.DO_NOTHING, db_column='region_code', blank=True, null=True)
    entrant_count = models.IntegerField(blank=True, null=True)
    online = models.BooleanField(blank=True, null=True)
    type = models.CharField(blank=True, null=True)
    city = models.CharField(blank=True, null=True)
    slug = models.CharField(max_length=255, blank=True, null=True)
    state = models.CharField(max_length=100, blank=True, null=True)
    lat = models.FloatField(blank=True, null=True)
    lng = models.FloatField(blank=True, null=True)
    venue_name = models.CharField(max_length=255, blank=True, null=True)
    venue_address = models.CharField(max_length=500, blank=True, null=True)
    postal_code = models.CharField(max_length=20, blank=True, null=True)
    # Elo weighting. Blank tier means "pick from entrant count"; a blank
    # multiplier means "use the tier's". See main/elo.py.
    elo_tier = models.ForeignKey('EloTier', on_delete=models.SET_NULL, null=True, blank=True,
                                 related_name='tournaments',
                                 help_text='Leave blank to assign a tier from the entrant count.')
    # Tournament picture from start.gg (its profile image), for maps and lists.
    # image_url is where start.gg serves it; image is our local copy, so pages
    # don't depend on start.gg's CDN. Filled by `manage.py pull_tournament_images`.
    image_url = models.URLField(max_length=500, blank=True, default='', db_default='')
    image = models.ImageField(upload_to='tournament_images/', blank=True, null=True)
    series = models.ForeignKey('TournamentSeries', on_delete=models.SET_NULL, null=True, blank=True,
                               related_name='tournaments')
    # 'auto' = put there by the grouping command, 'manual' = set by staff (never changed automatically).
    series_source = models.CharField(max_length=10, blank=True, default='', db_default='')
    elo_k_multiplier = models.FloatField(
        null=True, blank=True, validators=[MinValueValidator(0.0), MaxValueValidator(5.0)],
        help_text="Overrides the tier's K multiplier for this tournament only. 0 excludes it from Elo.")

    def __str__(self):
        return self.name

    class Meta:
        db_table = 'tournament'

    @property
    def winner(self):
        winner_result = TournamentResults.objects.filter(tournament=self, placement=1).first()
        if winner_result:
            return winner_result.player_id  # assuming player_id is the Player instance you want
        return None

# something really funky is happening here due to django not liking composite keys
# This is because I built the database with composite keys originally,
# don't touch lmao
class TournamentResults(models.Model):
    tournament = models.OneToOneField(Tournament, primary_key=True, on_delete=models.CASCADE)  # The composite primary key (tour_id, playerid) found, that is not supported. The first column is selected.
    player_id = models.ForeignKey(Player, models.DO_NOTHING, db_column='player_id')
    name = models.CharField(blank=True, null=True)
    placement = models.IntegerField(blank=True, null=True)

    class Meta:
        managed = False
        db_table = 'tournament_results'
        unique_together = (('tournament', 'player_id'),)


class SyncErrorLog(models.Model):
    timestamp = models.DateTimeField(auto_now_add=True)
    tournament_name = models.CharField(max_length=255, blank=True, null=True)
    tournament_slug = models.CharField(max_length=255, blank=True, null=True)
    tournament_url = models.URLField(max_length=500, blank=True, null=True)
    error_message = models.TextField()
    is_resolved = models.BooleanField(default=False)

    def __str__(self):
        return f"[{self.timestamp.strftime('%Y-%m-%d %H:%M')}] Error parsing {self.tournament_name or self.tournament_slug}"

    class Meta:
        db_table = 'sync_error_log'
        ordering = ['-timestamp']


class AgentBudgetDay(models.Model):
    """One row per day: what Ask Tom has spent, and what in-flight calls have on hold."""
    day = models.DateField(primary_key=True)
    spent_usd = models.DecimalField(max_digits=12, decimal_places=8, default=0)
    reserved_usd = models.DecimalField(max_digits=12, decimal_places=8, default=0)
    credit_exhausted = models.BooleanField(default=False)

    class Meta:
        db_table = 'agent_budget_day'


class AgentTurn(models.Model):
    """One question and answer. This is both the audit log and the rate-limit counter."""
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    source = models.CharField(max_length=10, default='web')     # web or eval
    conversation_id = models.CharField(max_length=32, blank=True, db_index=True)
    ip_hash = models.CharField(max_length=32, blank=True, db_index=True)
    session_hash = models.CharField(max_length=32, blank=True, db_index=True)
    backend = models.CharField(max_length=10, blank=True)
    model = models.CharField(max_length=60, blank=True)
    question = models.TextField()
    answer = models.TextField(blank=True)
    tools = models.JSONField(default=list, blank=True)
    steps = models.IntegerField(default=0)
    input_tokens = models.IntegerField(default=0)
    output_tokens = models.IntegerField(default=0)
    cache_read_tokens = models.IntegerField(default=0)
    cache_write_tokens = models.IntegerField(default=0)
    cost_usd = models.DecimalField(max_digits=12, decimal_places=8, default=0)
    outcome = models.CharField(max_length=12, default='started')
    seconds = models.FloatField(default=0)
    reported_at = models.DateTimeField(null=True, blank=True, db_index=True)
    report_note = models.TextField(blank=True)

    class Meta:
        db_table = 'agent_turn'


# --- Elo rating -----------------------------------------------------------------
# The maths and the rebuild live in main/elo.py. PlayerRating and SetRating are
# derived data: `manage.py recompute_elo` deletes and rebuilds them, so never
# edit them by hand. EloTier, EloSeedOverride and the two Tournament elo_*
# fields are the inputs staff control.

class EloTier(models.Model):
    """A tournament tier and how much its sets count.

    A tournament without an assigned tier gets the automatic tier with the
    highest min_entrants its entrant count reaches. Tiers with no min_entrants
    (the invitationals) are never picked automatically; staff assign them.
    """
    name = models.CharField(max_length=50, unique=True)
    min_entrants = models.PositiveIntegerField(
        unique=True, null=True, blank=True,
        help_text='Tournaments with at least this many entrants fall into this tier automatically. '
                  'Leave blank for a tier that is only ever assigned by hand, like an invitational.')
    k_multiplier = models.FloatField(
        validators=[MinValueValidator(0.0), MaxValueValidator(5.0)],
        help_text='How much a set here moves ratings, relative to a small weekly (1.0).')

    def __str__(self):
        return f'{self.name} (x{self.k_multiplier:g})'

    class Meta:
        db_table = 'elo_tier'
        ordering = ('k_multiplier', 'name')


class EloSeedOverride(models.Model):
    """A hand-set starting rating, for strong players with few sets in our data.

    Wins over the automatic SSBMRank seed. Takes effect at the next recompute.
    """
    player = models.OneToOneField(Player, on_delete=models.CASCADE, related_name='elo_seed_override')
    rating = models.FloatField(validators=[MinValueValidator(0.0), MaxValueValidator(4000.0)])
    note = models.CharField(max_length=255, blank=True,
                            help_text='Where the number came from, e.g. "luckystats 2026-12" or "national top 10".')
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f'{self.player} seed {self.rating:g}'

    class Meta:
        db_table = 'elo_seed_override'


class PlayerRating(models.Model):
    """A player's current Elo. Rebuilt by recompute_elo."""
    player = models.OneToOneField(Player, on_delete=models.CASCADE, primary_key=True, related_name='rating')
    rating = models.FloatField(db_index=True)
    peak_rating = models.FloatField()
    sets_played = models.IntegerField()
    wins = models.IntegerField()
    losses = models.IntegerField()
    seed_rating = models.FloatField(null=True, blank=True)
    seed_source = models.CharField(max_length=255, blank=True)
    first_set_date = models.DateField(null=True, blank=True)
    last_set_date = models.DateField(null=True, blank=True)
    updated_at = models.DateTimeField()

    def __str__(self):
        return f'{self.player} {self.rating:.0f}'

    class Meta:
        db_table = 'player_rating'


class SetRating(models.Model):
    """Both players' ratings either side of one set. Rebuilt by recompute_elo.

    Keeping the full history means a rating on any past date (say, the end of a
    PR season) can be read back without replaying anything.
    """
    set = models.OneToOneField(Set, on_delete=models.CASCADE, primary_key=True, related_name='rating')
    date = models.DateField(db_index=True)
    player1_before = models.FloatField()
    player1_after = models.FloatField()
    player2_before = models.FloatField()
    player2_after = models.FloatField()
    # Player 1's predicted chance of winning, before the set.
    player1_expected = models.FloatField()
    tournament_k = models.FloatField()
    margin_k = models.FloatField()

    class Meta:
        db_table = 'set_rating'


# --- Site feature switches -------------------------------------------------------
# One row (pk=1), edited in Django admin. Read it through
# main.site_settings.get_site_settings(), which caches it for a few seconds.
# Every switch defaults to off so a deploy never exposes a feature by itself.

SiteSettings_ACCESS = [('off', 'Off'), ('login', 'Logged-in users'), ('public', 'Everyone')]


class SiteSettings(models.Model):
    JOURNEY_LAYOUTS = [
        ('timeline', 'Map with Elo timeline underneath'),
        ('split', 'Map left, panel right'),
        ('cinematic', 'Full-screen map with overlays'),
    ]
    # Who can see a feature. Read through main.site_settings, which turns these
    # into a yes/no for the current user.
    OFF, LOGIN, PUBLIC = 'off', 'login', 'public'
    ACCESS = [(OFF, 'Off'), (LOGIN, 'Logged-in users'), (PUBLIC, 'Everyone')]

    def _access(default, help_text):
        return models.CharField(max_length=10, choices=SiteSettings_ACCESS, default=default, help_text=help_text)

    elo_player_tile = _access('off', 'Elo tile in the player page header.')
    elo_player_tab = _access('off', 'Elo tab on the player page.')
    elo_page = _access('off', 'The /elo/ leaderboard page and its nav link.')
    elo_journey = _access('off', 'Elo card and chart on the journey page.')
    elo_analytics = _access('off', 'Elo tab on analytics and Elo in head-to-heads.')
    stage_analytics = _access('off', 'Stage and character stats on analytics and player pages.')
    replays_public = _access('off', 'Replay pages, replay links and replay stats.')
    replay_downloads = _access('off', 'Downloading .slp files: one game, a set, or a whole tournament as a zip.')
    journey_access = _access('public', 'The journey page.')
    analytics_access = _access('public', 'The analytics page.')
    journey_v2 = models.BooleanField(default=False, help_text='Use the new MapLibre journey page instead of the Leaflet one.')
    journey_default_layout = models.CharField(max_length=20, choices=JOURNEY_LAYOUTS, default='timeline')
    replay_upload = models.BooleanField(default=False, help_text='Replay upload page for staff and tournament organizers.')
    replay_daily_game_limit = models.PositiveIntegerField(
        default=200, help_text='Replay games one account can watch per day (staff are not limited). 0 means no limit.')
    replay_daily_download_limit = models.PositiveIntegerField(
        default=20, help_text='Replay downloads (a game, set or tournament zip each count as one) per account per day. 0 means no limit.')
    new_look = models.CharField(
        max_length=10, choices=[('off', 'Nobody'), ('staff', 'Staff who turn it on'), ('public', 'Everyone')],
        default='staff', db_default='staff',
        help_text='The redesigned pages. Set this back to "Staff who turn it on" to return everyone to the old site at once.')
    updated_at = models.DateTimeField(auto_now=True)

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)
        from main.site_settings import clear_site_settings_cache
        clear_site_settings_cache()

    def __str__(self):
        return 'Site settings'

    class Meta:
        db_table = 'site_settings'
        verbose_name = 'Site settings'
        verbose_name_plural = 'Site settings'


# --- Slippi replays ---------------------------------------------------------------
# Files live under settings.REPLAY_ROOT; these tables hold what was parsed from
# them. A ReplaySet is one bracket set from an upload. It links to a Set when the
# set is in our data (main singles bracket); side-bracket sets stay unlinked.

class PlayerTagAlias(models.Model):
    """Another tag a player shows up under, e.g. the name typed on a console."""
    player = models.ForeignKey(Player, on_delete=models.CASCADE, related_name='tag_aliases')
    alias = models.CharField(max_length=100, db_index=True, help_text='Normalised tag (see main.replays.matching.norm).')
    display = models.CharField(max_length=100, blank=True)
    source = models.CharField(max_length=20, default='replay')
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f'{self.display or self.alias} -> {self.player}'

    class Meta:
        db_table = 'player_tag_alias'
        constraints = [models.UniqueConstraint(fields=['alias', 'player'], name='uniq_tag_alias_player')]


class ReplayUpload(models.Model):
    STATUS = [
        ('pending', 'Waiting'),
        ('processing', 'Processing'),
        ('review', 'Ready for review'),
        ('published', 'Published'),
        ('failed', 'Failed'),
    ]
    tournament = models.ForeignKey(Tournament, on_delete=models.SET_NULL, null=True, blank=True, related_name='replay_uploads')
    uploaded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    original_name = models.CharField(max_length=255, blank=True)
    archive_path = models.CharField(max_length=500, blank=True, help_text='Stored upload, relative to REPLAY_ROOT. Removed once ingested.')
    sha256 = models.CharField(max_length=64, blank=True, db_index=True)
    status = models.CharField(max_length=20, choices=STATUS, default='pending', db_index=True)
    log = models.TextField(blank=True)
    set_count = models.IntegerField(default=0)
    game_count = models.IntegerField(default=0)
    matched_count = models.IntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f'{self.original_name or "upload"} ({self.get_status_display()})'

    class Meta:
        db_table = 'replay_upload'
        ordering = ('-created_at',)
        permissions = [('upload_replays', 'Can upload replay archives')]


class ReplaySet(models.Model):
    MATCH_STATUS = [
        ('auto', 'Matched automatically'),
        ('manual', 'Matched by hand'),
        ('unmatched', 'Not matched'),
        ('side', 'Side bracket (not in our data)'),
    ]
    upload = models.ForeignKey(ReplayUpload, on_delete=models.SET_NULL, null=True, blank=True, related_name='replay_sets')
    tournament = models.ForeignKey(Tournament, on_delete=models.CASCADE, related_name='replay_sets')
    set = models.OneToOneField(Set, on_delete=models.SET_NULL, null=True, blank=True, related_name='replay_set')
    bracket = models.CharField(max_length=100, blank=True)
    round_code = models.CharField(max_length=10, blank=True)
    source_name = models.CharField(max_length=255, blank=True)
    p1_tag = models.CharField(max_length=100, blank=True)
    p1_chars = models.CharField(max_length=100, blank=True)
    p2_tag = models.CharField(max_length=100, blank=True)
    p2_chars = models.CharField(max_length=100, blank=True)
    player1 = models.ForeignKey(Player, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    player2 = models.ForeignKey(Player, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    p1_score = models.IntegerField(null=True, blank=True)
    p2_score = models.IntegerField(null=True, blank=True)
    match_status = models.CharField(max_length=20, choices=MATCH_STATUS, default='unmatched', db_index=True)
    is_published = models.BooleanField(default=False, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f'{self.bracket} {self.round_code}: {self.p1_tag} vs {self.p2_tag}'

    class Meta:
        db_table = 'replay_set'


class ReplayGame(models.Model):
    replay_set = models.ForeignKey(ReplaySet, on_delete=models.CASCADE, related_name='games')
    game_number = models.PositiveSmallIntegerField()
    sha256 = models.CharField(max_length=64, unique=True)
    file_path = models.CharField(max_length=500, help_text='Gzipped .slp, relative to REPLAY_ROOT.')
    file_size = models.IntegerField(default=0)
    raw_size = models.IntegerField(default=0)
    stage_id = models.IntegerField(null=True, blank=True)
    start_at = models.DateTimeField(null=True, blank=True)
    duration_frames = models.IntegerField(null=True, blank=True)
    winner_port = models.SmallIntegerField(null=True, blank=True)
    end_method = models.SmallIntegerField(null=True, blank=True)
    slippi_version = models.CharField(max_length=20, blank=True)
    stats_version = models.SmallIntegerField(default=0)
    stats = models.JSONField(default=dict, blank=True)
    highlights = models.JSONField(default=list, blank=True)
    analyzed_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f'{self.replay_set} game {self.game_number}'

    class Meta:
        db_table = 'replay_game'
        ordering = ('replay_set', 'game_number')
        constraints = [models.UniqueConstraint(fields=['replay_set', 'game_number'], name='uniq_replay_game_number')]


class ReplayPlayerGame(models.Model):
    """One player's side of one game, with the stats that are worth querying."""
    game = models.ForeignKey(ReplayGame, on_delete=models.CASCADE, related_name='players')
    port = models.PositiveSmallIntegerField()
    player = models.ForeignKey(Player, on_delete=models.SET_NULL, null=True, blank=True, related_name='replay_games')
    character_id = models.SmallIntegerField(null=True, blank=True, help_text="Melee's external character id.")
    costume = models.SmallIntegerField(null=True, blank=True)
    tag = models.CharField(max_length=100, blank=True)
    connect_code = models.CharField(max_length=20, blank=True)
    won = models.BooleanField(null=True)
    stocks_remaining = models.SmallIntegerField(null=True, blank=True)
    kills = models.SmallIntegerField(null=True, blank=True)
    damage_dealt = models.FloatField(null=True, blank=True)
    openings_per_kill = models.FloatField(null=True, blank=True)
    damage_per_opening = models.FloatField(null=True, blank=True)
    neutral_wins = models.IntegerField(null=True, blank=True)
    counter_hits = models.IntegerField(null=True, blank=True)
    trades = models.IntegerField(null=True, blank=True)
    conversions = models.IntegerField(null=True, blank=True)
    successful_conversions = models.IntegerField(null=True, blank=True)
    l_cancel_success = models.IntegerField(null=True, blank=True)
    l_cancel_fail = models.IntegerField(null=True, blank=True)
    inputs_per_minute = models.FloatField(null=True, blank=True)
    avg_kill_percent = models.FloatField(null=True, blank=True)

    class Meta:
        db_table = 'replay_player_game'
        constraints = [models.UniqueConstraint(fields=['game', 'port'], name='uniq_replay_game_port')]


# --- Viewer accounts --------------------------------------------------------------
# Login is django-allauth; staff make the accounts. A profile is created on first need.

class UserProfile(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='profile')
    # "This is me": the Player this account belongs to. Set by staff for now;
    # a request/approve flow comes later.
    player = models.ForeignKey(Player, on_delete=models.SET_NULL, null=True, blank=True, related_name='accounts')
    player_verified = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f'Profile of {self.user}'

    class Meta:
        db_table = 'user_profile'


class DailyUsage(models.Model):
    """Per-account counters for rate-limited features (replay loads)."""
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='daily_usage')
    day = models.DateField()
    replay_games = models.PositiveIntegerField(default=0)
    replay_downloads = models.PositiveIntegerField(default=0)

    class Meta:
        db_table = 'daily_usage'
        constraints = [models.UniqueConstraint(fields=['user', 'day'], name='uniq_daily_usage_user_day')]


# --- Per-game data: stages and characters ----------------------------------------
# One Game row per game of a Set, filled from start.gg (reported characters and
# stages) and from replays (exact). Player 1/2 follow Set.player1/player2.

class Stage(models.Model):
    id = models.IntegerField(primary_key=True, help_text="Melee's stage id, as in .slp files.")
    name = models.CharField(max_length=100)
    short_name = models.CharField(max_length=20, blank=True)
    is_legal = models.BooleanField(default=False, help_text='On the usual tournament stage list.')
    startgg_id = models.IntegerField(null=True, blank=True, unique=True)
    icon_path = models.CharField(max_length=255, blank=True)

    def __str__(self):
        return self.name

    class Meta:
        db_table = 'stage'
        ordering = ('-is_legal', 'name')


class Game(models.Model):
    SOURCES = [('startgg', 'start.gg'), ('replay', 'Replay'), ('manual', 'Manual')]
    set = models.ForeignKey(Set, on_delete=models.CASCADE, related_name='games')
    game_number = models.PositiveSmallIntegerField()
    stage = models.ForeignKey(Stage, on_delete=models.SET_NULL, null=True, blank=True, related_name='games')
    winner = models.ForeignKey(Player, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    player1_character = models.ForeignKey(Character, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    player2_character = models.ForeignKey(Character, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    player1_stocks = models.SmallIntegerField(null=True, blank=True, help_text='Stocks left at the end.')
    player2_stocks = models.SmallIntegerField(null=True, blank=True)
    source = models.CharField(max_length=10, choices=SOURCES, default='startgg')
    startgg_game_id = models.BigIntegerField(null=True, blank=True, unique=True)
    replay_game = models.OneToOneField(ReplayGame, on_delete=models.SET_NULL, null=True, blank=True, related_name='game')

    def __str__(self):
        return f'{self.set} game {self.game_number}'

    class Meta:
        db_table = 'game'
        ordering = ('set', 'game_number')
        constraints = [models.UniqueConstraint(fields=['set', 'game_number'], name='uniq_game_set_number')]
        indexes = [models.Index(fields=['stage']), models.Index(fields=['player1_character']),
                   models.Index(fields=['player2_character'])]


# --- Tournament series ------------------------------------------------------------
# Weeklies, monthlies and circuits. The group_tournament_series command suggests
# series from names, venues and weekdays; staff confirm, merge or split them.

class TournamentSeries(models.Model):
    KINDS = [('weekly', 'Weekly'), ('biweekly', 'Bi-weekly'), ('monthly', 'Monthly'),
             ('circuit', 'Circuit or seasonal series'), ('major', 'Recurring major/regional'), ('other', 'Other')]
    STATUS = [('suggested', 'Suggested'), ('confirmed', 'Confirmed'), ('hidden', 'Hidden')]
    name = models.CharField(max_length=150)
    slug = models.SlugField(max_length=160, unique=True)
    kind = models.CharField(max_length=10, choices=KINDS, default='other')
    status = models.CharField(max_length=10, choices=STATUS, default='suggested', db_index=True)
    organizer = models.CharField(max_length=150, blank=True)
    venue_name = models.CharField(max_length=255, blank=True)
    city = models.CharField(max_length=100, blank=True)
    region_code = models.ForeignKey(Region, models.SET_NULL, null=True, blank=True, related_name='+')
    usual_weekday = models.SmallIntegerField(null=True, blank=True, help_text='0 = Monday ... 6 = Sunday.')
    is_active = models.BooleanField(default=True)
    description = models.TextField(blank=True)
    logo = models.ImageField(upload_to='series/', blank=True, null=True)
    startgg_url = models.URLField(blank=True)
    match_pattern = models.CharField(max_length=255, blank=True,
                                     help_text='Optional regex on tournament names; new imports that match join this series.')

    # --- Details a person has confirmed -------------------------------------------
    # kind, usual_weekday, venue_name, city and is_active start as guesses from the
    # grouping command. Public pages only show schedule and venue details once an
    # admin or one of the series' managers has saved them (details_confirmed).
    schedule_day = models.SmallIntegerField(null=True, blank=True, help_text='0 = Monday ... 6 = Sunday.')
    start_time = models.TimeField(null=True, blank=True, help_text='When bracket (or registration) starts.')
    venue_address = models.CharField(max_length=255, blank=True)
    schedule_notes = models.TextField(blank=True, help_text='e.g. "Doors 6:30, bracket 7:30. $5 venue, $5 bracket."')
    discord_url = models.URLField(blank=True)
    managers = models.ManyToManyField(settings.AUTH_USER_MODEL, blank=True, related_name='managed_series',
                                      help_text='Tournament organizers who may edit this series\' public details.')
    details_confirmed = models.BooleanField(default=False,
                                            help_text='Set when a person saves the details; until then they are guesses.')
    details_updated_at = models.DateTimeField(null=True, blank=True)
    details_updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                           related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.name

    def can_edit(self, user):
        """Admins (staff) edit every series; organizers edit the series they manage."""
        if not (user and user.is_authenticated):
            return False
        return user.is_staff or self.managers.filter(pk=user.pk).exists()

    class Meta:
        db_table = 'tournament_series'
        ordering = ('name',)

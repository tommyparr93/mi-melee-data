from django.db import migrations

ACCESS_FIELDS = ('elo_player_tile', 'elo_player_tab', 'elo_page', 'elo_journey', 'elo_analytics', 'replays_public')


def forwards(apps, schema_editor):
    from main.replays.constants import CHARACTERS, LEGAL_STAGES, STAGES, STAGE_SHORT

    # Switches were booleans; Postgres cast them to 'true'/'false'.
    SiteSettings = apps.get_model('main', 'SiteSettings')
    for row in SiteSettings.objects.all():
        for f in ACCESS_FIELDS:
            v = str(getattr(row, f)).lower()
            setattr(row, f, 'public' if v in ('true', 't', '1', 'public') else 'login' if v == 'login' else 'off')
        row.save()

    Stage = apps.get_model('main', 'Stage')
    for sid, name in STAGES.items():
        Stage.objects.update_or_create(id=sid, defaults={
            'name': name, 'short_name': STAGE_SHORT.get(sid, ''), 'is_legal': sid in LEGAL_STAGES})

    Character = apps.get_model('main', 'Character')
    for melee_id, name in CHARACTERS.items():
        Character.objects.filter(name=name).update(melee_id=melee_id)


class Migration(migrations.Migration):
    dependencies = [('main', '0057_accounts_access_levels_games')]
    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]

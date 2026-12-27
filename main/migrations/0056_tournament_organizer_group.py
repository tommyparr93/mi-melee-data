from django.db import migrations

GROUP = 'Tournament Organizers'


def add_group(apps, schema_editor):
    # Permissions are normally created after all migrations run; make sure
    # main.upload_replays exists now so the group can be given it.
    from django.contrib.auth.management import create_permissions
    for app_config in apps.get_app_configs():
        app_config.models_module = True
        create_permissions(app_config, apps=apps, verbosity=0)
        app_config.models_module = None

    Group = apps.get_model('auth', 'Group')
    Permission = apps.get_model('auth', 'Permission')
    group, _ = Group.objects.get_or_create(name=GROUP)
    perm = Permission.objects.get(codename='upload_replays', content_type__app_label='main')
    group.permissions.add(perm)


def remove_group(apps, schema_editor):
    apps.get_model('auth', 'Group').objects.filter(name=GROUP).delete()


class Migration(migrations.Migration):
    dependencies = [
        ('main', '0055_site_settings_and_replays'),
        ('auth', '0012_alter_user_first_name_max_length'),
        ('contenttypes', '0002_remove_content_type_name'),
    ]
    operations = [migrations.RunPython(add_group, remove_group)]

"""Model signals. Kept small: they only queue follow-up work for after commit."""
from django.db.models.signals import post_delete, post_save, pre_save
from django.dispatch import receiver

from .models import Player, PRSeason, Set


@receiver(pre_save, sender=Player)
def _remember_pr_eligible(sender, instance, **kwargs):
    if instance.pk:
        old = Player.objects.filter(pk=instance.pk).values_list('pr_eligible', flat=True).first()
        instance._pr_eligible_before = old


@receiver(post_save, sender=Player)
def _player_saved(sender, instance, created, **kwargs):
    if created or getattr(instance, '_pr_eligible_before', None) != instance.pr_eligible:
        from .pr_notable import request_recompute
        request_recompute()


@receiver(post_save, sender=PRSeason)
@receiver(post_delete, sender=PRSeason)
@receiver(post_save, sender=Set)
@receiver(post_delete, sender=Set)
def _season_or_set_changed(sender, **kwargs):
    from .pr_notable import request_recompute
    request_recompute()

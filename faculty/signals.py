
from django.db.models.signals import post_save
from django.dispatch import receiver

from accounts.models import UserProfile
from .models import Faculty


def try_link_faculty(faculty):
    """
    Faculty login linking is handled explicitly through
    the Admin/Exam Coordinator action or Excel import.
    Never auto-link accounts using employee details.
    """
    return False


@receiver(post_save, sender=Faculty)
def faculty_saved(sender, instance, created, **kwargs):
    # Do not automatically create or link a login.
    # Linking must be performed through an authorized workflow.
    return


@receiver(post_save, sender=UserProfile)
def user_profile_saved(sender, instance, created, **kwargs):
    # Do not automatically link a profile to a faculty record.
    return
